"""Provider-neutral, local-first infrastructure tracking. No method execution.

LocalArtifactObserver owns the canonical R0 run bundle. MLflow is an optional
mirror; neither its availability nor its run status can change local truth.
Only INFRA_VALIDATION_ONLY runs are enabled at this milestone.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import urlparse

from .benchmark_koa import BenchmarkIdentity, BENCHMARK_NAME, SUPPORTED_REVIEW_RELEASES
from .experiment import (
    ExecutionMode, ExperimentConfig, ExperimentRunManifest,
    InvalidLifecycleTransition, RunArtifactStore, RunLifecycleStatus,
    SourceIdentity, reject_forbidden_runtime_fields,
)

INFRA_NAMESPACE = "dvogec_infra_validation"
INFRA_STATUS = "INFRA_VALIDATION_ONLY"
RESERVED_SCIENTIFIC_NAMESPACES = (
    "koa_rc0.1.0_dev_core_ablation", "koa_rc0.1.0_dev_method_comparison",
    "koa_rc0.2.0_dev_core_ablation", "koa_rc0.2.0_dev_method_comparison",
)


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _sha_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _benchmark_dict(identity: BenchmarkIdentity) -> dict[str, str]:
    return {
        "benchmark_name": identity.benchmark_name,
        "review_release": identity.review_release,
        "runtime_root": str(identity.runtime_root),
        "manifest_path": str(identity.manifest_path),
        "manifest_sha256": identity.manifest_sha256,
        "runtime_manifest_sha256": identity.runtime_manifest_sha256,
        "runtime_inventory_sha256": identity.runtime_inventory_sha256,
    }


@dataclass(frozen=True)
class TrackingRun:
    """One consistent identity envelope; timestamps are not identity inputs."""

    run_id: str
    config: ExperimentConfig
    source: SourceIdentity
    benchmark: BenchmarkIdentity
    effective_config_json: str | None = None

    def __post_init__(self) -> None:
        RunArtifactStore._validate_run_id(self.run_id)
        live = self.config.execution_mode is ExecutionMode.SCIENTIFIC_DEV
        if live:
            from .dev_execution import validate_execution_config, require_live_authorization
            validate_execution_config(self.config)
            require_live_authorization(self.config)
        elif self.config.execution_mode is not ExecutionMode.INFRA_VALIDATION_ONLY or self.config.experiment_family != INFRA_NAMESPACE:
            raise ValueError("tracking namespaces require INFRA_VALIDATION_ONLY or explicit scientific policy")
        if (self.benchmark.benchmark_name != BENCHMARK_NAME
                or self.benchmark.review_release not in SUPPORTED_REVIEW_RELEASES):
            raise ValueError("tracking requires KOA-GuidelineBench rc0.1.0")
        for digest in (self.benchmark.manifest_sha256,
                       self.benchmark.runtime_manifest_sha256,
                       self.benchmark.runtime_inventory_sha256):
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("benchmark identity requires SHA-256 digests")
        if (self.config.dataset.name != self.benchmark.benchmark_name
                or self.config.dataset.version != self.benchmark.review_release
                or self.config.dataset.digest != self.benchmark.manifest_sha256):
            raise ValueError("config and benchmark identity disagree")
        expected_split = "dev" if live or self.config.runner is None else "synthetic"
        if self.config.split.name != expected_split:
            raise ValueError("tracking infrastructure requires TEST disabled")
        if self.config.runner is not None:
            if self.effective_config_json is None:
                raise ValueError("I5 tracking requires resolved effective config")
            effective = json.loads(self.effective_config_json)
            if effective["config"] != self.config.to_dict():
                raise ValueError("tracking and effective configuration disagree")
            if (self.config.runner.source_hash != self.source.source_hash
                    or self.config.runner.runtime_manifest_hash != self.benchmark.runtime_manifest_sha256):
                raise ValueError("I5 source/runtime manifest identity drift")

    def identity(self) -> dict[str, Any]:
        config = self.config
        return {
            "schema_version": "i2.tracking-identity.v1",
            "run_id": self.run_id,
            "namespace": config.experiment_family,
            "experiment_status": ("PRE_REVIEW_DEVELOPMENT_ONLY" if config.execution_mode is ExecutionMode.SCIENTIFIC_DEV else INFRA_STATUS),
            "scientific_experiments_run": config.execution_mode is ExecutionMode.SCIENTIFIC_DEV,
            "allow_test_split": False,
            "source_hash": self.source.source_hash,
            "source_provenance_status": self.source.git_provenance_status.value,
            "benchmark_name": self.benchmark.benchmark_name,
            "benchmark_release": self.benchmark.review_release,
            "benchmark_manifest_hash": self.benchmark.manifest_sha256,
            "configuration_hash": config.config_hash(),
            "method_family": config.experiment_family,
            "method_variant": config.variant_id,
            "model_identity": config.model.to_dict(),
            "prompt_identity": config.prompt.to_dict(),
            "corpus_identity": config.corpus.to_dict(),
            "index_identity": config.index.to_dict(),
            "retriever_identity": config.runtime_components.retriever.to_dict(),
            "budgets": config.budget.to_dict(),
            "seed": config.seed,
            **({} if config.runner is None else {
                "effective_config_hash": json.loads(self.effective_config_json)["config_hash"],
                "index_manifest_hash": config.runner.index_manifest_hash,
                "runtime_manifest_hash": config.runner.runtime_manifest_hash,
                "role_settings": json.loads(config.runner.role_settings_json),
                "retrieval_settings": json.loads(config.runner.retrieval_config_json),
            }),
        }

    def metadata_hash(self) -> str:
        return _digest(self.identity())


@dataclass(frozen=True)
class ExperimentEvent:
    sequence: int
    name: str
    payload_json: str
    experiment_status: str = INFRA_STATUS

    def __post_init__(self) -> None:
        if self.experiment_status not in {INFRA_STATUS, "PRE_REVIEW_DEVELOPMENT_ONLY"}:
            raise ValueError("invalid observer experiment status")
        if type(self.sequence) is not int or self.sequence < 0:
            raise ValueError("event sequence must be a non-negative integer")
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,100}", self.name):
            raise ValueError("invalid event name")
        payload = json.loads(self.payload_json)
        if not isinstance(payload, dict):
            raise ValueError("event payload must be a JSON object")
        reject_forbidden_runtime_fields(payload, path="observer_event")
        object.__setattr__(self, "payload_json", canonical_json(payload))

    @classmethod
    def create(cls, sequence: int, name: str, payload: Mapping[str, Any], *, experiment_status=INFRA_STATUS) -> ExperimentEvent:
        return cls(sequence, name, canonical_json(dict(payload)), experiment_status)

    def to_dict(self) -> dict[str, Any]:
        return {"sequence": self.sequence, "name": self.name,
                "experiment_status": self.experiment_status,
                "payload": json.loads(self.payload_json)}


class ExperimentObserver(Protocol):
    def start(self, run: TrackingRun) -> None: ...
    def record(self, run_id: str, event: ExperimentEvent) -> None: ...
    def finish(self, run_id: str, status: RunLifecycleStatus) -> None: ...


class NullObserver:
    def start(self, run: TrackingRun) -> None:
        pass

    def record(self, run_id: str, event: ExperimentEvent) -> None:
        pass

    def finish(self, run_id: str, status: RunLifecycleStatus) -> None:
        pass


def environment_snapshot() -> dict[str, Any]:
    # Deliberately never dump environment variables, credentials or pip URLs.
    packages = {}
    for name in ("mlflow", "openai", "typesafe-sdk", "numpy", "faiss-cpu", "transformers"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    return {"python": platform.python_version(), "executable": sys.executable,
            "platform": platform.system(), "packages": packages}


class LocalArtifactObserver:
    """Canonical single-writer bundle using R0 lifecycle and immutable files."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).resolve(strict=True)
        root = (self.workspace / "experiments").resolve()
        if not root.is_relative_to(self.workspace):
            raise ValueError("experiments path escapes workspace")
        self.store = RunArtifactStore(root)
        self._events: dict[str, list[ExperimentEvent]] = {}
        self._results: dict[str, tuple] = {}
        self._prediction_exports: dict[str, tuple] = {}
        self._statuses: dict[str, str] = {}

    def run_directory(self, run_id: str) -> Path:
        return self.store.runs_root / RunArtifactStore._validate_run_id(run_id)

    def start(self, run: TrackingRun) -> None:
        output = self.run_directory(run.run_id).resolve()
        benchmark_root = run.benchmark.manifest_path.resolve().parent
        if (not output.is_relative_to(self.workspace)
                or output.is_relative_to(benchmark_root)
                or benchmark_root.is_relative_to(self.store.root)):
            raise ValueError("artifact output overlaps benchmark or escapes workspace")
        manifest = ExperimentRunManifest.prepared(run.run_id, run.config, run.source)
        self.store.prepare(manifest)
        self.store.write_json(run.run_id, "effective_config.json", run.config.to_dict()
                              if run.effective_config_json is None else json.loads(run.effective_config_json))
        self.store.write_json(run.run_id, "source_identity.json", run.source.to_dict())
        self.store.write_json(run.run_id, "benchmark_identity.json", _benchmark_dict(run.benchmark))
        self.store.write_json(run.run_id, "environment.json", environment_snapshot())
        self.store.write_json(run.run_id, "tracking_identity.json", run.identity())
        self.store.mark_running(run.run_id)
        self._events[run.run_id] = []
        self._statuses[run.run_id] = run.identity()["experiment_status"]

    def record(self, run_id: str, event: ExperimentEvent) -> None:
        if self.store.load(run_id).status is not RunLifecycleStatus.RUNNING:
            raise InvalidLifecycleTransition("events require a RUNNING run")
        events = self._events[run_id]
        if event.experiment_status != self._statuses[run_id]:
            raise ValueError("observer event execution-mode mismatch")
        if event.sequence != len(events):
            raise ValueError("event sequence must be contiguous and cannot be replayed")
        self.store.write_json(run_id, f"events/{event.sequence:08d}.json", event.to_dict())
        events.append(event)

    def results(self, run_id: str, results: tuple) -> None:
        from .runner import SampleResult
        from .sufficiency_outcome import SufficiencyTaskResult
        if self.store.load(run_id).status is not RunLifecycleStatus.RUNNING or run_id in self._results:
            raise InvalidLifecycleTransition("results require RUNNING and cannot be overwritten")
        if type(results) is not tuple or any(type(item) not in {SampleResult, SufficiencyTaskResult} for item in results):
            raise ValueError("immutable SampleResult tuple required")
        ids = [item.sample_id for item in results]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate sample IDs")
        for result in results:
            reject_forbidden_runtime_fields(json.loads(result.trajectory_json), path="trajectory")
            reject_forbidden_runtime_fields(result.internal_output(), path="internal_output")
        self._results[run_id] = results

    def validated_predictions(self, run_id, adapter, records):
        """Only schema-validated completed outcomes enter predictions.jsonl."""
        from .benchmark_prediction import BenchmarkPredictionAdapter
        from .runner import SampleResult, SampleStatus
        from .runner_config import digest
        from .sufficiency_outcome import SufficiencyTaskStatus
        if (self.store.load(run_id).status is not RunLifecycleStatus.RUNNING
                or run_id not in self._results or run_id in self._prediction_exports):
            raise InvalidLifecycleTransition("prediction validation requires unpublished RUNNING results")
        if type(adapter) is not BenchmarkPredictionAdapter or type(records) is not tuple:
            raise ValueError("benchmark prediction adapter and immutable records required")
        results = {r.sample_id: r for r in self._results[run_id]}
        seen = set()
        for record in records:
            adapter.validate_record(record)
            if record.sample_id in seen or record.sample_id not in results:
                raise ValueError("duplicate or unbound prediction sample")
            seen.add(record.sample_id)
            result = results[record.sample_id]
            if type(result) is SampleResult:
                if result.status not in {SampleStatus.COMPLETED_ANSWER, SampleStatus.COMPLETED_ABSTAIN}:
                    raise ValueError("runtime failure cannot be a scientific prediction")
                expected = result.prediction.recovery_output(case_id=result.sample_id)
                expected_hash = digest(result.prediction.to_dict())
                task = "koa_recovery_evidence_gating"
            else:
                if result.status is not SufficiencyTaskStatus.COMPLETED:
                    raise ValueError("unsupported or failed task cannot be a scientific prediction")
                outcome = result.outcome
                expected = {"pair_id": outcome.pair_id, "bundle_id": outcome.bundle_id,
                            "prediction": outcome.decision.value}
                expected_hash = outcome.content_hash
                task = "koa_evidence_sufficiency"
            if (json.loads(record.payload_json) != expected or record.internal_output_hash != expected_hash
                    or record.task_type != task):
                raise ValueError("prediction differs from frozen internal outcome")
        completed = {r.sample_id for r in results.values() if r.status.value in {
            "COMPLETED", "COMPLETED_ANSWER", "COMPLETED_ABSTAIN"}}
        if seen != completed:
            raise ValueError("completed sample missing validated prediction")
        self._prediction_exports[run_id] = records

    def finish(self, run_id: str, status: RunLifecycleStatus) -> None:
        if status not in {RunLifecycleStatus.COMPLETED, RunLifecycleStatus.FAILED}:
            raise InvalidLifecycleTransition("observer finish requires terminal status")
        if self.store.load(run_id).status is not RunLifecycleStatus.RUNNING:
            raise InvalidLifecycleTransition("observer finish requires RUNNING")
        results = self._results.get(run_id)
        self.store.write_jsonl(run_id, "trajectories.jsonl",
                               (event.to_dict() for event in self._events[run_id]) if results is None
                               else (json.loads(item.trajectory_json) for item in results))
        exports = self._prediction_exports.get(run_id, ())
        self.store.write_jsonl(run_id, "predictions.jsonl", (json.loads(item.payload_json) for item in exports))
        if results is not None:
            self.store.write_jsonl(run_id, "prediction_identities.jsonl", (item.identity() for item in exports))
            self.store.write_json(run_id, "prediction_export.json", {
                "status": "VALIDATED" if run_id in self._prediction_exports else "NOT_REQUESTED",
                "prediction_count": len(exports), "scoring": "NOT_RUN"})
            self.store.write_jsonl(run_id, "runtime_outputs.jsonl", (item.internal_output() for item in results))
            self.store.write_json(run_id, "resource_usage.json", {
                "experiment_status": self._statuses[run_id],
                "samples": [{"sample_id": item.sample_id, **json.loads(item.resource_usage_json)} for item in results]})
        self.store.write_json(run_id, "metrics.json",
                              {"experiment_status": self._statuses[run_id], "status": "NOT_SCORED"})
        self.store.write_json(run_id, "evaluation.json",
                              {"experiment_status": self._statuses[run_id], "status": "NOT_RUN"})
        if status is RunLifecycleStatus.COMPLETED:
            self.store.complete(run_id)
        else:
            self.store.fail(run_id, "infra_validation_failed")


