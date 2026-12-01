"""Read-only rc0.2.0 prediction serialization. No evaluator/scoring imports."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
from types import MappingProxyType

from . import benchmark_koa as b
from .benchmark_koa_rc02 import IDENTITY_FILE, _verified
from .runner import FrozenPrediction, SampleStatus, safe_data
from .runner_config import canonical, digest
from .sufficiency_outcome import EvidenceSufficiencyOutcomeSnapshot
from .variants import get_variant


SCHEMA_PATHS = MappingProxyType({
    "koa_evidence_sufficiency": "evaluator/schemas/evidence_sufficiency_prediction.schema.json",
    "koa_recovery_evidence_gating": "evaluator/schemas/recovery_prediction.schema.json",
})


@dataclass(frozen=True)
class ValidatedPrediction:
    task_type: str
    sample_id: str
    benchmark_release: str
    release_manifest_hash: str
    schema_path: str
    schema_sha256: str
    internal_output_hash: str
    method_variant: str
    payload_json: str

    @property
    def content_hash(self):
        return b._sha256(self.payload_json.encode("utf-8"))

    def identity(self):
        return {"task_type": self.task_type, "sample_id": self.sample_id,
            "benchmark_release": self.benchmark_release, "release_manifest_hash": self.release_manifest_hash,
            "schema_path": self.schema_path, "schema_sha256": self.schema_sha256,
            "internal_output_hash": self.internal_output_hash,
            "internal_output_kind": ("EvidenceSufficiencyOutcomeSnapshot" if self.task_type == "koa_evidence_sufficiency"
                                     else "FrozenPrediction"),
            "method_variant": self.method_variant, "serialized_prediction_hash": self.content_hash}


class BenchmarkPredictionAdapter:
    """Loads only pinned release/inventory and two prediction schemas.

    Uses the already configured JSON-Schema interpreter, not benchmark Python
    code. -I/-B and stdin JSON avoid benchmark writes and external schema fetches.
    """
    def __init__(self, environment=None):
        env = dict(os.environ if environment is None else environment)
        self.root = b.resolve_benchmark_root(env)
        self.pinned = MappingProxyType(json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))["rc0.2.0"])
        raw_python = env.get("KOA_VALIDATION_PYTHON")
        if not raw_python or not Path(raw_python).is_absolute() or not Path(raw_python).is_file():
            raise b.BenchmarkValidationError("explicit existing KOA_VALIDATION_PYTHON required for JSON Schema")
        self.python = str(Path(raw_python).resolve())
        self.schemas = MappingProxyType({task: self._schema(task) for task in SCHEMA_PATHS})

    def _schema(self, task):
        if task not in SCHEMA_PATHS:
            raise b.BenchmarkValidationError("unsupported prediction task")
        release = json.loads(_verified(self.root, "REVIEW_RELEASE_MANIFEST.json", self.pinned["release_manifest_sha256"]))
        if release["review_release_version"] != "rc0.2.0" or release["benchmark_name"] != "KOA-GuidelineBench":
            raise b.BenchmarkValidationError("prediction release mismatch")
        _verified(self.root, "runtime/BENCHMARK_MANIFEST.json", self.pinned["runtime_manifest_sha256"])
        inventory = json.loads(_verified(self.root, "EVALUATOR_INVENTORY.json", release["inventory_sha256"]["evaluator"]))
        path = SCHEMA_PATHS[task]
        expected = inventory["asset_sha256"][path.removeprefix("evaluator/")]
        raw = _verified(self.root, path, expected)
        schema = json.loads(raw)
        def no_external_refs(value):
            if isinstance(value, dict):
                if "$ref" in value or "$dynamicRef" in value:
                    raise b.BenchmarkValidationError("external schema resolution forbidden")
                for item in value.values():
                    no_external_refs(item)
            elif isinstance(value, list):
                for item in value:
                    no_external_refs(item)
        no_external_refs(schema)
        return raw, expected

    def validate_payload(self, task, payload, *, sample_id):
        """No coercion; schema validation precedes identity checks and emission."""
        safe_data(payload)
        if type(payload) is not dict or "metadata" in payload:
            raise b.BenchmarkValidationError("prediction metadata is not emitted by method serializers")
        raw, schema_hash = self._schema(task)  # Detect changes after adapter construction.
        if (raw, schema_hash) != self.schemas[task]:
            raise b.BenchmarkValidationError("prediction schema drift")
        program = (
            "import json,sys; from jsonschema import Draft202012Validator; "
            "x=json.load(sys.stdin); Draft202012Validator.check_schema(x['schema']); "
            "Draft202012Validator(x['schema']).validate(x['prediction']); print('VALID')"
        )
        try:
            result = subprocess.run([self.python, "-I", "-B", "-c", program],
                input=canonical({"schema": json.loads(raw), "prediction": payload}),
                text=True, encoding="utf-8", capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise b.BenchmarkValidationError("prediction schema validator unavailable") from exc
        if result.returncode != 0 or result.stdout.strip() != "VALID":
            raise b.BenchmarkValidationError("benchmark-owned prediction schema rejected payload")
        identity = (payload["pair_id"] + "/" + payload["bundle_id"]
                    if task == "koa_evidence_sufficiency" else payload["case_id"])
        if type(sample_id) is not str or identity != sample_id:
            raise b.BenchmarkValidationError("prediction sample identity mismatch")

    def _serialize(self, task, sample_id, payload, internal_hash, variant):
        get_variant(variant)
        self.validate_payload(task, payload, sample_id=sample_id)
        return ValidatedPrediction(task, sample_id, "rc0.2.0", self.pinned["release_manifest_sha256"],
            SCHEMA_PATHS[task], self.schemas[task][1], internal_hash, variant, canonical(payload))

    def serialize_sufficiency(self, snapshot, *, binding):
        if type(snapshot) is not EvidenceSufficiencyOutcomeSnapshot:
            raise b.BenchmarkValidationError("explicit frozen sufficiency outcome required; final action is not sufficiency")
        snapshot.verify_binding(binding)
        return self._serialize("koa_evidence_sufficiency", snapshot.sample_id,
            {"pair_id": snapshot.pair_id, "bundle_id": snapshot.bundle_id, "prediction": snapshot.decision.value},
            snapshot.content_hash, snapshot.method_variant)

    def serialize_recovery(self, prediction, *, case_id, method_variant):
        if type(prediction) is not FrozenPrediction:
            raise b.BenchmarkValidationError("Recovery requires FrozenPrediction")
        if prediction.status not in {SampleStatus.COMPLETED_ANSWER, SampleStatus.COMPLETED_ABSTAIN}:
            raise b.BenchmarkValidationError("infrastructure failure is not scientific Recovery output")
        if case_id != prediction.sample_id:
            raise b.BenchmarkValidationError("Recovery case/sample identity mismatch")
        return self._serialize("koa_recovery_evidence_gating", prediction.sample_id,
            prediction.recovery_output(case_id=case_id), digest(prediction.to_dict()), method_variant)

    def validate_record(self, record):
        if type(record) is not ValidatedPrediction or record.task_type not in SCHEMA_PATHS:
            raise b.BenchmarkValidationError("typed validated prediction required")
        get_variant(record.method_variant)
        if (record.benchmark_release != "rc0.2.0"
                or record.release_manifest_hash != self.pinned["release_manifest_sha256"]
                or record.schema_path != SCHEMA_PATHS[record.task_type]
                or record.schema_sha256 != self.schemas[record.task_type][1]
                or record.payload_json != canonical(json.loads(record.payload_json))
                or len(record.internal_output_hash) != 64
                or any(c not in "0123456789abcdef" for c in record.internal_output_hash)):
            raise b.BenchmarkValidationError("prediction provenance mismatch")
        from .variants import SUFFICIENCY_CAPABILITIES, SufficiencyCapability
        if (record.task_type == "koa_evidence_sufficiency" and
                SUFFICIENCY_CAPABILITIES[record.method_variant] is SufficiencyCapability.UNSUPPORTED_TASK):
            raise b.BenchmarkValidationError("UNSUPPORTED_TASK")
        self.validate_payload(record.task_type, json.loads(record.payload_json), sample_id=record.sample_id)
