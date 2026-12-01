"""Read-only DEV adapter with separate connection and runtime readiness.

The adapter deliberately exposes only paths and fields needed for benchmark
identity, task-contract discovery, DEV assignment, and model-visible inputs.
It never opens gold files or reviewer-only artifacts and does not import or
invoke the benchmark evaluator. Only DEV records are returned as method inputs.
The legacy connection does not read TEST task records. The rc0.2.0 connection
additionally invokes the hash-pinned benchmark-owned inference validator;
structural TEST input validation is separate from TEST execution/loading.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Optional, Sequence, Tuple

from .experiment import (
    GoldFreeRuntimeInput,
    GoldIsolationError,
    RUNTIME_INPUT_SCHEMA_VERSION,
    reject_forbidden_runtime_fields,
)


BENCHMARK_NAME = "KOA-GuidelineBench"
REVIEW_RELEASE = "rc0.1.0"
ACTIVE_REVIEW_RELEASE = "rc0.2.0"
SUPPORTED_REVIEW_RELEASES = (REVIEW_RELEASE, ACTIVE_REVIEW_RELEASE)
BENCHMARK_ROOT_ENV = "KOA_BENCH_ROOT"

_TASK_FILES = {
    "koa_evidence_sufficiency": "tasks/evidence_sufficiency.yaml",
    "koa_recovery_evidence_gating": "tasks/corrective_recovery.yaml",
}
_SCHEMA_FILES = (
    "schemas/evidence_path.schema.json",
    "schemas/evidence_sufficiency_prediction.schema.json",
    "schemas/evidence_unit.schema.json",
    "schemas/recovery_case.schema.json",
    "schemas/recovery_prediction.schema.json",
    "schemas/semantic_intent.schema.json",
    "schemas/source.schema.json",
    "schemas/sufficiency_bundle.schema.json",
    "schemas/sufficiency_pair.schema.json",
    "schemas/sufficiency_role.schema.json",
)
_DEV_INPUT_FILES = (
    "data/sufficiency/dev_pairs.jsonl",
    "data/recovery/dev_cases.jsonl",
)
_ASSET_FILES = (
    "data/knowledge/evidence_paths.jsonl",
    "data/knowledge/evidence_units.jsonl",
    "data/knowledge/semantic_intents.jsonl",
    "data/knowledge/sources.jsonl",
)
_REQUIRED_READ_PATHS = frozenset(
    {
        "BENCHMARK_MANIFEST.json",
        "data/splits/dev.json",
        "evaluation/evaluate.py",
        *_TASK_FILES.values(),
        *_SCHEMA_FILES,
        *_DEV_INPUT_FILES,
        *_ASSET_FILES,
    }
)
_TEST_ASSIGNMENT_PATH = "data/splits/test.json"
_FORBIDDEN_RUNTIME_PATH_MARKERS = (
    "reviewer_only",
    "test_gold",
    "private_gold",
)


class KOABenchmarkError(ValueError):
    """Base error for KOA connection and adapter failures."""


class BenchmarkConfigurationError(KOABenchmarkError):
    """Raised when KOA_BENCH_ROOT is missing or unusable."""


class BenchmarkValidationError(KOABenchmarkError):
    """Raised when the local package is not the pinned review release."""


class BenchmarkDataError(KOABenchmarkError):
    """Raised when an allowlisted DEV task input is malformed or unsafe."""


def resolve_benchmark_root(environment: Optional[Mapping[str, str]] = None) -> Path:
    """Resolve only the explicitly configured package root; never discover it."""

    configured = (os.environ if environment is None else environment).get(
        BENCHMARK_ROOT_ENV
    )
    if configured is None or not configured.strip():
        raise BenchmarkConfigurationError(
            f"{BENCHMARK_ROOT_ENV} must point to the KOA-GuidelineBench "
            f"{REVIEW_RELEASE} review package root"
        )
    root = Path(configured).expanduser()
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise BenchmarkConfigurationError(
            f"{BENCHMARK_ROOT_ENV} does not exist or cannot be resolved: {root}"
        ) from exc
    if not resolved.is_dir():
        raise BenchmarkConfigurationError(
            f"{BENCHMARK_ROOT_ENV} must name a directory: {resolved}"
        )
    return resolved


@dataclass(frozen=True)
class BenchmarkIdentity:
    benchmark_name: str
    review_release: str
    runtime_root: Path
    manifest_path: Path
    manifest_sha256: str
    runtime_manifest_sha256: str
    runtime_inventory_sha256: str


@dataclass(frozen=True)
class ContractFile:
    relative_path: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class TaskContract:
    """Runtime-safe projection of a benchmark-owned task YAML contract."""

    task_id: str
    version: str
    benchmark_version: str
    unit_of_evaluation: str
    required_input_ids: Tuple[str, ...]
    presented_material: str
    prediction_schema: str
    required_prediction_fields: Tuple[str, ...]
    allowed_prediction_values: Tuple[str, ...]


@dataclass(frozen=True)
class DevAssignment:
    split: str
    split_version: str
    authority: str
    pair_ids: Tuple[str, ...]
    case_ids: Tuple[str, ...]


@dataclass(frozen=True)
class SharedAsset:
    asset_type: str
    canonical_path: str
    sha256: str
    size_bytes: int
    count: Optional[int] = None
    accessible: bool = True


@dataclass(frozen=True)
class BenchmarkConnection:
    identity: BenchmarkIdentity
    task_contracts: Tuple[TaskContract, ...]
    schemas: Tuple[ContractFile, ...]
    dev_assignment: DevAssignment
    dev_input_files: Tuple[ContractFile, ...]
    shared_assets: Tuple[SharedAsset, ...]
    evaluator: ContractFile
    test_assignment_available: bool
    test_gold_runtime_available: bool
    public_release: bool
    release_status: str
    connection_ready: bool = True
    runtime_contract_ready: bool = False
    runtime_validation: Optional[Mapping[str, Any]] = None


@dataclass(frozen=True)
class EvidenceCitation:
    pdf_page_start: int
    pdf_page_end: int
    selector: str
    source_file_sha256: str


@dataclass(frozen=True)
class PresentedEvidence:
    evidence_id: str
    source_document_id: str
    text: str
    citation: EvidenceCitation


@dataclass(frozen=True)
class SufficiencyBundleInput:
    bundle_id: str
    presentation_id: str
    query_variants: Tuple[Tuple[str, str], ...]
    evidence: Tuple[PresentedEvidence, ...]

    def runtime_input(self, *, pair_id: str, locale: str) -> GoldFreeRuntimeInput:
        variants = dict(self.query_variants)
        if locale not in variants:
            raise BenchmarkDataError(f"unsupported query locale: {locale}")
        return GoldFreeRuntimeInput(
            schema_version=RUNTIME_INPUT_SCHEMA_VERSION,
            run_id=f"{pair_id}/{self.bundle_id}",
            question_text=variants[locale],
            metadata={"question_type": "koa_evidence_sufficiency", "locale": locale},
        )


@dataclass(frozen=True)
class SufficiencyPairInput:
    pair_id: str
    si_id: str
    bundles: Tuple[SufficiencyBundleInput, ...]


@dataclass(frozen=True)
class RecoveryCaseInput:
    case_id: str
    information_need_reference: str
    locked_source_scope: Tuple[str, ...]

    @property
    def runtime_input(self) -> GoldFreeRuntimeInput:
        return GoldFreeRuntimeInput(
            schema_version=RUNTIME_INPUT_SCHEMA_VERSION,
            run_id=self.case_id,
            question_text=self.information_need_reference,
            metadata={"question_type": "koa_recovery_evidence_gating"},
        )


def _json_object(raw: bytes, label: str) -> Mapping[str, Any]:
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BenchmarkValidationError(f"malformed JSON in {label}") from exc
    if not isinstance(value, Mapping):
        raise BenchmarkValidationError(f"{label} must contain a JSON object")
    return value


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise BenchmarkValidationError(f"cannot read required benchmark file: {path}") from exc
    return digest.hexdigest()


def _contained_file(root: Path, relative_path: str) -> Path:
    pure = PurePosixPath(relative_path)
    if pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise BenchmarkValidationError(f"unsafe benchmark-relative path: {relative_path}")
    try:
        candidate = (root.joinpath(*pure.parts)).resolve(strict=True)
    except OSError as exc:
        raise BenchmarkValidationError(f"required benchmark file is missing: {relative_path}") from exc
    try:
        candidate.relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise BenchmarkValidationError(f"benchmark path escapes its root: {relative_path}") from exc
    if not candidate.is_file():
        raise BenchmarkValidationError(f"required benchmark path is not a file: {relative_path}")
    return candidate


def _read_root_file(root: Path, relative_path: str) -> bytes:
    path = _contained_file(root, relative_path)
    try:
        return path.read_bytes()
    except OSError as exc:
        raise BenchmarkValidationError(f"cannot read benchmark file: {relative_path}") from exc


def _inventory_entries(
    root: Path,
    inventory: Mapping[str, Any],
    release_manifest: Mapping[str, Any],
) -> Mapping[str, Mapping[str, Any]]:
    entries = inventory.get("entries")
    if not isinstance(entries, list):
        raise BenchmarkValidationError("RUNTIME_INVENTORY.json entries must be a list")
    declared_count = inventory.get("file_count")
    if type(declared_count) is not int or declared_count != len(entries):
        raise BenchmarkValidationError("runtime inventory file_count does not match entries")
    total_size = 0
    normalized: dict[str, Mapping[str, Any]] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise BenchmarkValidationError(f"runtime inventory entry {index} is malformed")
        relative = entry.get("relative_path")
        digest = entry.get("sha256")
        size = entry.get("size")
        exposure = entry.get("exposure")
        if (
            type(relative) is not str
            or not relative
            or type(digest) is not str
            or len(digest) != 64
            or type(size) is not int
            or size < 0
            or exposure != "REVIEW_RUNTIME"
        ):
            raise BenchmarkValidationError(f"runtime inventory entry {index} has invalid fields")
        pure = PurePosixPath(relative)
        if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
            raise BenchmarkValidationError(f"unsafe inventory path: {relative}")
        folded = relative.casefold()
        if any(marker in folded for marker in _FORBIDDEN_RUNTIME_PATH_MARKERS):
            raise BenchmarkValidationError(
                f"reviewer-only gold path is listed in the runtime inventory: {relative}"
            )
        if relative in normalized:
            raise BenchmarkValidationError(f"duplicate runtime inventory path: {relative}")
        normalized[relative] = entry
        total_size += size
    if inventory.get("total_size") != total_size:
        raise BenchmarkValidationError("runtime inventory total_size does not match entries")

    layers = release_manifest.get("layer_inventories")
    runtime_layer = layers.get("runtime") if isinstance(layers, Mapping) else None
    expected_hash = runtime_layer.get("inventory_sha256") if isinstance(runtime_layer, Mapping) else None
    inventory_path = _contained_file(root, "RUNTIME_INVENTORY.json")
    actual_hash = _sha256_file(inventory_path)
    if type(expected_hash) is not str or actual_hash != expected_hash:
        raise BenchmarkValidationError("runtime inventory hash does not match release manifest")
    if runtime_layer.get("file_count") != declared_count:
        raise BenchmarkValidationError("runtime inventory count does not match release manifest")
    return normalized


def _verified_runtime_bytes(
    runtime_root: Path,
    relative_path: str,
    inventory: Mapping[str, Mapping[str, Any]],
) -> Tuple[bytes, ContractFile]:
    if relative_path not in _REQUIRED_READ_PATHS:
        raise BenchmarkValidationError(f"runtime adapter path is not allowlisted: {relative_path}")
    entry = inventory.get(relative_path)
    if entry is None or entry.get("role") != "TASK_INPUT_OR_RUNTIME_CONTRACT":
        raise BenchmarkValidationError(f"required runtime contract is absent from inventory: {relative_path}")
    path = _contained_file(runtime_root, relative_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BenchmarkValidationError(f"cannot read runtime contract: {relative_path}") from exc
    digest = _sha256(raw)
    if digest != entry["sha256"] or len(raw) != entry["size"]:
        raise BenchmarkValidationError(f"runtime file hash/size mismatch: {relative_path}")
    return raw, ContractFile(relative_path, digest, len(raw))


def _verified_runtime_file(
    runtime_root: Path,
    relative_path: str,
    inventory: Mapping[str, Mapping[str, Any]],
) -> ContractFile:
    """Hash an allowlisted file without retaining its contents in memory."""

    if relative_path not in _REQUIRED_READ_PATHS:
        raise BenchmarkValidationError(f"runtime adapter path is not allowlisted: {relative_path}")
    entry = inventory.get(relative_path)
    if entry is None or entry.get("role") != "TASK_INPUT_OR_RUNTIME_CONTRACT":
        raise BenchmarkValidationError(f"required runtime contract is absent from inventory: {relative_path}")
    path = _contained_file(runtime_root, relative_path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise BenchmarkValidationError(f"cannot stat runtime contract: {relative_path}") from exc
    digest = _sha256_file(path)
    if digest != entry["sha256"] or size != entry["size"]:
        raise BenchmarkValidationError(f"runtime file hash/size mismatch: {relative_path}")
    return ContractFile(relative_path, digest, size)


def _parse_task_contract(
    raw: bytes,
    *,
    expected_task_id: str,
    runtime_version: str,
    schemas: Mapping[str, ContractFile],
) -> TaskContract:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise BenchmarkValidationError(
            "PyYAML is required to load the benchmark-owned YAML task contracts"
        ) from exc
    try:
        value = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise BenchmarkValidationError(f"malformed YAML task contract: {expected_task_id}") from exc
    if not isinstance(value, Mapping):
        raise BenchmarkValidationError(f"task contract {expected_task_id} must be a mapping")
    if value.get("task_id") != expected_task_id:
        raise BenchmarkValidationError(f"unexpected task_id in {expected_task_id} contract")
    for key in ("version", "benchmark_version", "unit_of_evaluation"):
        if type(value.get(key)) is not str or not value[key].strip():
            raise BenchmarkValidationError(f"task contract {expected_task_id} lacks {key}")
    if value["benchmark_version"] != runtime_version:
        raise BenchmarkValidationError(f"task contract {expected_task_id} targets another runtime version")
    input_contract = value.get("input_contract")
    prediction_contract = value.get("prediction_contract")
    if not isinstance(input_contract, Mapping) or not isinstance(prediction_contract, Mapping):
        raise BenchmarkValidationError(f"task contract {expected_task_id} lacks input/prediction contracts")
    required_ids = input_contract.get("required_ids")
    required_prediction_fields = prediction_contract.get("required_fields")
    allowed_values = prediction_contract.get("allowed_values")
    schema_path = prediction_contract.get("schema")
    if not all(
        isinstance(values, list) and values and all(type(item) is str and item for item in values)
        for values in (required_ids, required_prediction_fields, allowed_values)
    ):
        raise BenchmarkValidationError(f"task contract {expected_task_id} has malformed field lists")
    if type(schema_path) is not str or schema_path not in schemas:
        raise BenchmarkValidationError(f"task contract {expected_task_id} references a missing schema")
    presented_material = input_contract.get("presented_material")
    if type(presented_material) is not str or not presented_material:
        raise BenchmarkValidationError(f"task contract {expected_task_id} lacks presented_material")
    # Deliberately do not retain gold_mapping, gold_semantics, metric labels, or
    # arbitrary task YAML metadata in the method-side runtime contract.
    return TaskContract(
        task_id=expected_task_id,
        version=value["version"],
        benchmark_version=value["benchmark_version"],
        unit_of_evaluation=value["unit_of_evaluation"],
        required_input_ids=tuple(required_ids),
        presented_material=presented_material,
        prediction_schema=schema_path,
        required_prediction_fields=tuple(required_prediction_fields),
        allowed_prediction_values=tuple(allowed_values),
    )


def _load_dev_assignment(
    raw: bytes,
    expected_count: int,
    expected_normalization_version: str,
) -> DevAssignment:
    value = _json_object(raw, "DEV split assignment")
    if value.get("benchmark") != BENCHMARK_NAME or value.get("split") != "dev":
        raise BenchmarkValidationError("DEV assignment benchmark/split identity mismatch")
    authority = value.get("split_authority")
    split_version = value.get("split_version")
    instances = value.get("evaluation_instances")
    if type(authority) is not str or not authority or type(split_version) is not str or not split_version:
        raise BenchmarkValidationError("DEV assignment lacks split authority/version")
    if value.get("normalization_version") != expected_normalization_version:
        raise BenchmarkValidationError("DEV assignment normalization version mismatch")
    if not isinstance(instances, Mapping):
        raise BenchmarkValidationError("DEV assignment lacks evaluation_instances")
    raw_pairs = instances.get("evidence_sufficiency")
    raw_cases = instances.get("recovery_evidence_gating")
    if not isinstance(raw_pairs, list) or not isinstance(raw_cases, list):
        raise BenchmarkValidationError("DEV assignment lacks required task ID lists")
    pair_ids = _unique_text_ids(raw_pairs, "DEV pair IDs")
    case_ids = _unique_text_ids(raw_cases, "DEV case IDs")
    if len(pair_ids) + len(case_ids) != expected_count:
        raise BenchmarkValidationError("DEV assignment count does not match benchmark manifest")
    return DevAssignment("dev", split_version, authority, pair_ids, case_ids)


def _unique_text_ids(values: Sequence[object], label: str) -> Tuple[str, ...]:
    result: list[str] = []
    for value in values:
        if type(value) is not str or not value.strip():
            raise BenchmarkValidationError(f"{label} contain a non-text ID")
        result.append(value)
    if len(result) != len(set(result)):
        raise BenchmarkValidationError(f"{label} contain duplicate IDs")
    return tuple(result)


def _test_assignment_is_available(
    runtime_root: Path,
    entries: Mapping[str, Mapping[str, Any]],
) -> bool:
    entry = entries.get(_TEST_ASSIGNMENT_PATH)
    if entry is None or entry.get("role") != "TASK_INPUT_OR_RUNTIME_CONTRACT":
        return False
    try:
        path = _contained_file(runtime_root, _TEST_ASSIGNMENT_PATH)
    except BenchmarkValidationError:
        return False
    # Path metadata only: TEST assignment content is intentionally not read.
    return path.stat().st_size == entry.get("size")


def connect_koa_benchmark(
    environment: Optional[Mapping[str, str]] = None,
) -> BenchmarkConnection:
    """Validate the pinned release and return only method-safe contract data."""

    package_root = resolve_benchmark_root(environment)
    release_manifest_bytes = _read_root_file(package_root, "REVIEW_RELEASE_MANIFEST.json")
    release_manifest = _json_object(release_manifest_bytes, "REVIEW_RELEASE_MANIFEST.json")
    if release_manifest.get("benchmark_name") != BENCHMARK_NAME:
        raise BenchmarkValidationError("benchmark name does not match KOA-GuidelineBench")
    if release_manifest.get("review_release_version") == ACTIVE_REVIEW_RELEASE:
        from .benchmark_koa_rc02 import connect_rc02
        return connect_rc02(package_root, environment)
    if release_manifest.get("review_release_version") != REVIEW_RELEASE:
        raise BenchmarkValidationError(
            f"unsupported KOA review release: {release_manifest.get('review_release_version')!r}; "
            f"expected {REVIEW_RELEASE}"
        )
    if release_manifest.get("test_gold_runtime_exposed") is not False:
        raise BenchmarkValidationError("release manifest does not establish TEST GOLD isolation")
    if type(release_manifest.get("public_release")) is not bool:
        raise BenchmarkValidationError("release manifest lacks public_release status")
    normalization_version = release_manifest.get("normalization_version")
    if type(normalization_version) is not str or not normalization_version.strip():
        raise BenchmarkValidationError("release manifest lacks normalization_version")

    runtime_root = _contained_file(package_root, "runtime/README.md").parent
    # The runtime manifest itself is hash-bound by RUNTIME_INVENTORY.json.
    inventory_bytes = _read_root_file(package_root, "RUNTIME_INVENTORY.json")
    runtime_inventory = _json_object(inventory_bytes, "RUNTIME_INVENTORY.json")
    inventory_entries = _inventory_entries(package_root, runtime_inventory, release_manifest)
    runtime_manifest_bytes, runtime_manifest_file = _verified_runtime_bytes(
        runtime_root, "BENCHMARK_MANIFEST.json", inventory_entries
    )
    runtime_manifest = _json_object(runtime_manifest_bytes, "runtime/BENCHMARK_MANIFEST.json")
    if (
        runtime_manifest.get("benchmark_name") != BENCHMARK_NAME
        or runtime_manifest.get("review_release_version") != REVIEW_RELEASE
    ):
        raise BenchmarkValidationError("runtime manifest benchmark/release identity mismatch")
    if runtime_manifest.get("test_gold_runtime_exposed") is not False:
        raise BenchmarkValidationError("runtime manifest does not establish TEST GOLD isolation")
    if runtime_manifest.get("public_release") is not release_manifest.get("public_release"):
        raise BenchmarkValidationError("release/runtime public-release status mismatch")
    if runtime_manifest.get("evaluator_sha256") != release_manifest.get("evaluator_sha256"):
        raise BenchmarkValidationError("release/runtime evaluator identity mismatch")
    reviewer_location = runtime_manifest.get("reviewer_gold_location")
    if type(reviewer_location) is not str or not reviewer_location.strip():
        raise BenchmarkValidationError("runtime manifest lacks reviewer gold location metadata")
    lexical_reviewer_path = posixpath.normpath(posixpath.join("runtime", reviewer_location.replace("\\", "/")))
    if (
        lexical_reviewer_path in {"", ".", "runtime"}
        or lexical_reviewer_path.startswith("runtime/")
        or lexical_reviewer_path.startswith("/")
    ):
        raise BenchmarkValidationError("reviewer gold location is not outside runtime root")

    runtime_inventory_hash = _sha256(inventory_bytes)
    schemas: dict[str, ContractFile] = {}
    for relative in _SCHEMA_FILES:
        raw, descriptor = _verified_runtime_bytes(runtime_root, relative, inventory_entries)
        schema = _json_object(raw, relative)
        if type(schema.get("$schema")) is not str or not schema.get("type"):
            raise BenchmarkValidationError(f"schema contract is malformed: {relative}")
        schemas[relative] = descriptor

    task_contracts = []
    for task_id, relative in _TASK_FILES.items():
        raw, _ = _verified_runtime_bytes(runtime_root, relative, inventory_entries)
        task_contracts.append(
            _parse_task_contract(
                raw,
                expected_task_id=task_id,
                runtime_version=normalization_version,
                schemas=schemas,
            )
        )
    for task in task_contracts:
        if task.prediction_schema not in schemas:
            raise BenchmarkValidationError(f"required task schema is missing: {task.prediction_schema}")

    assignment_bytes, _ = _verified_runtime_bytes(
        runtime_root, "data/splits/dev.json", inventory_entries
    )
    expected_dev_count = runtime_manifest.get("dev_count")
    if type(expected_dev_count) is not int or expected_dev_count < 1:
        raise BenchmarkValidationError("runtime manifest has invalid DEV count")
    dev_assignment = _load_dev_assignment(
        assignment_bytes,
        expected_dev_count,
        normalization_version,
    )

    dev_input_files = []
    for relative in _DEV_INPUT_FILES:
        descriptor = _verified_runtime_file(runtime_root, relative, inventory_entries)
        dev_input_files.append(descriptor)

    assets = []
    for relative in _ASSET_FILES:
        descriptor = _verified_runtime_file(runtime_root, relative, inventory_entries)
        assets.append(
            SharedAsset(
                asset_type=Path(relative).stem,
                canonical_path=relative,
                sha256=descriptor.sha256,
                size_bytes=descriptor.size_bytes,
            )
        )

    evaluator = _verified_runtime_file(
        runtime_root, "evaluation/evaluate.py", inventory_entries
    )
    if evaluator.sha256 != runtime_manifest.get("evaluator_sha256"):
        raise BenchmarkValidationError("evaluator hash does not match runtime manifest")
    test_assignment_available = _test_assignment_is_available(runtime_root, inventory_entries)
    if not test_assignment_available:
        raise BenchmarkValidationError("TEST assignment is not available according to runtime inventory")

    identity = BenchmarkIdentity(
        benchmark_name=BENCHMARK_NAME,
        review_release=REVIEW_RELEASE,
        runtime_root=runtime_root,
        manifest_path=package_root / "REVIEW_RELEASE_MANIFEST.json",
        manifest_sha256=_sha256(release_manifest_bytes),
        runtime_manifest_sha256=runtime_manifest_file.sha256,
        runtime_inventory_sha256=runtime_inventory_hash,
    )
    return BenchmarkConnection(
        identity=identity,
        task_contracts=tuple(task_contracts),
        schemas=tuple(schemas[path] for path in _SCHEMA_FILES),
        dev_assignment=dev_assignment,
        dev_input_files=tuple(dev_input_files),
        shared_assets=tuple(assets),
        evaluator=evaluator,
        test_assignment_available=test_assignment_available,
        test_gold_runtime_available=False,
        public_release=release_manifest["public_release"],
        release_status=str(release_manifest.get("status", "UNKNOWN")),
    )


def _read_dev_jsonl(
    runtime_root: Path,
    relative_path: str,
    expected_hash: str,
    expected_size: int,
) -> Tuple[Mapping[str, Any], ...]:
    if relative_path not in _DEV_INPUT_FILES:
        raise BenchmarkDataError(f"DEV input path is not allowlisted: {relative_path}")
    path = _contained_file(runtime_root, relative_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BenchmarkDataError(f"cannot read DEV input: {relative_path}") from exc
    if _sha256(raw) != expected_hash or len(raw) != expected_size:
        raise BenchmarkDataError(f"DEV input hash/size mismatch: {relative_path}")
    records = []
    try:
        text = raw.decode("utf-8")
        for line_number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record, Mapping):
                raise BenchmarkDataError(f"{relative_path}:{line_number} must be a JSON object")
            reject_forbidden_runtime_fields(
                record, path=f"{relative_path}:{line_number}", error_type=GoldIsolationError
            )
            records.append(record)
    except (UnicodeDecodeError, json.JSONDecodeError, GoldIsolationError) as exc:
        raise BenchmarkDataError(f"unsafe or malformed DEV input in {relative_path}: {exc}") from exc
    return tuple(records)


def _required_text(value: object, label: str) -> str:
    if type(value) is not str or not value.strip():
        raise BenchmarkDataError(f"{label} must be non-empty text")
    return value


def _exact_keys(value: Mapping[str, Any], expected: frozenset[str], label: str) -> None:
    unknown = set(value) - expected
    missing = expected - set(value)
    if unknown or missing:
        details = []
        if missing:
            details.append("missing: " + ", ".join(sorted(missing)))
        if unknown:
            details.append("unknown: " + ", ".join(sorted(str(key) for key in unknown)))
        raise BenchmarkDataError(f"unexpected shape for {label} ({'; '.join(details)})")


def _project_citation(value: object) -> EvidenceCitation:
    if not isinstance(value, Mapping):
        raise BenchmarkDataError("evidence citation must be a mapping")
    keys = frozenset({"pdf_page_start", "pdf_page_end", "selector", "source_file_sha256"})
    _exact_keys(value, keys, "evidence citation")
    start, end = value["pdf_page_start"], value["pdf_page_end"]
    if type(start) is not int or type(end) is not int or start < 1 or end < start:
        raise BenchmarkDataError("evidence citation page range is invalid")
    digest = _required_text(value["source_file_sha256"], "citation source_file_sha256")
    try:
        valid_digest = len(bytes.fromhex(digest)) == 32
    except ValueError:
        valid_digest = False
    if not valid_digest:
        raise BenchmarkDataError("citation source_file_sha256 must be a SHA-256 hex digest")
    return EvidenceCitation(
        pdf_page_start=start,
        pdf_page_end=end,
        selector=_required_text(value["selector"], "citation selector"),
        source_file_sha256=digest,
    )


def _project_sufficiency_record(record: Mapping[str, Any], *, inference_only: bool = False) -> SufficiencyPairInput:
    keys = {"bundles", "pair_id", "si_id"}
    if not inference_only:
        keys.update({"evaluation_tier", "role"})
    _exact_keys(record, frozenset(keys), "sufficiency pair")
    pair_id = _required_text(record["pair_id"], "pair_id")
    si_id = _required_text(record["si_id"], "si_id")
    raw_bundles = record["bundles"]
    if not isinstance(raw_bundles, list) or not raw_bundles:
        raise BenchmarkDataError("sufficiency pair must contain at least one bundle")
    bundles = []
    seen_bundle_ids: set[str] = set()
    for raw_bundle in raw_bundles:
        if not isinstance(raw_bundle, Mapping):
            raise BenchmarkDataError("sufficiency bundle must be a mapping")
        _exact_keys(raw_bundle, frozenset({"bundle_id", "model_visible_representation"}), "sufficiency bundle")
        bundle_id = _required_text(raw_bundle["bundle_id"], "bundle_id")
        if bundle_id in seen_bundle_ids:
            raise BenchmarkDataError("duplicate bundle_id in pair")
        seen_bundle_ids.add(bundle_id)
        visible = raw_bundle["model_visible_representation"]
        if not isinstance(visible, Mapping):
            raise BenchmarkDataError("model_visible_representation must be a mapping")
        _exact_keys(visible, frozenset({"evidence", "presentation_id", "query_variants"}), "model-visible representation")
        raw_variants = visible["query_variants"]
        if not isinstance(raw_variants, Mapping):
            raise BenchmarkDataError("query_variants must be a mapping")
        _exact_keys(raw_variants, frozenset({"en", "vi"}), "query variants")
        query_variants = tuple(
            (locale, _required_text(raw_variants[locale], f"query_variants.{locale}"))
            for locale in ("en", "vi")
        )
        raw_evidence = visible["evidence"]
        if not isinstance(raw_evidence, list) or not raw_evidence:
            raise BenchmarkDataError("model-visible evidence must be a non-empty list")
        evidence = []
        seen_evidence_ids: set[str] = set()
        for item in raw_evidence:
            if not isinstance(item, Mapping):
                raise BenchmarkDataError("presented evidence item must be a mapping")
            _exact_keys(
                item,
                frozenset({"citation", "evidence_id", "source_document_id", "text"}),
                "presented evidence item",
            )
            evidence_id = _required_text(item["evidence_id"], "evidence_id")
            if evidence_id in seen_evidence_ids:
                raise BenchmarkDataError("duplicate evidence_id in presented bundle")
            seen_evidence_ids.add(evidence_id)
            evidence.append(
                PresentedEvidence(
                    evidence_id=evidence_id,
                    source_document_id=_required_text(item["source_document_id"], "source_document_id"),
                    text=_required_text(item["text"], "evidence text"),
                    citation=_project_citation(item["citation"]),
                )
            )
        bundles.append(
            SufficiencyBundleInput(
                bundle_id=bundle_id,
                presentation_id=_required_text(visible["presentation_id"], "presentation_id"),
                query_variants=query_variants,
                evidence=tuple(evidence),
            )
        )
    return SufficiencyPairInput(pair_id, si_id, tuple(bundles))


def _project_recovery_record(record: Mapping[str, Any]) -> RecoveryCaseInput:
    _exact_keys(
        record,
        frozenset({"case_id", "information_need_reference", "locked_source_scope"}),
        "recovery case",
    )
    raw_scope = record["locked_source_scope"]
    if not isinstance(raw_scope, list) or not raw_scope:
        raise BenchmarkDataError("locked_source_scope must be a non-empty list")
    scope = _unique_text_ids(raw_scope, "locked source scope")
    return RecoveryCaseInput(
        case_id=_required_text(record["case_id"], "case_id"),
        information_need_reference=_required_text(
            record["information_need_reference"], "information_need_reference"
        ),
        locked_source_scope=scope,
    )


class KOABenchmarkAdapter:
    """Read-only DEV input loader over a validated ``BenchmarkConnection``."""

    def __init__(self, connection: BenchmarkConnection):
        self._connection = connection

    @classmethod
    def connect(cls, environment: Optional[Mapping[str, str]] = None) -> "KOABenchmarkAdapter":
        return cls(connect_koa_benchmark(environment))

    @property
    def connection(self) -> BenchmarkConnection:
        return self._connection

    def load_dev_inputs(
        self,
    ) -> Tuple[Tuple[SufficiencyPairInput, ...], Tuple[RecoveryCaseInput, ...]]:
        runtime_root = self._connection.identity.runtime_root
        files = {item.relative_path: item for item in self._connection.dev_input_files}
        pair_records = _read_dev_jsonl(
            runtime_root,
            "data/sufficiency/dev_pairs.jsonl",
            files["data/sufficiency/dev_pairs.jsonl"].sha256,
            files["data/sufficiency/dev_pairs.jsonl"].size_bytes,
        )
        recovery_records = _read_dev_jsonl(
            runtime_root,
            "data/recovery/dev_cases.jsonl",
            files["data/recovery/dev_cases.jsonl"].sha256,
            files["data/recovery/dev_cases.jsonl"].size_bytes,
        )
        pairs = tuple(_project_sufficiency_record(item, inference_only=self._connection.identity.review_release == ACTIVE_REVIEW_RELEASE) for item in pair_records)
        cases = tuple(_project_recovery_record(item) for item in recovery_records)
        expected_pairs = set(self._connection.dev_assignment.pair_ids)
        expected_cases = set(self._connection.dev_assignment.case_ids)
        actual_pairs = [item.pair_id for item in pairs]
        actual_cases = [item.case_id for item in cases]
        if len(actual_pairs) != len(set(actual_pairs)) or set(actual_pairs) != expected_pairs:
            raise BenchmarkDataError("DEV sufficiency inputs do not match DEV assignment IDs")
        if len(actual_cases) != len(set(actual_cases)) or set(actual_cases) != expected_cases:
            raise BenchmarkDataError("DEV recovery inputs do not match DEV assignment IDs")
        return pairs, cases


__all__ = [
    "BENCHMARK_NAME",
    "BENCHMARK_ROOT_ENV",
    "REVIEW_RELEASE",
    "BenchmarkConfigurationError",
    "BenchmarkConnection",
    "BenchmarkDataError",
    "BenchmarkIdentity",
    "BenchmarkValidationError",
    "ContractFile",
    "DevAssignment",
    "EvidenceCitation",
    "KOABenchmarkAdapter",
    "KOABenchmarkError",
    "PresentedEvidence",
    "RecoveryCaseInput",
    "SharedAsset",
    "SufficiencyBundleInput",
    "SufficiencyPairInput",
    "TaskContract",
    "connect_koa_benchmark",
    "resolve_benchmark_root",
]
