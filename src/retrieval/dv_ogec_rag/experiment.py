"""M0--M1 experiment contracts and local artifact lifecycle.

The module is deliberately data-independent.  It reuses the runtime objects
from :mod:`dv_ogec_rag.contracts` for state, evidence, observations and trace
projection; it does not define a second controller, evidence memory or
provider interface.  It also contains no model, dataset, MLflow or network
initialisation.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional, Sequence, Type

from .contracts import (
    ActionKind,
    AnswerCoverage,
    ControllerState,
    EvidenceCoverage,
    EvidenceItem,
    PostVerificationObservation,
    PostVerificationStatus,
    PreVerificationObservation,
    ProviderError,
    RuntimePhase,
    RuntimeQuestion,
    SourceValidity,
    TraceEvent,
    VerificationObservation,
    VerificationStatus,
    ClaimSupport,
)


CONFIG_SCHEMA_VERSION = "m1.experiment-config.v1"
MANIFEST_SCHEMA_VERSION = "m1.run-manifest.v1"
PREDICTION_SCHEMA_VERSION = "m1.prediction.v1"
TRAJECTORY_SCHEMA_VERSION = "m1.trajectory.v1"
EVALUATOR_CASE_SCHEMA_VERSION = "m1.evaluator-case.v1"
EVALUATOR_INPUT_SCHEMA_VERSION = "m1.evaluator-input.v1"
RUNTIME_INPUT_SCHEMA_VERSION = "m1.runtime-input.v1"
LEGACY_SOURCE_IDENTITY_SCHEMA_VERSION = "m0.source-identity.v1"
SOURCE_IDENTITY_SCHEMA_VERSION = "m0.source-identity.v2"
ARTIFACT_SCHEMA_VERSION = "m1.artifact.v1"


class ExperimentContractError(ValueError):
    """Base error for malformed M0--M1 contracts."""


class ConfigurationError(ExperimentContractError):
    """Raised when configuration is incomplete, unknown or unsafe."""


class GoldIsolationError(ExperimentContractError):
    """Raised when evaluator-only data reaches a runtime input boundary."""


class ManifestError(ExperimentContractError):
    """Raised when a run manifest is malformed or inconsistent."""


class RunStoreError(ExperimentContractError):
    """Base error for the local single-writer artifact store."""


class RunAlreadyExistsError(RunStoreError):
    """Raised when a run ID already has a local state directory."""


class AlreadyCompletedRun(RunAlreadyExistsError):
    """Raised when a completed run is reused without idempotent mode."""


class ArtifactAlreadyExistsError(RunStoreError):
    """Raised when an artifact path would be overwritten."""


class InvalidLifecycleTransition(RunStoreError):
    """Raised when a run status transition is not allowed."""


class RunNotFoundError(RunStoreError):
    """Raised when a requested run does not have a manifest."""


class IdentityStatus(str, Enum):
    KNOWN = "KNOWN"
    UNKNOWN = "UNKNOWN"
    UNVERIFIED = "UNVERIFIED"


class SourceProvenanceStatus(str, Enum):
    GIT_VERIFIED = "GIT_VERIFIED"
    NON_GIT = "NON_GIT"
    UNKNOWN = "UNKNOWN"

    # Values written by the original source identity schema remain readable.
    GIT_AVAILABLE = "GIT_AVAILABLE"
    GIT_UNAVAILABLE = "GIT_UNAVAILABLE"
    UNVERIFIED = "UNVERIFIED"


class ExecutionMode(str, Enum):
    """What kind of result a run is allowed to represent."""

    SYNTHETIC = "synthetic"
    INFRA_VALIDATION_ONLY = "INFRA_VALIDATION_ONLY"
    SCIENTIFIC_DEV = "SCIENTIFIC_DEV"  # Representable; I5 execution remains disabled.
    REAL_RETRIEVAL = "real_retrieval"
    LIVE_PROVIDER = "live_provider"
    BENCHMARK_EVALUATION = "benchmark_evaluation"


class ProviderAuthorizationMode(str, Enum):
    NONE = "none"
    SYNTHETIC_ONLY = "synthetic_only"
    LIVE_AUTHORIZED = "live_authorized"


class RunLifecycleStatus(str, Enum):
    PREPARED = "PREPARED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class PredictionOutcome(str, Enum):
    ANSWERED = "answered"
    ABSTAINED = "abstained"
    FAILED = "failed"


def _require_text(value: object, field_name: str) -> str:
    if type(value) is not str or not value.strip():
        raise ExperimentContractError(f"{field_name} must be non-empty text")
    return value.strip()


def _strict_keys(
    value: object,
    allowed: Iterable[str],
    *,
    path: str,
    required: Iterable[str] = (),
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ExperimentContractError(f"{path} must be a mapping")
    keys = set(value.keys())
    non_text = [key for key in keys if type(key) is not str]
    if non_text:
        raise ExperimentContractError(f"{path} contains a non-text field name")
    allowed_set = set(allowed)
    unknown = keys - allowed_set
    if unknown:
        raise ExperimentContractError(
            f"unknown fields at {path}: {', '.join(sorted(unknown))}"
        )
    missing = set(required) - keys
    if missing:
        raise ExperimentContractError(
            f"missing fields at {path}: {', '.join(sorted(missing))}"
        )
    return value


def _enum_value(enum_type: Type[Enum], value: object, field_name: str) -> Any:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        raise ExperimentContractError(
            f"invalid {field_name}: {value!r}"
        ) from exc


def _non_negative_int(value: object, field_name: str) -> int:
    if type(value) is not int or value < 0:
        raise ExperimentContractError(
            f"{field_name} must be a non-negative integer"
        )
    return value


def _positive_int(value: object, field_name: str) -> int:
    if type(value) is not int or value <= 0:
        raise ExperimentContractError(f"{field_name} must be a positive integer")
    return value


def _hex_digest(value: object, field_name: str) -> str:
    if type(value) is not str or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ExperimentContractError(f"{field_name} must be a SHA-256 hex digest")
    return value.lower()


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExperimentContractError("value is not canonical JSON") from exc


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class IdentityRef:
    """An explicit known, unknown or unverified scientific identity."""

    name: Optional[str] = None
    version: Optional[str] = None
    digest: Optional[str] = None
    status: IdentityStatus = IdentityStatus.UNKNOWN

    def __post_init__(self) -> None:
        status = _enum_value(IdentityStatus, self.status, "identity status")
        object.__setattr__(self, "status", status)
        for field_name in ("name", "version"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, _require_text(value, field_name))
        if self.digest is not None:
            object.__setattr__(self, "digest", _hex_digest(self.digest, "digest"))
        if status is IdentityStatus.KNOWN and self.name is None:
            raise ExperimentContractError("KNOWN identity requires a name")

    @classmethod
    def known(
        cls,
        name: str,
        *,
        version: Optional[str] = None,
        digest: Optional[str] = None,
    ) -> "IdentityRef":
        return cls(name=name, version=version, digest=digest, status=IdentityStatus.KNOWN)

    @classmethod
    def unknown(cls) -> "IdentityRef":
        return cls(status=IdentityStatus.UNKNOWN)

    @classmethod
    def unverified(
        cls,
        name: Optional[str] = None,
        *,
        version: Optional[str] = None,
        digest: Optional[str] = None,
    ) -> "IdentityRef":
        return cls(
            name=name,
            version=version,
            digest=digest,
            status=IdentityStatus.UNVERIFIED,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "digest": self.digest,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, path: str = "identity") -> "IdentityRef":
        _strict_keys(
            value,
            {"name", "version", "digest", "status"},
            path=path,
            required={"name", "version", "digest", "status"},
        )
        return cls(
            name=value.get("name"),
            version=value.get("version"),
            digest=value.get("digest"),
            status=_enum_value(IdentityStatus, value["status"], f"{path}.status"),
        )


@dataclass(frozen=True)
class RuntimeComponentConfig:
    """Identity-only configuration for the existing typed runtime roles."""

    planner: IdentityRef = field(default_factory=IdentityRef.unknown)
    retriever: IdentityRef = field(default_factory=IdentityRef.unknown)
    evidence_memory: IdentityRef = field(default_factory=IdentityRef.unknown)
    pre_verifier: IdentityRef = field(default_factory=IdentityRef.unknown)
    generator: IdentityRef = field(default_factory=IdentityRef.unknown)
    claim_decomposer: IdentityRef = field(default_factory=IdentityRef.unknown)
    post_verifier: IdentityRef = field(default_factory=IdentityRef.unknown)
    decision_policy: IdentityRef = field(default_factory=IdentityRef.unknown)
    policy_guard: IdentityRef = field(default_factory=IdentityRef.unknown)
    action_executor: IdentityRef = field(default_factory=IdentityRef.unknown)

    def to_dict(self) -> dict[str, Any]:
        return {
            name: getattr(self, name).to_dict()
            for name in (
                "planner",
                "retriever",
                "evidence_memory",
                "pre_verifier",
                "generator",
                "claim_decomposer",
                "post_verifier",
                "decision_policy",
                "policy_guard",
                "action_executor",
            )
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RuntimeComponentConfig":
        names = {
            "planner",
            "retriever",
            "evidence_memory",
            "pre_verifier",
            "generator",
            "claim_decomposer",
            "post_verifier",
            "decision_policy",
            "policy_guard",
            "action_executor",
        }
        _strict_keys(value, names, path="runtime_components", required=names)
        return cls(
            **{
                name: IdentityRef.from_dict(value[name], path=f"runtime_components.{name}")
                for name in names
            }
        )


@dataclass(frozen=True)
class ExperimentBudget:
    retrieval_rounds: int
    retrieval_top_k: int
    revision_attempts: int
    model_calls: int
    token_budget: Optional[int]
    max_steps: int

    def __post_init__(self) -> None:
        for name in (
            "retrieval_rounds",
            "revision_attempts",
            "model_calls",
        ):
            object.__setattr__(
                self,
                name,
                _non_negative_int(getattr(self, name), name),
            )
        object.__setattr__(
            self,
            "retrieval_top_k",
            _positive_int(self.retrieval_top_k, "retrieval_top_k"),
        )
        object.__setattr__(self, "max_steps", _positive_int(self.max_steps, "max_steps"))
        if self.token_budget is not None:
            object.__setattr__(
                self,
                "token_budget",
                _positive_int(self.token_budget, "token_budget"),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "retrieval_rounds": self.retrieval_rounds,
            "retrieval_top_k": self.retrieval_top_k,
            "revision_attempts": self.revision_attempts,
            "model_calls": self.model_calls,
            "token_budget": self.token_budget,
            "max_steps": self.max_steps,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExperimentBudget":
        names = {
            "retrieval_rounds",
            "retrieval_top_k",
            "revision_attempts",
            "model_calls",
            "token_budget",
            "max_steps",
        }
        _strict_keys(value, names, path="budget", required=names)
        return cls(
            retrieval_rounds=value["retrieval_rounds"],
            retrieval_top_k=value["retrieval_top_k"],
            revision_attempts=value["revision_attempts"],
            model_calls=value["model_calls"],
            token_budget=value["token_budget"],
            max_steps=value["max_steps"],
        )


@dataclass(frozen=True)
class ProviderAuthorization:
    mode: ProviderAuthorizationMode = ProviderAuthorizationMode.NONE
    provider_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        mode = _enum_value(ProviderAuthorizationMode, self.mode, "provider authorization")
        object.__setattr__(self, "mode", mode)
        provider_ids = tuple(_require_text(item, "provider_id") for item in self.provider_ids)
        if len(provider_ids) != len(set(provider_ids)):
            raise ConfigurationError("provider_ids must be unique")
        if mode is ProviderAuthorizationMode.LIVE_AUTHORIZED and not provider_ids:
            raise ConfigurationError("live authorization requires provider_ids")
        if mode is not ProviderAuthorizationMode.LIVE_AUTHORIZED and provider_ids:
            raise ConfigurationError("non-live authorization cannot list live providers")
        object.__setattr__(self, "provider_ids", provider_ids)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode.value, "provider_ids": list(self.provider_ids)}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ProviderAuthorization":
        _strict_keys(
            value,
            {"mode", "provider_ids"},
            path="provider_authorization",
            required={"mode", "provider_ids"},
        )
        if not isinstance(value["provider_ids"], (list, tuple)):
            raise ConfigurationError("provider_authorization.provider_ids must be a list")
        return cls(
            mode=_enum_value(
                ProviderAuthorizationMode,
                value["mode"],
                "provider_authorization.mode",
            ),
            provider_ids=tuple(value["provider_ids"]),
        )


@dataclass(frozen=True)
class RunnerSettings:
    """I5 extension owned by ExperimentConfig; JSON snapshots are immutable.

    Retrieval configuration is the frozen active runtime projection of the I4
    document-index config, not a second set of defaults.
    Operational tracking paths are deliberately excluded from scientific hashing.
    """

    runtime_manifest_hash: str
    source_hash: str
    evidence_asset_hash: str
    index_manifest_hash: str
    retrieval_config_json: str
    role_settings_json: str
    initial_retrieval_limit: int
    corrective_retrieval_limit: int
    temperature: Optional[float]
    max_tokens: int
    observer_mode: str
    artifact_root: str
    mlflow_tracking_uri: Optional[str] = None
    allow_test_split: bool = False
    construction_mode: str = "SYNTHETIC_CALLBACKS"
    dev_policy_json: Optional[str] = None

    def __post_init__(self) -> None:
        for name in ("runtime_manifest_hash", "source_hash", "evidence_asset_hash", "index_manifest_hash"):
            _hex_digest(getattr(self, name), name)
        for name in ("retrieval_config_json", "role_settings_json"):
            value = json.loads(getattr(self, name))
            if not isinstance(value, dict):
                raise ConfigurationError(f"{name} must encode an object")
            _ensure_json_value(value, path=name)
            reject_forbidden_runtime_fields(value, path=name)
            object.__setattr__(self, name, _canonical_json(value).decode("utf-8"))
        if type(self.initial_retrieval_limit) is not int or self.initial_retrieval_limit != 1:
            raise ConfigurationError("initial_retrieval_limit must be 1")
        if type(self.corrective_retrieval_limit) is not int or self.corrective_retrieval_limit not in (0, 1):
            raise ConfigurationError("corrective_retrieval_limit must be 0 or 1")
        if self.allow_test_split is not False:
            raise ConfigurationError("TEST disabled")
        if self.temperature is not None and (type(self.temperature) not in (int, float) or not math.isfinite(self.temperature) or self.temperature < 0):
            raise ConfigurationError("invalid temperature")
        if self.construction_mode not in {"SYNTHETIC_CALLBACKS", "REAL_ADAPTERS_FAKE_OFFLINE", "REAL_ADAPTERS_LIVE"}:
            raise ConfigurationError("unknown construction/transport mode")
        if self.dev_policy_json is not None:
            from .dev_execution import validate_dev_policy
            policy = json.loads(self.dev_policy_json)
            validate_dev_policy(policy)
            object.__setattr__(self, "dev_policy_json", _canonical_json(policy).decode("utf-8"))
        if type(self.max_tokens) is not int or self.max_tokens <= 0:
            raise ConfigurationError("positive max_tokens required")
        if self.observer_mode not in {"local", "local_mlflow"}:
            raise ConfigurationError("canonical local observer is required")
        _require_text(self.artifact_root, "artifact_root")
        if self.observer_mode == "local_mlflow":
            from urllib.parse import urlparse
            uri = urlparse(self.mlflow_tracking_uri or "")
            if (uri.scheme != "http" or uri.hostname not in {"localhost", "127.0.0.1", "::1"}
                    or uri.username or uri.password or uri.query or uri.fragment or uri.path not in {"", "/"}):
                raise ConfigurationError("tracking requires explicit localhost HTTP URI")

    def to_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__
                if (name != "construction_mode" or self.construction_mode != "SYNTHETIC_CALLBACKS")
                and (name != "dev_policy_json" or self.dev_policy_json is not None)}

    def scientific_dict(self) -> dict[str, Any]:
        return {key: value for key, value in self.to_dict().items()
                if key not in {"artifact_root", "mlflow_tracking_uri", "observer_mode"}}

    @property
    def medcpt_query_max_tokens(self) -> int:
        """Expose the authoritative query capacity already frozen in retrieval JSON."""
        try:
            value = json.loads(self.retrieval_config_json)["models"]["query"][
                "effective_max_tokens"]
        except (KeyError, TypeError) as exc:
            raise ConfigurationError("retrieval config lacks MedCPT query capacity") from exc
        if type(value) is not int or value < 1:
            raise ConfigurationError("invalid MedCPT query capacity")
        return value

    @property
    def corrective_query_max_tokens(self) -> int:
        from .retrieval_contracts import query_envelope_from_retrieval
        return query_envelope_from_retrieval(json.loads(self.retrieval_config_json)).corrective_query_max_tokens

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "RunnerSettings":
        names = set(cls.__dataclass_fields__)
        _strict_keys(value, names, path="runner_settings", required=names - {"construction_mode", "dev_policy_json"})
        return cls(**value)


@dataclass(frozen=True)
class ExperimentConfig:
    """Versioned, closed configuration for a future experiment runner."""

    schema_version: str
    experiment_family: str
    variant_id: str
    dataset: IdentityRef
    split: IdentityRef
    corpus: IdentityRef
    index: IdentityRef
    runtime_components: RuntimeComponentConfig
    model: IdentityRef
    prompt: IdentityRef
    budget: ExperimentBudget
    seed: Optional[int]
    execution_mode: ExecutionMode
    provider_authorization: ProviderAuthorization
    runner: Optional[RunnerSettings] = None

    def __post_init__(self) -> None:
        if self.schema_version != CONFIG_SCHEMA_VERSION:
            raise ConfigurationError(
                f"unsupported configuration schema: {self.schema_version!r}"
            )
        object.__setattr__(self, "experiment_family", _require_text(self.experiment_family, "experiment_family"))
        object.__setattr__(self, "variant_id", _require_text(self.variant_id, "variant_id"))
        mode = _enum_value(ExecutionMode, self.execution_mode, "execution_mode")
        object.__setattr__(self, "execution_mode", mode)
        if self.seed is not None and type(self.seed) is not int:
            raise ConfigurationError("seed must be an integer or null")
        if mode in {ExecutionMode.SYNTHETIC, ExecutionMode.INFRA_VALIDATION_ONLY} and self.provider_authorization.mode not in {
            ProviderAuthorizationMode.NONE,
            ProviderAuthorizationMode.SYNTHETIC_ONLY,
        }:
            raise ConfigurationError("synthetic mode cannot authorize live providers")
        if mode is ExecutionMode.LIVE_PROVIDER and (
            self.provider_authorization.mode is not ProviderAuthorizationMode.LIVE_AUTHORIZED
        ):
            raise ConfigurationError("live_provider mode requires live authorization")
        if self.runner is not None:
            if not isinstance(self.runner, RunnerSettings):
                raise ConfigurationError("runner must be RunnerSettings")
            if self.split.name == "test":
                raise ConfigurationError("TEST disabled")
            if mode is ExecutionMode.INFRA_VALIDATION_ONLY and self.split.name != "synthetic":
                raise ConfigurationError("I5 infra execution requires synthetic split, not DEV")
            if mode is ExecutionMode.SCIENTIFIC_DEV and self.split.name != "dev":
                raise ConfigurationError("scientific DEV configuration requires dev split")
            if self.budget.retrieval_rounds != self.runner.initial_retrieval_limit + self.runner.corrective_retrieval_limit:
                raise ConfigurationError("total and role retrieval budgets disagree")

    @classmethod
    def synthetic_fixture(cls) -> "ExperimentConfig":
        """Return a fully explicit, non-scientific offline fixture config."""

        synthetic = IdentityRef.known("synthetic-fixture", version="offline-v1")
        components = RuntimeComponentConfig(
            planner=IdentityRef.known("SyntheticObligationPlanner"),
            retriever=IdentityRef.known("SyntheticEvidenceRetriever"),
            evidence_memory=IdentityRef.known("EvidenceMemory"),
            pre_verifier=IdentityRef.known("DeterministicPreVerifier"),
            generator=IdentityRef.known("SyntheticGroundedGenerator"),
            claim_decomposer=IdentityRef.known("SyntheticClaimDecomposer"),
            post_verifier=IdentityRef.known("DeterministicPostVerifier"),
            decision_policy=IdentityRef.known("RulesPolicy"),
            policy_guard=IdentityRef.known("PolicyGuard"),
            action_executor=IdentityRef.known("DeterministicActionExecutor"),
        )
        return cls(
            schema_version=CONFIG_SCHEMA_VERSION,
            experiment_family="foundation",
            variant_id="offline_synthetic_fixture",
            dataset=synthetic,
            split=synthetic,
            corpus=synthetic,
            index=synthetic,
            runtime_components=components,
            model=IdentityRef.known("synthetic-fake-model", version="offline-v1"),
            prompt=IdentityRef.known("synthetic-fixture-prompt", version="v1"),
            budget=ExperimentBudget(
                retrieval_rounds=2,
                retrieval_top_k=4,
                revision_attempts=1,
                model_calls=3,
                token_budget=None,
                max_steps=32,
            ),
            seed=0,
            execution_mode=ExecutionMode.SYNTHETIC,
            provider_authorization=ProviderAuthorization(
                mode=ProviderAuthorizationMode.SYNTHETIC_ONLY
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "experiment_family": self.experiment_family,
            "variant_id": self.variant_id,
            "dataset": self.dataset.to_dict(),
            "split": self.split.to_dict(),
            "corpus": self.corpus.to_dict(),
            "index": self.index.to_dict(),
            "runtime_components": self.runtime_components.to_dict(),
            "model": self.model.to_dict(),
            "prompt": self.prompt.to_dict(),
            "budget": self.budget.to_dict(),
            "seed": self.seed,
            "execution_mode": self.execution_mode.value,
            "provider_authorization": self.provider_authorization.to_dict(),
            **({} if self.runner is None else {"runner": self.runner.to_dict()}),
        }

    def config_hash(self) -> str:
        value = self.to_dict()
        if self.runner is not None:
            value["runner"] = self.runner.scientific_dict()
        return _sha256_bytes(_canonical_json(value))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExperimentConfig":
        names = {
            "schema_version",
            "experiment_family",
            "variant_id",
            "dataset",
            "split",
            "corpus",
            "index",
            "runtime_components",
            "model",
            "prompt",
            "budget",
            "seed",
            "execution_mode",
            "provider_authorization",
        }
        _strict_keys(value, names | {"runner"}, path="experiment_config", required=names)
        return cls(
            schema_version=value["schema_version"],
            experiment_family=value["experiment_family"],
            variant_id=value["variant_id"],
            dataset=IdentityRef.from_dict(value["dataset"], path="dataset"),
            split=IdentityRef.from_dict(value["split"], path="split"),
            corpus=IdentityRef.from_dict(value["corpus"], path="corpus"),
            index=IdentityRef.from_dict(value["index"], path="index"),
            runtime_components=RuntimeComponentConfig.from_dict(value["runtime_components"]),
            model=IdentityRef.from_dict(value["model"], path="model"),
            prompt=IdentityRef.from_dict(value["prompt"], path="prompt"),
            budget=ExperimentBudget.from_dict(value["budget"]),
            seed=value["seed"],
            execution_mode=_enum_value(
                ExecutionMode,
                value["execution_mode"],
                "execution_mode",
            ),
            provider_authorization=ProviderAuthorization.from_dict(
                value["provider_authorization"]
            ),
            runner=None if value.get("runner") is None else RunnerSettings.from_dict(value["runner"]),
        )


_SOURCE_EXCLUDED_PARTS = frozenset(
    {
        ".git",
        ".preservation",
        ".venv",
        "venv",
        "env",
        "artifacts",
        "corpus",
        "corpora",
        "indexes",
        "index",
        "models",
        "weights",
        "cache",
        "metadata_cache",
        "mlruns",
        "runs",
        "local",
        "accounting",
        "reports",
        "outputs",
        "logs",
        "tmp",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
    }
)
_SOURCE_EXCLUDED_SUFFIXES = frozenset(
    {".faiss", ".safetensors", ".bin", ".pt", ".pth", ".sqlite", ".db"}
)

# Scientific dependencies belong to these roots, irrespective of extension.
# Generated bundles/config snapshots live in artifacts/ or experiments/, never
# here. Explicit include_paths may add dependencies, but cannot narrow this set.
SCIENTIFIC_SOURCE_ROOTS = ("dv_ogec_rag", "scripts", "configs", "prompts", "schemas", "scientific_protocols",
                           "research", "qualification", "benchmarks", "experiments")
SCIENTIFIC_SOURCE_FILES = ("requirements.txt", "requirements-tracking.txt", "pyproject.toml", "setup.cfg", "setup.py")
SCIENTIFIC_SOURCE_POLICY = "r6.scientific-dependencies.v1"


def _source_path_excluded(relative_path: Path) -> bool:
    from .local_env import sensitive_path
    if sensitive_path(relative_path):
        return True
    lower_parts = [part.lower() for part in relative_path.parts]
    # Derived M4 reviewer exports may contain independent semantic annotations.
    # They are evidence, never inference dependencies or scientific source.
    if lower_parts[:3] == ['experiments', 'e1_obligation_pre', 'diagnostics']:
        return True
    excluded = _SOURCE_EXCLUDED_PARTS
    if lower_parts and lower_parts[0] in SCIENTIFIC_SOURCE_ROOTS:
        # Scientific models/index/corpus configuration is not the generated
        # model/index/corpus itself. Binary assets remain excluded by suffix.
        excluded = excluded - {"models", "model", "index", "indexes", "corpus", "corpora", "weights"}
    if any(part in excluded or part.endswith("_cache") for part in lower_parts):
        return True
    name = relative_path.name.lower()
    if name == ".env" or name.startswith(".env."):
        return True
    # A tokenizer/schema filename is scientific source, not a credential.
    # Named secret files are excluded before hashing; scientific tokenizer/schema
    # names remain eligible. Secret contents never contribute to source identity.
    return relative_path.suffix.lower() in _SOURCE_EXCLUDED_SUFFIXES


def _relative_source_path(root: Path, path: Path) -> Optional[Path]:
    resolved_root = root.resolve()
    resolved_path = path.resolve()
    try:
        relative = resolved_path.relative_to(resolved_root)
    except ValueError as exc:
        raise ExperimentContractError(
            f"source path is outside workspace root: {path}"
        ) from exc
    if relative == Path(".") or _source_path_excluded(relative):
        return None
    return relative


@dataclass(frozen=True)
class SourceIdentity:
    schema_version: str
    source_files: tuple[str, ...]
    file_hashes: Mapping[str, str]
    source_hash: str
    git_provenance_status: SourceProvenanceStatus
    git_commit: Optional[str]
    hash_is_not_git_commit: bool = True
    git_repository: Optional[bool] = None
    git_root: Optional[str] = None
    git_branch: Optional[str] = None
    git_detached: Optional[bool] = None
    git_dirty: Optional[bool] = None
    git_error: Optional[str] = None

    def __post_init__(self) -> None:
        if self.schema_version not in {
            LEGACY_SOURCE_IDENTITY_SCHEMA_VERSION,
            SOURCE_IDENTITY_SCHEMA_VERSION,
        }:
            raise ExperimentContractError("unsupported source identity schema")
        status = _enum_value(
            SourceProvenanceStatus,
            self.git_provenance_status,
            "git_provenance_status",
        )
        object.__setattr__(self, "git_provenance_status", status)
        files = tuple(self.source_files)
        if len(files) != len(set(files)):
            raise ExperimentContractError("source_files must be unique")
        normalized_files = []
        for item in files:
            if type(item) is not str or not item or Path(item).is_absolute():
                raise ExperimentContractError("source file paths must be relative")
            path = Path(item)
            if ".." in path.parts or _source_path_excluded(path):
                raise ExperimentContractError(f"source file is excluded: {item}")
            normalized_files.append(path.as_posix())
        normalized_files = sorted(normalized_files)
        hashes = {str(key).replace("\\", "/"): value for key, value in self.file_hashes.items()}
        if set(normalized_files) != set(hashes):
            raise ExperimentContractError("source_files and file_hashes must match")
        hashes = {key: _hex_digest(value, f"file_hashes.{key}") for key, value in hashes.items()}
        if _hex_digest(self.source_hash, "source_hash") != self.source_hash.lower():
            raise ExperimentContractError("source_hash must be lowercase SHA-256")
        if self.git_commit is not None:
            _require_text(self.git_commit, "git_commit")
        if self.git_root is not None:
            _require_text(self.git_root, "git_root")
            if not Path(self.git_root).is_absolute():
                raise ExperimentContractError("git_root must be absolute")
        if self.git_branch is not None:
            _require_text(self.git_branch, "git_branch")
        for field_name, value in (
            ("git_repository", self.git_repository),
            ("git_detached", self.git_detached),
            ("git_dirty", self.git_dirty),
        ):
            if value is not None and type(value) is not bool:
                raise ExperimentContractError(f"{field_name} must be a boolean or null")
        if type(self.hash_is_not_git_commit) is not bool or not self.hash_is_not_git_commit:
            raise ExperimentContractError("source hash must not be represented as a Git commit")
        if self.schema_version == SOURCE_IDENTITY_SCHEMA_VERSION:
            if status is SourceProvenanceStatus.GIT_VERIFIED:
                if self.git_repository is not True:
                    raise ExperimentContractError("verified Git provenance requires a repository")
                if self.git_root is None:
                    raise ExperimentContractError("verified Git provenance requires an absolute root")
                if self.git_commit is None or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", self.git_commit):
                    raise ExperimentContractError("verified Git provenance requires a full commit ID")
                if type(self.git_detached) is not bool or type(self.git_dirty) is not bool:
                    raise ExperimentContractError("verified Git provenance requires branch and dirty state")
                if self.git_detached:
                    if self.git_branch is not None:
                        raise ExperimentContractError("detached Git provenance cannot have a branch")
                elif self.git_branch is None:
                    raise ExperimentContractError("attached Git provenance requires a branch")
                else:
                    _require_text(self.git_branch, "git_branch")
                if self.git_error is not None:
                    raise ExperimentContractError("verified Git provenance cannot have a Git error")
            elif status is SourceProvenanceStatus.NON_GIT:
                if self.git_repository is not False or any(
                    item is not None
                    for item in (
                        self.git_root,
                        self.git_commit,
                        self.git_branch,
                        self.git_detached,
                        self.git_dirty,
                        self.git_error,
                    )
                ):
                    raise ExperimentContractError("non-Git provenance cannot contain Git metadata")
            elif status is SourceProvenanceStatus.UNKNOWN:
                if self.git_repository is False:
                    raise ExperimentContractError("unknown Git provenance has an invalid repository state")
                if self.git_error is None:
                    raise ExperimentContractError("unknown Git provenance requires an error code")
                _require_text(self.git_error, "git_error")
            else:
                raise ExperimentContractError("legacy provenance statuses require the v1 schema")
        object.__setattr__(self, "source_files", tuple(normalized_files))
        object.__setattr__(self, "file_hashes", dict(sorted(hashes.items())))
        object.__setattr__(self, "source_hash", self.source_hash.lower())

    def to_dict(self) -> dict[str, Any]:
        value = {
            "schema_version": self.schema_version,
            "source_files": list(self.source_files),
            "file_hashes": dict(self.file_hashes),
            "source_hash": self.source_hash,
            "git_provenance_status": self.git_provenance_status.value,
            "git_commit": self.git_commit,
            "hash_is_not_git_commit": self.hash_is_not_git_commit,
        }
        if self.schema_version == SOURCE_IDENTITY_SCHEMA_VERSION:
            value.update(
                {
                    "git_repository": self.git_repository,
                    "git_root": self.git_root,
                    "git_branch": self.git_branch,
                    "git_detached": self.git_detached,
                    "git_dirty": self.git_dirty,
                    "git_error": self.git_error,
                }
            )
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SourceIdentity":
        legacy_names = {
            "schema_version",
            "source_files",
            "file_hashes",
            "source_hash",
            "git_provenance_status",
            "git_commit",
            "hash_is_not_git_commit",
        }
        schema_version = value.get("schema_version")
        names = set(legacy_names)
        if schema_version == SOURCE_IDENTITY_SCHEMA_VERSION:
            names.update(
                {
                    "git_repository",
                    "git_root",
                    "git_branch",
                    "git_detached",
                    "git_dirty",
                    "git_error",
                }
            )
        _strict_keys(value, names, path="source_identity", required=names)
        return cls(
            schema_version=schema_version,
            source_files=tuple(value["source_files"]),
            file_hashes=value["file_hashes"],
            source_hash=value["source_hash"],
            git_provenance_status=_enum_value(
                SourceProvenanceStatus,
                value["git_provenance_status"],
                "source_identity.git_provenance_status",
            ),
            git_commit=value["git_commit"],
            hash_is_not_git_commit=value["hash_is_not_git_commit"],
            git_repository=value.get("git_repository"),
            git_root=value.get("git_root"),
            git_branch=value.get("git_branch"),
            git_detached=value.get("git_detached"),
            git_dirty=value.get("git_dirty"),
            git_error=value.get("git_error"),
        )


def _has_git_metadata_directory(workspace: Path) -> bool:
    current = workspace
    while True:
        if (current / ".git").exists():
            return True
        parent = current.parent
        if parent == current:
            return False
        current = parent


def _capture_git_metadata(workspace: Path) -> dict[str, Any]:
    """Return verified Git metadata or an explicit non-Git/unknown state."""

    if not _has_git_metadata_directory(workspace):
        return {
            "git_provenance_status": SourceProvenanceStatus.NON_GIT,
            "git_repository": False,
            "git_root": None,
            "git_commit": None,
            "git_branch": None,
            "git_detached": None,
            "git_dirty": None,
            "git_error": None,
        }

    if shutil.which("git") is None:
        return {
            "git_provenance_status": SourceProvenanceStatus.UNKNOWN,
            "git_repository": None,
            "git_root": None,
            "git_commit": None,
            "git_branch": None,
            "git_detached": None,
            "git_dirty": None,
            "git_error": "GIT_COMMAND_UNAVAILABLE",
        }

    def run_git(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(workspace), *arguments],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )

    partial: dict[str, Any] = {
        "git_provenance_status": SourceProvenanceStatus.UNKNOWN,
        "git_repository": None,
        "git_root": None,
        "git_commit": None,
        "git_branch": None,
        "git_detached": None,
        "git_dirty": None,
        "git_error": "GIT_METADATA_INCOMPLETE",
    }
    try:
        root_result = run_git("rev-parse", "--show-toplevel")
        if root_result.returncode != 0 or not root_result.stdout.strip():
            return partial
        git_root = Path(root_result.stdout.strip()).resolve()
        if not git_root.is_dir():
            return partial
        nearest_marker = next((parent for parent in (workspace, *workspace.parents)
                               if (parent / ".git").exists()), None)
        # Git may skip a malformed nested marker and discover an outer repo.
        # That outer commit cannot establish provenance for this source root.
        if nearest_marker is None or git_root != nearest_marker.resolve():
            return partial
        partial["git_repository"] = True
        partial["git_root"] = str(git_root)

        head_result = run_git("rev-parse", "--verify", "HEAD^{commit}")
        commit = head_result.stdout.strip().lower()
        if head_result.returncode != 0 or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
            return partial
        partial["git_commit"] = commit

        branch_result = run_git("symbolic-ref", "--quiet", "--short", "HEAD")
        if branch_result.returncode == 0 and branch_result.stdout.strip():
            partial["git_branch"] = branch_result.stdout.strip()
            partial["git_detached"] = False
        elif branch_result.returncode == 1:
            partial["git_detached"] = True
        else:
            return partial

        status_result = run_git("status", "--porcelain=v1", "--untracked-files=all")
        if status_result.returncode != 0:
            return partial
        partial["git_dirty"] = bool(status_result.stdout.strip())
        partial["git_provenance_status"] = SourceProvenanceStatus.GIT_VERIFIED
        partial["git_error"] = None
        return partial
    except (OSError, subprocess.TimeoutExpired):
        partial["git_error"] = "GIT_COMMAND_FAILED"
        return partial


def build_source_identity(
    root: Path | str,
    *,
    include_paths: Optional[Sequence[Path | str]] = None,
) -> SourceIdentity:
    """Hash a bounded source allowlist without Git or artifact contents.

    All non-generated files in SCIENTIFIC_SOURCE_ROOTS are included, including
    JSON/YAML policy, templates and schemas. Explicit paths only add coverage.
    External assets require separate pinned identities, never source guessing.
    """

    workspace = Path(root).resolve()
    if not workspace.exists() or not workspace.is_dir():
        raise ExperimentContractError("source identity root must be an existing directory")
    candidates: list[Path] = []
    for relative in SCIENTIFIC_SOURCE_ROOTS:
        directory = workspace / relative
        if directory.is_dir():
            # Generated trees never contribute to this identity. Prune them
            # before traversal, rather than resolving thousands of run/cache
            # paths at every source-bound role check. Included files still use
            # the exact same resolution, exclusion and hash validation below.
            for current, directories, names in os.walk(directory, followlinks=False):
                parent = Path(current)
                directories[:] = [name for name in directories
                    if not _source_path_excluded((parent / name).relative_to(workspace))]
                candidates.extend(parent / name for name in names if (parent / name).is_file())
    candidates.extend(workspace / name for name in SCIENTIFIC_SOURCE_FILES if (workspace / name).is_file())
    if include_paths is not None:
        for raw_path in include_paths:
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = workspace / candidate
            if not candidate.exists():
                raise ExperimentContractError(f"source path does not exist: {raw_path}")
            if candidate.is_dir():
                candidates.extend(path for path in candidate.rglob("*") if path.is_file())
            else:
                candidates.append(candidate)

    files: dict[str, str] = {}
    for candidate in candidates:
        relative = _relative_source_path(workspace, candidate)
        if relative is None:
            continue
        if relative.suffix.lower() in {".pyc", ".pyo", ".log", ".tmp"}:
            continue
        key = relative.as_posix()
        files[key] = _sha256_file(candidate.resolve())
    ordered_files = tuple(sorted(files))
    source_lines = "".join(f"{name}\0{files[name]}\n" for name in ordered_files).encode("utf-8")
    return SourceIdentity(
        schema_version=SOURCE_IDENTITY_SCHEMA_VERSION,
        source_files=ordered_files,
        file_hashes=files,
        source_hash=_sha256_bytes(source_lines),
        **_capture_git_metadata(workspace),
    )


_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_NON_IDENTIFIER = re.compile(r"[^a-zA-Z0-9]+")


def normalize_runtime_field_name(value: object) -> str:
    text = _CAMEL_BOUNDARY.sub(r"\1_\2", str(value))
    return _NON_IDENTIFIER.sub("_", text).strip("_").lower()


FORBIDDEN_RUNTIME_FIELDS = frozenset(
    {
        "answer",
        "answer_key",
        "correct_answer",
        "correct_choice",
        "evaluator",
        "evaluation",
        "evaluator_annotation",
        "evaluator_annotations",
        "gold",
        "gold_answer",
        "gold_answers",
        "gold_label",
        "gold_labels",
        "gold_obligation",
        "gold_obligations",
        "gold_path",
        "gold_paths",
        "gold_query_pair_id",
        "gold_query_source_record",
        "ground_truth",
        "ground_truth_answer",
        "ground_truth_label",
        "hidden_evaluator",
        "hidden_label",
        "hidden_labels",
        "human_label",
        "human_labels",
        "expected_answer",
        "expected_label",
        "expected_outcome",
        "oracle",
        "oracle_source_record",
        "reference",
        "reference_answer",
        "reference_answers",
        "reference_outcome",
        "reference_path",
        "reference_paths",
        "accepted_path",
        "accepted_paths",
        "accepted_evidence_path",
        "accepted_evidence_paths",
        "material_obligation_gold",
        "reviewer_annotation",
        "reviewer_annotations",
        "sufficient_path",
        "sufficient_paths",
        "support_label",
        "support_labels",
        "test_metric",
        "test_metrics",
        "test_gold",
        "test_gold_label",
        "test_gold_answer",
        "canonical_intent",
        "canonical_mo_structure",
        "canonical_material_obligations",
        "evidence_path_ids",
        "evidence_paths",
        "material_obligation_coverage",
        "reviewer_metadata",
        "audit_lineage",
        "dev_gold",
    }
)


def reject_forbidden_runtime_fields(
    value: object,
    *,
    path: str = "record",
    error_type: Type[ValueError] = GoldIsolationError,
) -> None:
    """Recursively reject evaluator/gold keys, including common aliases."""

    active: set[int] = set()

    def walk(current: object, current_path: str) -> None:
        if isinstance(current, Mapping):
            marker = id(current)
            if marker in active:
                raise error_type(f"cyclic runtime mapping at {current_path}")
            active.add(marker)
            try:
                for key, nested in current.items():
                    normalized = normalize_runtime_field_name(key)
                    if normalized in FORBIDDEN_RUNTIME_FIELDS:
                        raise error_type(
                            f"forbidden runtime field: {current_path}.{key}"
                        )
                    walk(nested, f"{current_path}.{key}")
            finally:
                active.remove(marker)
            return
        if isinstance(current, (tuple, list, set, frozenset)):
            marker = id(current)
            if marker in active:
                raise error_type(f"cyclic runtime sequence at {current_path}")
            active.add(marker)
            try:
                for index, nested in enumerate(current):
                    walk(nested, f"{current_path}[{index}]")
            finally:
                active.remove(marker)

    walk(value, path)


def _ensure_json_value(value: object, *, path: str = "value") -> None:
    if value is None or type(value) in {str, bool, int}:
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise GoldIsolationError(f"non-finite number at {path}")
        return
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if type(key) is not str:
                raise GoldIsolationError(f"non-text key at {path}")
            _ensure_json_value(nested, path=f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            _ensure_json_value(nested, path=f"{path}[{index}]")
        return
    raise GoldIsolationError(f"non-JSON runtime value at {path}")


_RUNTIME_INPUT_FIELDS = frozenset({"schema_version", "run_id", "question_text", "metadata"})
_RUNTIME_METADATA_FIELDS = frozenset(
    {"source_id", "question_type", "locale", "domain", "tags", "request_id"}
)


@dataclass(frozen=True)
class GoldFreeRuntimeInput:
    """Allowlisted external input that can be converted to RuntimeQuestion."""

    schema_version: str
    run_id: str
    question_text: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.schema_version != RUNTIME_INPUT_SCHEMA_VERSION:
            raise GoldIsolationError("unsupported runtime input schema")
        object.__setattr__(self, "run_id", _require_text(self.run_id, "run_id"))
        object.__setattr__(self, "question_text", _require_text(self.question_text, "question_text"))
        if not isinstance(self.metadata, Mapping):
            raise GoldIsolationError("runtime metadata must be a mapping")
        reject_forbidden_runtime_fields(self.metadata, path="metadata")
        _ensure_json_value(self.metadata, path="metadata")
        unknown = set(self.metadata) - _RUNTIME_METADATA_FIELDS
        if unknown:
            raise GoldIsolationError(
                "unknown runtime metadata fields: " + ", ".join(sorted(unknown))
            )
        normalized_metadata: dict[str, Any] = {}
        for key, value in self.metadata.items():
            if key == "tags":
                if not isinstance(value, (list, tuple)) or any(
                    type(tag) is not str or not tag.strip() for tag in value
                ):
                    raise GoldIsolationError("runtime metadata.tags must be a sequence of non-empty text")
                normalized_metadata[key] = tuple(value)
            elif type(value) is not str or not value.strip():
                raise GoldIsolationError(
                    f"runtime metadata.{key} must be non-empty text"
                )
            else:
                normalized_metadata[key] = value
        object.__setattr__(self, "metadata", MappingProxyType(normalized_metadata))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "GoldFreeRuntimeInput":
        reject_forbidden_runtime_fields(value, path="runtime_input")
        _strict_keys(
            value,
            _RUNTIME_INPUT_FIELDS,
            path="runtime_input",
            required={"schema_version", "run_id", "question_text"},
        )
        return cls(
            schema_version=value["schema_version"],
            run_id=value["run_id"],
            question_text=value["question_text"],
            metadata=value.get("metadata", {}),
        )

    def to_dict(self) -> dict[str, Any]:
        metadata = dict(self.metadata)
        if "tags" in metadata:
            metadata["tags"] = list(metadata["tags"])
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "question_text": self.question_text,
            "metadata": metadata,
        }

    def to_runtime_question(self) -> RuntimeQuestion:
        return RuntimeQuestion(
            run_id=self.run_id,
            question_text=self.question_text,
            metadata=dict(self.metadata),
        )


@dataclass(frozen=True)
class EvaluatorCase:
    """Evaluator-only input; never accepted by the runtime adapter."""

    schema_version: str
    case_id: str
    gold: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.schema_version != EVALUATOR_CASE_SCHEMA_VERSION:
            raise ExperimentContractError("unsupported evaluator case schema")
        object.__setattr__(self, "case_id", _require_text(self.case_id, "case_id"))
        if not isinstance(self.gold, Mapping):
            raise ExperimentContractError("evaluator gold must be a mapping")
        _ensure_json_value(self.gold, path="evaluator.gold")
        object.__setattr__(self, "gold", dict(self.gold))

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvaluatorCase":
        names = {"schema_version", "case_id", "gold"}
        _strict_keys(value, names, path="evaluator_case", required=names)
        return cls(
            schema_version=value["schema_version"],
            case_id=value["case_id"],
            gold=value["gold"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "gold": dict(self.gold),
        }


@dataclass(frozen=True)
class OperationalFailure:
    stage: str
    provider_id: str
    code: str
    retryable: bool
    attempt: int
    safe_message: str

    def __post_init__(self) -> None:
        for name in ("stage", "provider_id", "code", "safe_message"):
            object.__setattr__(self, name, _require_text(getattr(self, name), name))
        if type(self.retryable) is not bool:
            raise ExperimentContractError("retryable must be boolean")
        object.__setattr__(self, "attempt", _positive_int(self.attempt, "attempt"))

    @classmethod
    def from_provider_error(cls, error: ProviderError) -> "OperationalFailure":
        return cls(
            stage=error.stage,
            provider_id=error.provider_id,
            code=error.code,
            retryable=error.retryable,
            attempt=error.attempt,
            safe_message=error.safe_message,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "provider_id": self.provider_id,
            "code": self.code,
            "retryable": self.retryable,
            "attempt": self.attempt,
            "safe_message": self.safe_message,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, path: str = "failure") -> "OperationalFailure":
        names = {"stage", "provider_id", "code", "retryable", "attempt", "safe_message"}
        _strict_keys(value, names, path=path, required=names)
        return cls(**dict(value))


@dataclass(frozen=True)
class EvidenceReference:
    evidence_id: str
    source_ref: str
    provider_id: Optional[str]
    locator: Optional[str]
    retrieval_round: Optional[int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", _require_text(self.evidence_id, "evidence_id"))
        object.__setattr__(self, "source_ref", _require_text(self.source_ref, "source_ref"))
        for name in ("provider_id", "locator"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _require_text(value, name))
        if self.retrieval_round is not None:
            object.__setattr__(
                self,
                "retrieval_round",
                _non_negative_int(self.retrieval_round, "retrieval_round"),
            )

    @classmethod
    def from_item(cls, item: EvidenceItem) -> "EvidenceReference":
        provenance = item.provenance
        return cls(
            evidence_id=item.evidence_id,
            source_ref=item.source_ref,
            provider_id=None if provenance is None else provenance.provider_id,
            locator=None if provenance is None else provenance.locator,
            retrieval_round=None if provenance is None else provenance.retrieval_round,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "source_ref": self.source_ref,
            "provider_id": self.provider_id,
            "locator": self.locator,
            "retrieval_round": self.retrieval_round,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvidenceReference":
        names = {"evidence_id", "source_ref", "provider_id", "locator", "retrieval_round"}
        _strict_keys(value, names, path="evidence_reference", required=names)
        return cls(**dict(value))


@dataclass(frozen=True)
class ActionRecord:
    step: int
    phase_before: RuntimePhase
    phase_after: RuntimePhase
    action: Optional[ActionKind]
    reason_code: str
    backend_id: Optional[str]
    guard_passed: bool
    progressed: Optional[bool]

    def __post_init__(self) -> None:
        object.__setattr__(self, "step", _non_negative_int(self.step, "step"))
        object.__setattr__(self, "phase_before", _enum_value(RuntimePhase, self.phase_before, "phase_before"))
        object.__setattr__(self, "phase_after", _enum_value(RuntimePhase, self.phase_after, "phase_after"))
        if self.action is not None:
            object.__setattr__(self, "action", _enum_value(ActionKind, self.action, "action"))
        object.__setattr__(self, "reason_code", _require_text(self.reason_code, "reason_code"))
        if self.backend_id is not None:
            object.__setattr__(self, "backend_id", _require_text(self.backend_id, "backend_id"))
        if type(self.guard_passed) is not bool:
            raise ExperimentContractError("guard_passed must be boolean")
        if self.progressed is not None and type(self.progressed) is not bool:
            raise ExperimentContractError("progressed must be boolean or null")

    @classmethod
    def from_trace_event(cls, event: TraceEvent) -> "ActionRecord":
        return cls(
            step=event.step,
            phase_before=event.phase_before,
            phase_after=event.phase_after,
            action=event.action,
            reason_code=event.reason_code,
            backend_id=event.backend_id,
            guard_passed=event.guard_passed,
            progressed=event.progressed,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "phase_before": self.phase_before.value,
            "phase_after": self.phase_after.value,
            "action": None if self.action is None else self.action.value,
            "reason_code": self.reason_code,
            "backend_id": self.backend_id,
            "guard_passed": self.guard_passed,
            "progressed": self.progressed,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ActionRecord":
        names = {
            "step",
            "phase_before",
            "phase_after",
            "action",
            "reason_code",
            "backend_id",
            "guard_passed",
            "progressed",
        }
        _strict_keys(value, names, path="action", required=names)
        return cls(
            step=value["step"],
            phase_before=value["phase_before"],
            phase_after=value["phase_after"],
            action=value["action"],
            reason_code=value["reason_code"],
            backend_id=value["backend_id"],
            guard_passed=value["guard_passed"],
            progressed=value["progressed"],
        )


@dataclass(frozen=True)
class PreVerificationRecord:
    status: VerificationStatus
    observations: tuple[VerificationObservation, ...]
    uncovered_obligation_ids: tuple[str, ...]
    unresolved_discrepancy_ids: tuple[str, ...]

    @classmethod
    def from_runtime(cls, observation: PreVerificationObservation) -> "PreVerificationRecord":
        return cls(
            status=observation.status,
            observations=observation.observations,
            uncovered_obligation_ids=observation.uncovered_obligation_ids,
            unresolved_discrepancy_ids=observation.unresolved_discrepancy_ids,
        )

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", _enum_value(VerificationStatus, self.status, "pre.status"))
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(self, "uncovered_obligation_ids", tuple(self.uncovered_obligation_ids))
        object.__setattr__(self, "unresolved_discrepancy_ids", tuple(self.unresolved_discrepancy_ids))

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "observations": [
                {
                    "obligation_id": item.obligation_id,
                    "coverage": item.coverage.value,
                    "source_validity": item.source_validity.value,
                    "evidence_ids": list(item.evidence_ids),
                    "discrepancy_ids": list(item.discrepancy_ids),
                }
                for item in self.observations
            ],
            "uncovered_obligation_ids": list(self.uncovered_obligation_ids),
            "unresolved_discrepancy_ids": list(self.unresolved_discrepancy_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PreVerificationRecord":
        names = {
            "status",
            "observations",
            "uncovered_obligation_ids",
            "unresolved_discrepancy_ids",
        }
        _strict_keys(value, names, path="pre_verification", required=names)
        observations = []
        for item in value["observations"]:
            _strict_keys(
                item,
                {"obligation_id", "coverage", "source_validity", "evidence_ids", "discrepancy_ids"},
                path="pre_verification.observation",
                required={"obligation_id", "coverage", "source_validity", "evidence_ids", "discrepancy_ids"},
            )
            observations.append(
                VerificationObservation(
                    obligation_id=item["obligation_id"],
                    coverage=_enum_value(EvidenceCoverage, item["coverage"], "coverage"),
                    source_validity=_enum_value(SourceValidity, item["source_validity"], "source_validity"),
                    evidence_ids=tuple(item["evidence_ids"]),
                    discrepancy_ids=tuple(item["discrepancy_ids"]),
                )
            )
        return cls(
            status=value["status"],
            observations=tuple(observations),
            uncovered_obligation_ids=tuple(value["uncovered_obligation_ids"]),
            unresolved_discrepancy_ids=tuple(value["unresolved_discrepancy_ids"]),
        )


@dataclass(frozen=True)
class ClaimVerificationRecord:
    claim_id: str
    support: ClaimSupport
    evidence_ids: tuple[str, ...]
    discrepancy_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "claim_id", _require_text(self.claim_id, "claim_id"))
        object.__setattr__(self, "support", _enum_value(ClaimSupport, self.support, "support"))
        object.__setattr__(self, "evidence_ids", tuple(self.evidence_ids))
        object.__setattr__(self, "discrepancy_ids", tuple(self.discrepancy_ids))

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "support": self.support.value,
            "evidence_ids": list(self.evidence_ids),
            "discrepancy_ids": list(self.discrepancy_ids),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ClaimVerificationRecord":
        names = {"claim_id", "support", "evidence_ids", "discrepancy_ids"}
        _strict_keys(value, names, path="post_verification.claim_observation", required=names)
        return cls(
            claim_id=value["claim_id"],
            support=value["support"],
            evidence_ids=tuple(value["evidence_ids"]),
            discrepancy_ids=tuple(value["discrepancy_ids"]),
        )


@dataclass(frozen=True)
class PostVerificationRecord:
    status: PostVerificationStatus
    claim_observations: tuple[ClaimVerificationRecord, ...]
    unresolved_hard_failure_ids: tuple[str, ...]
    revision_possible: bool
    answer_coverage: AnswerCoverage
    unaddressed_obligation_ids: tuple[str, ...]
    decision_receipt_json: Optional[str] = None

    @classmethod
    def from_runtime(cls, observation: PostVerificationObservation) -> "PostVerificationRecord":
        from .post_decision import CanonicalPostVerificationObservation, _json, validate_canonical_post
        canonical = isinstance(observation, CanonicalPostVerificationObservation)
        if canonical:
            validate_canonical_post(observation)
        claim_observations = tuple(
            ClaimVerificationRecord(
                claim_id=item.claim_id,
                support=item.support,
                evidence_ids=item.evidence_ids,
                discrepancy_ids=item.discrepancy_ids,
            )
            for item in observation.claim_observations
        )
        return cls(
            status=observation.status,
            claim_observations=claim_observations,
            unresolved_hard_failure_ids=observation.unresolved_hard_failure_ids,
            revision_possible=observation.revision_possible,
            answer_coverage=observation.answer_coverage,
            unaddressed_obligation_ids=observation.unaddressed_obligation_ids,
            decision_receipt_json=json.dumps(_json(observation), sort_keys=True, separators=(",", ":")) if canonical else None,
        )

    def __post_init__(self) -> None:
        from .post_decision import SemanticDecision, canonical_from_dict
        object.__setattr__(self, "status", _enum_value(
            PostVerificationStatus if self.decision_receipt_json is None else SemanticDecision, self.status, "post.status"))
        observations = tuple(self.claim_observations)
        if not all(isinstance(item, ClaimVerificationRecord) for item in observations):
            raise ExperimentContractError("post claim observations must be typed")
        object.__setattr__(self, "claim_observations", observations)
        object.__setattr__(self, "unresolved_hard_failure_ids", tuple(self.unresolved_hard_failure_ids))
        object.__setattr__(self, "unaddressed_obligation_ids", tuple(self.unaddressed_obligation_ids))
        object.__setattr__(self, "answer_coverage", _enum_value(AnswerCoverage, self.answer_coverage, "answer_coverage"))
        if type(self.revision_possible) is not bool:
            raise ExperimentContractError("revision_possible must be boolean")
        if self.decision_receipt_json is not None:
            post = canonical_from_dict(json.loads(self.decision_receipt_json))
            if (post.status != self.status or post.answer_coverage != self.answer_coverage
                    or post.revision_possible != self.revision_possible
                    or post.unresolved_hard_failure_ids != self.unresolved_hard_failure_ids
                    or post.unaddressed_obligation_ids != self.unaddressed_obligation_ids
                    or tuple((o.claim_id, o.support, o.evidence_ids, o.discrepancy_ids) for o in post.claim_observations)
                    != tuple((o.claim_id, o.support, o.evidence_ids, o.discrepancy_ids) for o in self.claim_observations)):
                raise ExperimentContractError("post decision record disagrees with canonical receipt")

    def to_dict(self) -> dict[str, Any]:
        result = {
            "status": self.status.value,
            "claim_observations": [item.to_dict() for item in self.claim_observations],
            "unresolved_hard_failure_ids": list(self.unresolved_hard_failure_ids),
            "revision_possible": self.revision_possible,
            "answer_coverage": self.answer_coverage.value,
            "unaddressed_obligation_ids": list(self.unaddressed_obligation_ids),
        }
        if self.decision_receipt_json is not None:
            result["decision_receipt"] = json.loads(self.decision_receipt_json)
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PostVerificationRecord":
        names = {
            "status",
            "claim_observations",
            "unresolved_hard_failure_ids",
            "revision_possible",
            "answer_coverage",
            "unaddressed_obligation_ids",
        }
        if "decision_receipt" in value:
            names.add("decision_receipt")
        _strict_keys(value, names, path="post_verification", required=names)
        observations = tuple(
            ClaimVerificationRecord.from_dict(item)
            for item in value["claim_observations"]
        )
        return cls(
            status=value["status"],
            claim_observations=observations,
            unresolved_hard_failure_ids=tuple(value["unresolved_hard_failure_ids"]),
            revision_possible=value["revision_possible"],
            answer_coverage=value["answer_coverage"],
            unaddressed_obligation_ids=tuple(value["unaddressed_obligation_ids"]),
            decision_receipt_json=json.dumps(value["decision_receipt"], sort_keys=True, separators=(",", ":"))
                if "decision_receipt" in value else None,
        )


@dataclass(frozen=True)
class ModelUsageRecord:
    role: str
    request_id: str
    model: Optional[str]
    status: str
    latency_ms: Optional[float]
    input_tokens: Optional[int]
    cached_input_tokens: Optional[int]
    output_tokens: Optional[int]
    reasoning_tokens: Optional[int]
    total_tokens: Optional[int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", _require_text(self.role, "role"))
        object.__setattr__(self, "request_id", _require_text(self.request_id, "request_id"))
        object.__setattr__(self, "status", _require_text(self.status, "status"))
        if self.model is not None:
            object.__setattr__(self, "model", _require_text(self.model, "model"))
        if self.latency_ms is not None and (
            type(self.latency_ms) not in {int, float} or self.latency_ms < 0
        ):
            raise ExperimentContractError("latency_ms must be non-negative or null")
        for name in (
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
        ):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _non_negative_int(value, name))

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "request_id": self.request_id,
            "model": self.model,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ModelUsageRecord":
        names = {
            "role",
            "request_id",
            "model",
            "status",
            "latency_ms",
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
        }
        _strict_keys(value, names, path="model_usage", required=names)
        return cls(**dict(value))

    @classmethod
    def from_telemetry(cls, value: Mapping[str, Any]) -> "ModelUsageRecord":
        """Adapt the existing LLM telemetry projection without importing an SDK."""

        names = {
            "role",
            "operation",
            "request_id",
            "requested_model",
            "returned_model",
            "status",
            "latency_ms",
            "usage",
            "error_code",
        }
        _strict_keys(value, names, path="llm_telemetry", required=names)
        usage = value["usage"]
        if usage is None:
            usage = {}
        usage_names = {
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "total_tokens",
        }
        _strict_keys(usage, usage_names, path="llm_telemetry.usage")
        return cls(
            role=value["role"],
            request_id=value["request_id"],
            model=value["returned_model"] or value["requested_model"],
            status=value["status"],
            latency_ms=value["latency_ms"],
            input_tokens=usage.get("input_tokens"),
            cached_input_tokens=usage.get("cached_input_tokens"),
            output_tokens=usage.get("output_tokens"),
            reasoning_tokens=usage.get("reasoning_tokens"),
            total_tokens=usage.get("total_tokens"),
        )


@dataclass(frozen=True)
class TrajectoryRecord:
    schema_version: str
    run_id: str
    question_id: str
    execution_mode: ExecutionMode
    actions: tuple[ActionRecord, ...]
    pre_verification: Optional[PreVerificationRecord]
    post_verification: Optional[PostVerificationRecord]
    model_usage: tuple[ModelUsageRecord, ...]
    failures: tuple[OperationalFailure, ...]
    terminal_reason: Optional[str]

    def __post_init__(self) -> None:
        if self.schema_version != TRAJECTORY_SCHEMA_VERSION:
            raise ExperimentContractError("unsupported trajectory schema")
        object.__setattr__(self, "run_id", _require_text(self.run_id, "run_id"))
        object.__setattr__(self, "question_id", _require_text(self.question_id, "question_id"))
        object.__setattr__(self, "execution_mode", _enum_value(ExecutionMode, self.execution_mode, "execution_mode"))
        object.__setattr__(self, "actions", tuple(self.actions))
        object.__setattr__(self, "model_usage", tuple(self.model_usage))
        object.__setattr__(self, "failures", tuple(self.failures))
        if self.terminal_reason is not None:
            object.__setattr__(self, "terminal_reason", _require_text(self.terminal_reason, "terminal_reason"))

    @classmethod
    def from_state(
        cls,
        state: ControllerState,
        *,
        question_id: Optional[str] = None,
        execution_mode: ExecutionMode = ExecutionMode.SYNTHETIC,
        model_usage: Sequence[ModelUsageRecord] = (),
    ) -> "TrajectoryRecord":
        failures = [
            OperationalFailure.from_provider_error(event.provider_error)
            for event in state.trace.events
            if event.provider_error is not None
        ]
        if state.last_error is not None and not failures:
            failures.append(OperationalFailure.from_provider_error(state.last_error))
        return cls(
            schema_version=TRAJECTORY_SCHEMA_VERSION,
            run_id=state.question.run_id,
            question_id=question_id or state.question.run_id,
            execution_mode=execution_mode,
            actions=tuple(ActionRecord.from_trace_event(event) for event in state.trace.events),
            pre_verification=(
                None
                if state.pre_verification is None
                else PreVerificationRecord.from_runtime(state.pre_verification)
            ),
            post_verification=(
                None
                if state.post_verification is None
                else PostVerificationRecord.from_runtime(state.post_verification)
            ),
            model_usage=tuple(model_usage),
            failures=tuple(failures),
            terminal_reason=state.terminal_reason,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "question_id": self.question_id,
            "execution_mode": self.execution_mode.value,
            "actions": [item.to_dict() for item in self.actions],
            "pre_verification": None if self.pre_verification is None else self.pre_verification.to_dict(),
            "post_verification": None if self.post_verification is None else self.post_verification.to_dict(),
            "model_usage": [item.to_dict() for item in self.model_usage],
            "failures": [item.to_dict() for item in self.failures],
            "terminal_reason": self.terminal_reason,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "TrajectoryRecord":
        names = {
            "schema_version",
            "run_id",
            "question_id",
            "execution_mode",
            "actions",
            "pre_verification",
            "post_verification",
            "model_usage",
            "failures",
            "terminal_reason",
        }
        _strict_keys(value, names, path="trajectory", required=names)
        return cls(
            schema_version=value["schema_version"],
            run_id=value["run_id"],
            question_id=value["question_id"],
            execution_mode=value["execution_mode"],
            actions=tuple(ActionRecord.from_dict(item) for item in value["actions"]),
            pre_verification=(
                None
                if value["pre_verification"] is None
                else PreVerificationRecord.from_dict(value["pre_verification"])
            ),
            post_verification=(
                None
                if value["post_verification"] is None
                else PostVerificationRecord.from_dict(value["post_verification"])
            ),
            model_usage=tuple(ModelUsageRecord.from_dict(item) for item in value["model_usage"]),
            failures=tuple(
                OperationalFailure.from_dict(item, path="trajectory.failure")
                for item in value["failures"]
            ),
            terminal_reason=value["terminal_reason"],
        )


@dataclass(frozen=True)
class PredictionRecord:
    schema_version: str
    run_id: str
    question_id: str
    execution_mode: ExecutionMode
    outcome: PredictionOutcome
    answer_text: Optional[str]
    answer_digest: Optional[str]
    choice_label: Optional[str]
    evidence: tuple[EvidenceReference, ...]
    citation_evidence_ids: tuple[str, ...]
    failure: Optional[OperationalFailure]

    def __post_init__(self) -> None:
        if self.schema_version != PREDICTION_SCHEMA_VERSION:
            raise ExperimentContractError("unsupported prediction schema")
        object.__setattr__(self, "run_id", _require_text(self.run_id, "run_id"))
        object.__setattr__(self, "question_id", _require_text(self.question_id, "question_id"))
        object.__setattr__(self, "execution_mode", _enum_value(ExecutionMode, self.execution_mode, "execution_mode"))
        object.__setattr__(self, "outcome", _enum_value(PredictionOutcome, self.outcome, "outcome"))
        if self.answer_text is not None:
            object.__setattr__(self, "answer_text", _require_text(self.answer_text, "answer_text"))
            computed = _sha256_bytes(self.answer_text.encode("utf-8"))
            if self.answer_digest is not None and self.answer_digest.lower() != computed:
                raise ExperimentContractError("answer_digest does not match answer_text")
            object.__setattr__(self, "answer_digest", computed)
        elif self.answer_digest is not None:
            object.__setattr__(self, "answer_digest", _hex_digest(self.answer_digest, "answer_digest"))
        if self.choice_label is not None:
            object.__setattr__(self, "choice_label", _require_text(self.choice_label, "choice_label"))
        evidence = tuple(self.evidence)
        ids = tuple(item.evidence_id for item in evidence)
        if len(ids) != len(set(ids)):
            raise ExperimentContractError("prediction evidence IDs must be unique")
        citations = tuple(_require_text(item, "citation_evidence_id") for item in self.citation_evidence_ids)
        if len(citations) != len(set(citations)):
            raise ExperimentContractError("citation evidence IDs must be unique")
        object.__setattr__(self, "evidence", evidence)
        object.__setattr__(self, "citation_evidence_ids", citations)

    @classmethod
    def from_state(
        cls,
        state: ControllerState,
        *,
        question_id: Optional[str] = None,
        execution_mode: ExecutionMode = ExecutionMode.SYNTHETIC,
        include_answer_text: bool = False,
    ) -> "PredictionRecord":
        accepted = state.terminal_reason == "accepted"
        failed = state.last_error is not None and not accepted
        answer_text = None
        answer_digest = None
        choice_label = None
        citations: tuple[str, ...] = ()
        if state.answer is not None:
            answer_digest = _sha256_bytes(state.answer.text.encode("utf-8"))
            if include_answer_text:
                answer_text = state.answer.text
            choice_label = state.answer.choice_label
            citations = tuple(state.answer.citation_evidence_ids)
        return cls(
            schema_version=PREDICTION_SCHEMA_VERSION,
            run_id=state.question.run_id,
            question_id=question_id or state.question.run_id,
            execution_mode=execution_mode,
            outcome=(
                PredictionOutcome.ANSWERED
                if accepted
                else PredictionOutcome.FAILED
                if failed
                else PredictionOutcome.ABSTAINED
            ),
            answer_text=answer_text,
            answer_digest=answer_digest,
            choice_label=choice_label,
            evidence=tuple(EvidenceReference.from_item(item) for item in state.evidence.items),
            citation_evidence_ids=citations,
            failure=(
                None
                if state.last_error is None
                else OperationalFailure.from_provider_error(state.last_error)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "question_id": self.question_id,
            "execution_mode": self.execution_mode.value,
            "outcome": self.outcome.value,
            "answer_text": self.answer_text,
            "answer_digest": self.answer_digest,
            "choice_label": self.choice_label,
            "evidence": [item.to_dict() for item in self.evidence],
            "citation_evidence_ids": list(self.citation_evidence_ids),
            "failure": None if self.failure is None else self.failure.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "PredictionRecord":
        names = {
            "schema_version",
            "run_id",
            "question_id",
            "execution_mode",
            "outcome",
            "answer_text",
            "answer_digest",
            "choice_label",
            "evidence",
            "citation_evidence_ids",
            "failure",
        }
        _strict_keys(value, names, path="prediction", required=names)
        return cls(
            schema_version=value["schema_version"],
            run_id=value["run_id"],
            question_id=value["question_id"],
            execution_mode=value["execution_mode"],
            outcome=value["outcome"],
            answer_text=value["answer_text"],
            answer_digest=value["answer_digest"],
            choice_label=value["choice_label"],
            evidence=tuple(EvidenceReference.from_dict(item) for item in value["evidence"]),
            citation_evidence_ids=tuple(value["citation_evidence_ids"]),
            failure=(
                None
                if value["failure"] is None
                else OperationalFailure.from_dict(value["failure"], path="prediction.failure")
            ),
        )


@dataclass(frozen=True)
class FrozenRuntimeOutput:
    """Immutable gold-free output handed to the evaluator boundary."""

    schema_version: str
    prediction: PredictionRecord
    trajectory: TrajectoryRecord

    def __post_init__(self) -> None:
        if self.schema_version != "m1.runtime-output.v1":
            raise ExperimentContractError("unsupported runtime output schema")
        if self.prediction.run_id != self.trajectory.run_id:
            raise ExperimentContractError("prediction and trajectory run IDs differ")
        payload = self.to_dict()
        reject_forbidden_runtime_fields(payload, path="runtime_output")
        _ensure_json_value(payload, path="runtime_output")

    @classmethod
    def from_records(
        cls,
        prediction: PredictionRecord,
        trajectory: TrajectoryRecord,
    ) -> "FrozenRuntimeOutput":
        return cls(
            schema_version="m1.runtime-output.v1",
            prediction=prediction,
            trajectory=trajectory,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "prediction": self.prediction.to_dict(),
            "trajectory": self.trajectory.to_dict(),
        }


@dataclass(frozen=True)
class EvaluatorInput:
    """The only M1 object that joins a frozen runtime output with gold."""

    schema_version: str
    case_id: str
    runtime_output: FrozenRuntimeOutput
    gold: Mapping[str, Any]

    @classmethod
    def from_frozen_output(
        cls,
        case: EvaluatorCase,
        runtime_output: FrozenRuntimeOutput,
    ) -> "EvaluatorInput":
        if not isinstance(case, EvaluatorCase):
            raise ExperimentContractError("evaluator case is required")
        if not isinstance(runtime_output, FrozenRuntimeOutput):
            raise ExperimentContractError("runtime output must be frozen first")
        return cls(
            schema_version=EVALUATOR_INPUT_SCHEMA_VERSION,
            case_id=case.case_id,
            runtime_output=runtime_output,
            gold=case.gold,
        )

    def __post_init__(self) -> None:
        if self.schema_version != EVALUATOR_INPUT_SCHEMA_VERSION:
            raise ExperimentContractError("unsupported evaluator input schema")
        object.__setattr__(self, "case_id", _require_text(self.case_id, "case_id"))
        _ensure_json_value(self.gold, path="evaluator_input.gold")
        object.__setattr__(self, "gold", dict(self.gold))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "runtime_output": self.runtime_output.to_dict(),
            "gold": dict(self.gold),
        }


@dataclass(frozen=True)
class ArtifactRecord:
    schema_version: str
    path: str
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        if self.schema_version != ARTIFACT_SCHEMA_VERSION:
            raise ManifestError("unsupported artifact schema")
        object.__setattr__(self, "path", _require_text(self.path, "artifact path").replace("\\", "/"))
        path = Path(self.path)
        if path.is_absolute() or ".." in path.parts or self.path == "run_manifest.json":
            raise ManifestError("artifact path must be relative and outside the manifest")
        object.__setattr__(self, "sha256", _hex_digest(self.sha256, "artifact sha256"))
        object.__setattr__(self, "size_bytes", _non_negative_int(self.size_bytes, "size_bytes"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ArtifactRecord":
        names = {"schema_version", "path", "sha256", "size_bytes"}
        _strict_keys(value, names, path="artifact", required=names)
        return cls(**dict(value))


@dataclass(frozen=True)
class ExperimentRunManifest:
    schema_version: str
    run_id: str
    source_identity: SourceIdentity
    source_provenance_status: SourceProvenanceStatus
    configuration_hash: str
    dataset: IdentityRef
    split: IdentityRef
    corpus: IdentityRef
    index: IdentityRef
    model: IdentityRef
    prompt: IdentityRef
    execution_mode: ExecutionMode
    budget: ExperimentBudget
    artifacts: tuple[ArtifactRecord, ...]
    status: RunLifecycleStatus
    failure_reason: Optional[str]

    def __post_init__(self) -> None:
        if self.schema_version != MANIFEST_SCHEMA_VERSION:
            raise ManifestError("unsupported run manifest schema")
        object.__setattr__(self, "run_id", _require_text(self.run_id, "run_id"))
        status = _enum_value(RunLifecycleStatus, self.status, "run status")
        provenance = _enum_value(
            SourceProvenanceStatus,
            self.source_provenance_status,
            "source_provenance_status",
        )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "source_provenance_status", provenance)
        if provenance is not self.source_identity.git_provenance_status:
            raise ManifestError("manifest/source provenance statuses differ")
        object.__setattr__(self, "configuration_hash", _hex_digest(self.configuration_hash, "configuration_hash"))
        object.__setattr__(self, "execution_mode", _enum_value(ExecutionMode, self.execution_mode, "execution_mode"))
        artifacts = tuple(self.artifacts)
        paths = tuple(item.path for item in artifacts)
        if len(paths) != len(set(paths)):
            raise ManifestError("artifact paths must be unique")
        object.__setattr__(self, "artifacts", tuple(sorted(artifacts, key=lambda item: item.path)))
        if status is RunLifecycleStatus.FAILED:
            if self.failure_reason is None:
                raise ManifestError("FAILED manifest requires failure_reason")
            object.__setattr__(self, "failure_reason", _require_text(self.failure_reason, "failure_reason"))
        elif self.failure_reason is not None:
            raise ManifestError("non-failed manifest cannot carry failure_reason")

    @classmethod
    def prepared(
        cls,
        run_id: str,
        config: ExperimentConfig,
        source_identity: SourceIdentity,
    ) -> "ExperimentRunManifest":
        return cls(
            schema_version=MANIFEST_SCHEMA_VERSION,
            run_id=run_id,
            source_identity=source_identity,
            source_provenance_status=source_identity.git_provenance_status,
            configuration_hash=config.config_hash(),
            dataset=config.dataset,
            split=config.split,
            corpus=config.corpus,
            index=config.index,
            model=config.model,
            prompt=config.prompt,
            execution_mode=config.execution_mode,
            budget=config.budget,
            artifacts=(),
            status=RunLifecycleStatus.PREPARED,
            failure_reason=None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "source_identity": self.source_identity.to_dict(),
            "source_provenance_status": self.source_provenance_status.value,
            "configuration_hash": self.configuration_hash,
            "dataset": self.dataset.to_dict(),
            "split": self.split.to_dict(),
            "corpus": self.corpus.to_dict(),
            "index": self.index.to_dict(),
            "model": self.model.to_dict(),
            "prompt": self.prompt.to_dict(),
            "execution_mode": self.execution_mode.value,
            "budget": self.budget.to_dict(),
            "artifacts": [item.to_dict() for item in self.artifacts],
            "status": self.status.value,
            "failure_reason": self.failure_reason,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExperimentRunManifest":
        names = {
            "schema_version",
            "run_id",
            "source_identity",
            "source_provenance_status",
            "configuration_hash",
            "dataset",
            "split",
            "corpus",
            "index",
            "model",
            "prompt",
            "execution_mode",
            "budget",
            "artifacts",
            "status",
            "failure_reason",
        }
        _strict_keys(value, names, path="run_manifest", required=names)
        return cls(
            schema_version=value["schema_version"],
            run_id=value["run_id"],
            source_identity=SourceIdentity.from_dict(value["source_identity"]),
            source_provenance_status=value["source_provenance_status"],
            configuration_hash=value["configuration_hash"],
            dataset=IdentityRef.from_dict(value["dataset"], path="run_manifest.dataset"),
            split=IdentityRef.from_dict(value["split"], path="run_manifest.split"),
            corpus=IdentityRef.from_dict(value["corpus"], path="run_manifest.corpus"),
            index=IdentityRef.from_dict(value["index"], path="run_manifest.index"),
            model=IdentityRef.from_dict(value["model"], path="run_manifest.model"),
            prompt=IdentityRef.from_dict(value["prompt"], path="run_manifest.prompt"),
            execution_mode=value["execution_mode"],
            budget=ExperimentBudget.from_dict(value["budget"]),
            artifacts=tuple(ArtifactRecord.from_dict(item) for item in value["artifacts"]),
            status=value["status"],
            failure_reason=value["failure_reason"],
        )


@dataclass(frozen=True)
class RecoveryInfo:
    run_id: str
    status: RunLifecycleStatus
    action: str
    temporary_files: tuple[str, ...]


class RunArtifactStore:
    """Single-writer local store with atomic file publication.

    The store intentionally has no lock service or distributed-resume logic.
    A PREPARED/RUNNING directory is never considered completed; callers must
    explicitly inspect :meth:`recover` and either mark it FAILED or retry with
    a new run ID.
    """

    manifest_filename = "run_manifest.json"

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.runs_root = self.root / "runs"

    @staticmethod
    def _validate_run_id(run_id: str) -> str:
        value = _require_text(run_id, "run_id")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            raise RunStoreError("run_id contains unsafe path characters")
        return value

    def _run_dir(self, run_id: str) -> Path:
        return self.runs_root / self._validate_run_id(run_id)

    def _manifest_path(self, run_id: str) -> Path:
        return self._run_dir(run_id) / self.manifest_filename

    @staticmethod
    def _safe_artifact_path(relative_path: str) -> str:
        from .local_env import sensitive_path
        value = _require_text(relative_path, "artifact path").replace("\\", "/")
        path = Path(value)
        if sensitive_path(path):
            raise RunStoreError("secret files are excluded from run artifacts")
        if path.is_absolute() or ".." in path.parts or path.name == "run_manifest.json":
            raise RunStoreError("artifact path must be relative and outside the manifest")
        if any(part in {"", "."} or part.startswith(".") for part in path.parts):
            raise RunStoreError("artifact path contains a hidden or empty component")
        return path.as_posix()

    def _load(self, run_id: str) -> ExperimentRunManifest:
        path = self._manifest_path(run_id)
        if not path.is_file():
            raise RunNotFoundError(f"run manifest not found: {run_id}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return ExperimentRunManifest.from_dict(payload)
        except (OSError, json.JSONDecodeError, ExperimentContractError) as exc:
            raise ManifestError(f"cannot read run manifest: {run_id}") from exc

    @staticmethod
    def _atomic_write_bytes(path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def _write_manifest(self, manifest: ExperimentRunManifest) -> None:
        self._atomic_write_bytes(
            self._manifest_path(manifest.run_id),
            _canonical_json(manifest.to_dict()),
        )

    def prepare(
        self,
        manifest: ExperimentRunManifest,
        *,
        idempotent: bool = False,
    ) -> ExperimentRunManifest:
        if manifest.status is not RunLifecycleStatus.PREPARED:
            raise InvalidLifecycleTransition("prepare requires PREPARED manifest")
        run_dir = self._run_dir(manifest.run_id)
        manifest_path = run_dir / self.manifest_filename
        if run_dir.exists():
            if manifest_path.is_file():
                existing = self._load(manifest.run_id)
                if existing.status is RunLifecycleStatus.COMPLETED and idempotent:
                    if (
                        existing.configuration_hash != manifest.configuration_hash
                        or existing.source_identity.source_hash
                        != manifest.source_identity.source_hash
                    ):
                        raise RunAlreadyExistsError(
                            "completed run identity differs from requested run"
                        )
                    return existing
                if existing.status is RunLifecycleStatus.COMPLETED:
                    raise AlreadyCompletedRun(manifest.run_id)
            raise RunAlreadyExistsError(manifest.run_id)
        run_dir.mkdir(parents=True, exist_ok=False)
        try:
            self._write_manifest(manifest)
        except Exception:
            # The directory was just created by this call.  Leave any
            # unexpected recovery evidence in place rather than overwriting it.
            raise
        return manifest

    def load(self, run_id: str) -> ExperimentRunManifest:
        return self._load(self._validate_run_id(run_id))

    def mark_running(self, run_id: str) -> ExperimentRunManifest:
        current = self.load(run_id)
        if current.status is RunLifecycleStatus.COMPLETED:
            raise InvalidLifecycleTransition("COMPLETED run cannot be restarted")
        if current.status is RunLifecycleStatus.FAILED:
            raise InvalidLifecycleTransition("FAILED run requires a new run ID")
        if current.status is RunLifecycleStatus.RUNNING:
            return current
        if current.status is not RunLifecycleStatus.PREPARED:
            raise InvalidLifecycleTransition(
                f"{current.status.value} run cannot be marked RUNNING"
            )
        updated = replace(current, status=RunLifecycleStatus.RUNNING)
        self._write_manifest(updated)
        return updated

    def write_json(
        self,
        run_id: str,
        relative_path: str,
        payload: object,
    ) -> ArtifactRecord:
        return self._write_artifact_bytes(run_id, relative_path, _canonical_json(payload))

    def write_jsonl(
        self, run_id: str, relative_path: str, records: Iterable[Mapping[str, Any]]
    ) -> ArtifactRecord:
        """Publish a complete JSONL artifact once; never append to a frozen run."""
        data = b"".join(_canonical_json(record) + b"\n" for record in records)
        return self._write_artifact_bytes(run_id, relative_path, data)

    def _write_artifact_bytes(
        self, run_id: str, relative_path: str, data: bytes
    ) -> ArtifactRecord:
        current = self.load(run_id)
        if current.status not in {RunLifecycleStatus.PREPARED, RunLifecycleStatus.RUNNING}:
            raise InvalidLifecycleTransition("artifacts can only be written before finalization")
        safe_path = self._safe_artifact_path(relative_path)
        final_path = self._run_dir(run_id) / safe_path
        if final_path.exists():
            raise ArtifactAlreadyExistsError(safe_path)
        self._atomic_write_bytes(final_path, data)
        return ArtifactRecord(
            schema_version=ARTIFACT_SCHEMA_VERSION,
            path=safe_path,
            sha256=_sha256_bytes(data),
            size_bytes=len(data),
        )

    def _scan_artifacts(self, run_id: str) -> tuple[ArtifactRecord, ...]:
        from .local_env import sensitive_path
        run_dir = self._run_dir(run_id)
        records = []
        for path in sorted(run_dir.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(run_dir).as_posix()
            if sensitive_path(relative):
                continue
            if relative == self.manifest_filename or path.name.startswith(".") or path.suffix == ".tmp":
                continue
            data_hash = _sha256_file(path)
            records.append(
                ArtifactRecord(
                    schema_version=ARTIFACT_SCHEMA_VERSION,
                    path=relative,
                    sha256=data_hash,
                    size_bytes=path.stat().st_size,
                )
            )
        return tuple(records)

    def complete(
        self,
        run_id: str,
        *,
        artifacts: Optional[Sequence[ArtifactRecord]] = None,
    ) -> ExperimentRunManifest:
        current = self.load(run_id)
        if current.status is RunLifecycleStatus.COMPLETED:
            return current
        if current.status is RunLifecycleStatus.FAILED:
            raise InvalidLifecycleTransition("FAILED run cannot be completed")
        if current.status is not RunLifecycleStatus.RUNNING:
            raise InvalidLifecycleTransition(
                f"{current.status.value} run cannot be completed"
            )
        records = tuple(self._scan_artifacts(run_id) if artifacts is None else artifacts)
        normalized: list[ArtifactRecord] = []
        for record in records:
            if not isinstance(record, ArtifactRecord):
                raise RunStoreError("artifacts must be ArtifactRecord values")
            safe_path = self._safe_artifact_path(record.path)
            path = self._run_dir(run_id) / safe_path
            if not path.is_file():
                raise RunStoreError(f"artifact is missing: {safe_path}")
            actual_size = path.stat().st_size
            actual_hash = _sha256_file(path)
            if actual_size != record.size_bytes or actual_hash != record.sha256:
                raise RunStoreError(f"artifact hash mismatch: {safe_path}")
            normalized.append(record)
        updated = replace(
            current,
            artifacts=tuple(normalized),
            status=RunLifecycleStatus.COMPLETED,
            failure_reason=None,
        )
        self._write_manifest(updated)
        return updated

    def fail(self, run_id: str, reason: str) -> ExperimentRunManifest:
        current = self.load(run_id)
        if current.status is RunLifecycleStatus.COMPLETED:
            raise InvalidLifecycleTransition("COMPLETED run cannot be marked FAILED")
        if current.status is RunLifecycleStatus.FAILED:
            return current
        updated = replace(
            current,
            status=RunLifecycleStatus.FAILED,
            artifacts=self._scan_artifacts(run_id),
            failure_reason=_require_text(reason, "failure_reason"),
        )
        self._write_manifest(updated)
        return updated

    def recover(self, run_id: str) -> RecoveryInfo:
        current = self.load(run_id)
        run_dir = self._run_dir(run_id)
        temporary_files = tuple(
            sorted(
                path.relative_to(run_dir).as_posix()
                for path in run_dir.rglob("*")
                if path.is_file() and (path.name.startswith(".") or path.suffix == ".tmp")
            )
        )
        if current.status in {RunLifecycleStatus.PREPARED, RunLifecycleStatus.RUNNING}:
            action = "EXPLICIT_RETRY_OR_MARK_FAILED"
        elif current.status is RunLifecycleStatus.COMPLETED:
            action = "IDEMPOTENT_NOOP"
        else:
            action = "RETRY_WITH_NEW_RUN_ID"
        return RecoveryInfo(
            run_id=current.run_id,
            status=current.status,
            action=action,
            temporary_files=temporary_files,
        )


__all__ = [
    "RunnerSettings",
    "AlreadyCompletedRun",
    "ArtifactAlreadyExistsError",
    "ArtifactRecord",
    "ClaimVerificationRecord",
    "CONFIG_SCHEMA_VERSION",
    "ConfigurationError",
    "EVALUATOR_CASE_SCHEMA_VERSION",
    "EVALUATOR_INPUT_SCHEMA_VERSION",
    "EvaluatorCase",
    "EvaluatorInput",
    "ExecutionMode",
    "ExperimentBudget",
    "ExperimentConfig",
    "ExperimentContractError",
    "ExperimentRunManifest",
    "FORBIDDEN_RUNTIME_FIELDS",
    "FrozenRuntimeOutput",
    "GoldFreeRuntimeInput",
    "GoldIsolationError",
    "IdentityRef",
    "IdentityStatus",
    "InvalidLifecycleTransition",
    "MANIFEST_SCHEMA_VERSION",
    "ManifestError",
    "ModelUsageRecord",
    "OperationalFailure",
    "PREDICTION_SCHEMA_VERSION",
    "PredictionOutcome",
    "PredictionRecord",
    "PreVerificationRecord",
    "PostVerificationRecord",
    "ProviderAuthorization",
    "ProviderAuthorizationMode",
    "RecoveryInfo",
    "RunAlreadyExistsError",
    "RunArtifactStore",
    "RunLifecycleStatus",
    "RunNotFoundError",
    "RUNTIME_INPUT_SCHEMA_VERSION",
    "RuntimeComponentConfig",
    "SOURCE_IDENTITY_SCHEMA_VERSION",
    "SourceIdentity",
    "SourceProvenanceStatus",
    "TRAJECTORY_SCHEMA_VERSION",
    "TrajectoryRecord",
    "build_source_identity",
    "normalize_runtime_field_name",
    "reject_forbidden_runtime_fields",
]