class MLflowObserver:
    """Optional local tracking mirror. SDK import occurs only on start()."""

    def __init__(self, local: LocalArtifactObserver, *,
                 tracking_uri: str = "http://127.0.0.1:5000", client: Any = None) -> None:
        parsed = urlparse(tracking_uri)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in {"", "/"}):
            raise ValueError("MLflow tracking must use an explicit localhost HTTP endpoint")
        self.local = local
        self.tracking_uri = tracking_uri
        self._client = client
        self._remote_ids: dict[str, str] = {}

    def start(self, run: TrackingRun) -> None:
        if self._client is None:
            from mlflow.tracking import MlflowClient
            self._client = MlflowClient(tracking_uri=self.tracking_uri)
        client = self._client
        artifact_root = (self.local.workspace / "experiments/tracking/artifacts").resolve()
        if not artifact_root.is_relative_to(self.local.workspace):
            raise ValueError("MLflow artifact path escapes workspace")
        expected_location = artifact_root.as_uri()
        experiment = client.get_experiment_by_name(run.config.experiment_family)
        if experiment is None:
            experiment_id = client.create_experiment(run.config.experiment_family, artifact_location=expected_location)
            experiment = client.get_experiment(experiment_id)
        if experiment.artifact_location.rstrip("/") != expected_location.rstrip("/"):
            raise ValueError("MLflow experiment artifact location differs from local configuration")
        tags = {key: canonical_json(value) if not isinstance(value, str) else value
                for key, value in run.identity().items()}
        tags["tracking_metadata_hash"] = run.metadata_hash()
        tags["mlflow.runName"] = run.run_id
        created = client.create_run(experiment.experiment_id, tags=tags)
        self._remote_ids[run.run_id] = created.info.run_id
        if run.config.runner is not None:
            config = run.config
            params = {"seed": config.seed, "temperature": config.runner.temperature,
                      "max_tokens": config.runner.max_tokens, **config.budget.to_dict(),
                      "initial_retrieval_limit": config.runner.initial_retrieval_limit,
                      "corrective_retrieval_limit": config.runner.corrective_retrieval_limit}
            for role, settings in json.loads(config.runner.role_settings_json).items():
                for key in ("model", "revision", "provider", "prompt_version"):
                    params[f"{role}.{key}"] = settings[key]
            for key, value in params.items():
                client.log_param(created.info.run_id, key, canonical_json(value))

    def record(self, run_id: str, event: ExperimentEvent) -> None:
        remote_id = self._remote_ids[run_id]
        self._client.set_tag(remote_id, "last_event", event.name)
        prefix = "infra." if event.experiment_status == INFRA_STATUS else "runtime."
        self._client.log_metric(remote_id, prefix + "events_recorded", event.sequence + 1,
                                step=event.sequence)
        if event.name == "runner.sample_completed":
            for key, value in json.loads(event.payload_json)["diagnostics"].items():
                if type(value) in (int, float):
                    self._client.log_metric(remote_id, prefix + key, value, step=event.sequence)

    def finish(self, run_id: str, status: RunLifecycleStatus) -> None:
        manifest = self.local.store.load(run_id)
        if manifest.status is not status or status not in {RunLifecycleStatus.COMPLETED, RunLifecycleStatus.FAILED}:
            raise InvalidLifecycleTransition("MLflow cannot finish before canonical local finalization")
        remote_id = self._remote_ids[run_id]
        run_dir = self.local.run_directory(run_id)
        # Verify the entire frozen bundle before uploading any of its files.
        if status in {RunLifecycleStatus.COMPLETED, RunLifecycleStatus.FAILED}:
            for record in manifest.artifacts:
                path = run_dir / record.path
                if path.stat().st_size != record.size_bytes or _sha_file(path) != record.sha256:
                    raise ValueError("canonical artifact integrity check failed")
            for record in manifest.artifacts:
                parent = Path(record.path).parent.as_posix()
                self._client.log_artifact(remote_id, str(run_dir / record.path),
                                          artifact_path=None if parent == "." else parent)
        self._client.log_artifact(remote_id, str(run_dir / self.local.store.manifest_filename))
        self._client.set_terminated(remote_id, status="FINISHED" if status is RunLifecycleStatus.COMPLETED else "FAILED")


class LocalFirstObserver:
    """Local failures propagate; mirror failures are sanitized and never fatal."""

    def __init__(self, local: LocalArtifactObserver, mirror: ExperimentObserver) -> None:
        self.local = local
        self.mirror = mirror
        self.delivery_errors: list[dict[str, str]] = []

    def _deliver(self, operation: str, run_id: str, *args: object) -> None:
        try:
            getattr(self.mirror, operation)(*args)
        except Exception as exc:
            self.delivery_errors.append({"run_id": run_id, "operation": operation,
                                         "error_type": type(exc).__name__})

    def start(self, run: TrackingRun) -> None:
        self.local.start(run)
        self._deliver("start", run.run_id, run)

    def record(self, run_id: str, event: ExperimentEvent) -> None:
        self.local.record(run_id, event)
        self._deliver("record", run_id, run_id, event)

    def finish(self, run_id: str, status: RunLifecycleStatus) -> None:
        self.local.finish(run_id, status)
        self._deliver("finish", run_id, run_id, status)
