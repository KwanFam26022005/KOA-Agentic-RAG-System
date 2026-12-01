"""Strict, gold-free ingestion of externally evaluated Recovery DEV receipts.

The legacy owner delivery proves population/eligible-set identities, but the
cached delivery contains no evaluated per-question output contract.  This
module explicitly defines a prospective reconciliation extension.  A header
only receipt cannot be upgraded by inventing missing evaluator indicators.
No evaluator, benchmark loader, network client or GOLD reader is imported.
"""
from dataclasses import dataclass
import hashlib
import json
import math


RECEIPT_SCHEMA = "phase4.recovery-dev-reconciliation.v1"
BENCHMARK = "KOA-GuidelineBench"
RELEASE = "rc0.2.0"
TASK = "recovery_evidence_gating"
ARMS = ("METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE")
OWNER_IDENTITY_FIELDS = ("release_manifest_sha256", "scoring_contract_sha256",
                         "evaluator_sha256")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _ids(value, name):
    if (type(value) not in (list, tuple) or not value
            or any(type(q) is not str or not q for q in value)
            or len(value) != len(set(value))):
        raise ValueError("EVALUATOR_BOUNDARY_INVALID_IDS:" + name)
    return tuple(sorted(value))


def _sha(value):
    return (type(value) is str and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def boundary_contract():
    """Public prospective contract identity; contains no cases or labels."""
    from .evaluator_reconciliation import RECEIPT_SCHEMA as OWNER_V2_SCHEMA
    return {"schema_version": RECEIPT_SCHEMA, "benchmark": BENCHMARK,
        "release": RELEASE, "split": "dev", "task": TASK,
        "primary_endpoint": "EVIDENCE_FOUND_FALSE_ABSTENTION_RATE",
        "owner_identity_fields": list(OWNER_IDENTITY_FIELDS),
        "population_count": 16, "primary_question_count": 8, "replicates": 3,
        "indicator": "EXTERNAL_OWNER_BINARY_FALSE_ABSTENTION_PER_ELIGIBLE_QUESTION",
        "reconciliation": "EXACT_ID_SETS_BINARY_INDICATORS_NUMERATOR_DENOMINATOR_AGGREGATE",
        "paired_ingestion": "ALL_TWO_ARMS_THREE_REPLICATES_REQUIRED",
        "legacy_header_receipt": "FAIL_CLOSED_NO_INDICATOR_IMPUTATION",
        "handoff": "OWNER_OUTPUT_BYTES_HASH_CHECKED_BEFORE_JSON_PARSE",
        "receipt_schema_sha256": hashlib.sha256(_canonical(reconciliation_schema()).encode("utf-8")).hexdigest(),
        "C1": "ONLY_AFTER_COMPLETE_RECONCILED_RAW_FROZEN_EVALUATION",
        "owner_extension_schema": OWNER_V2_SCHEMA,
        "owner_extension_context": "INDEPENDENT_EXACT_IDS_STATE_RECORDS_PREDICTION_HASHES",
        "synthetic_context_to_DEV_analysis": "FAIL_CLOSED"}


def boundary_contract_hash():
    return hashlib.sha256(_canonical(boundary_contract()).encode("utf-8")).hexdigest()


def reconciliation_schema():
    """Explicit extension schema, not a claim that the old owner emits it."""
    def obj(properties):
        return {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}
    ids = {"type": "array", "items": {"type": "string", "minLength": 1}, "uniqueItems": True}
    return obj({"schema_version": {"type": "string", "const": RECEIPT_SCHEMA},
        "benchmark": {"type": "string", "const": BENCHMARK},
        "release": {"type": "string", "const": RELEASE},
        "split": {"type": "string", "const": "dev"},
        "task": {"type": "string", "const": TASK},
        "arm": {"type": "string", "enum": list(ARMS)},
        "replicate": {"type": "integer", "enum": [1, 2, 3]},
        "prediction_count": {"type": "integer", "const": 16},
        "question_ids": {**ids, "minItems": 16, "maxItems": 16},
        "eligible_ids": {**ids, "minItems": 8, "maxItems": 8},
        "counts": obj({"N_found": {"type": "integer", "const": 8},
                       "false_abstentions": {"type": "integer", "minimum": 0, "maximum": 8}}),
        "metrics": obj({"false_abstention_rate": {"type": "number", "minimum": 0, "maximum": 1}}),
        "question_indicators": {"type": "array", "minItems": 8, "maxItems": 8,
            "items": obj({"question_id": {"type": "string", "minLength": 1},
                          "false_abstention": {"type": "integer", "enum": [0, 1]}})},
        "validation": obj({"status": {"type": "string", "const": "PASS"},
                           "prediction_ids_exact": {"type": "boolean", "const": True}}),
        "owner_identity": obj({name: {"type": "string", "pattern": "^[0-9a-f]{64}$"}
                               for name in OWNER_IDENTITY_FIELDS})})


@dataclass(frozen=True)
class DevEvaluationContract:
    """Independently frozen expected identities, never inferred from a receipt."""
    question_ids: tuple[str, ...]
    eligible_ids: tuple[str, ...]
    release_manifest_sha256: str
    scoring_contract_sha256: str
    evaluator_sha256: str

    def __post_init__(self):
        population = _ids(self.question_ids, "frozen_population")
        eligible = _ids(self.eligible_ids, "frozen_eligible")
        if (len(population) != 16 or len(eligible) != 8
                or not set(eligible).issubset(population)
                or any(not _sha(getattr(self, name)) for name in OWNER_IDENTITY_FIELDS)):
            raise ValueError("EVALUATOR_BOUNDARY_INVALID_FROZEN_CONTRACT")
        object.__setattr__(self, "question_ids", population)
        object.__setattr__(self, "eligible_ids", eligible)

    def owner_identity(self):
        return {name: getattr(self, name) for name in OWNER_IDENTITY_FIELDS}


def _validate_receipt(receipt, contract, arm, replicate):
    if type(contract) is not DevEvaluationContract:
        raise ValueError("EVALUATOR_BOUNDARY_FROZEN_CONTEXT_REQUIRED")
    if arm not in ARMS or type(replicate) is not int or replicate not in (1, 2, 3):
        raise ValueError("EVALUATOR_BOUNDARY_INVALID_ARM_REPLICATE")
    required = {"schema_version", "benchmark", "release", "split", "task", "arm",
        "replicate", "prediction_count", "question_ids", "eligible_ids", "counts",
        "metrics", "question_indicators", "validation", "owner_identity"}
    if type(receipt) is not dict or set(receipt) != required:
        raise ValueError("EVALUATOR_BOUNDARY_RECONCILIATION_EXTENSION_REQUIRED")
    expected = {"schema_version": RECEIPT_SCHEMA, "benchmark": BENCHMARK,
        "release": RELEASE, "split": "dev", "task": TASK,
        "arm": arm, "replicate": replicate, "prediction_count": 16}
    if (any(receipt[name] != value for name, value in expected.items())
            or type(receipt["prediction_count"]) is not int
            or type(receipt["replicate"]) is not int):
        raise ValueError("EVALUATOR_BOUNDARY_IDENTITY_MISMATCH")
    if (_ids(receipt["question_ids"], "receipt_population") != contract.question_ids
            or _ids(receipt["eligible_ids"], "receipt_eligible") != contract.eligible_ids
            or receipt["owner_identity"] != contract.owner_identity()
            or receipt["validation"] != {"status": "PASS", "prediction_ids_exact": True}
            or type(receipt["validation"]["prediction_ids_exact"]) is not bool):
        raise ValueError("EVALUATOR_BOUNDARY_POPULATION_OR_OWNER_MISMATCH")
    indicators = receipt["question_indicators"]
    if type(indicators) is not list or len(indicators) != 8:
        raise ValueError("EVALUATOR_BOUNDARY_INDICATOR_COUNT_MISMATCH")
    by_question = {}
    for row in indicators:
        if (type(row) is not dict or set(row) != {"question_id", "false_abstention"}
                or type(row["question_id"]) is not str
                or row["question_id"] not in contract.eligible_ids
                or row["question_id"] in by_question
                or type(row["false_abstention"]) is not int
                or row["false_abstention"] not in (0, 1)):
            raise ValueError("EVALUATOR_BOUNDARY_INVALID_OR_DUPLICATE_INDICATOR")
        by_question[row["question_id"]] = row["false_abstention"]
    if set(by_question) != set(contract.eligible_ids):
        raise ValueError("EVALUATOR_BOUNDARY_ELIGIBLE_INDICATORS_MISMATCH")
    counts, metrics = receipt["counts"], receipt["metrics"]
    if (type(counts) is not dict or set(counts) != {"N_found", "false_abstentions"}
            or type(counts["N_found"]) is not int or counts["N_found"] != 8
            or type(counts["false_abstentions"]) is not int
            or counts["false_abstentions"] != sum(by_question.values())
            or type(metrics) is not dict or set(metrics) != {"false_abstention_rate"}):
        raise ValueError("EVALUATOR_BOUNDARY_NUMERATOR_DENOMINATOR_MISMATCH")
    metric = metrics["false_abstention_rate"]
    if (type(metric) not in (int, float) or not math.isfinite(metric)
            or not 0 <= metric <= 1
            or metric != counts["false_abstentions"] / counts["N_found"]):
        raise ValueError("EVALUATOR_BOUNDARY_METRIC_RECONCILIATION_FAILED")
    return by_question


@dataclass(frozen=True)
class ValidatedDevEvaluation:
    """Stores immutable checked JSON, so later mutations cannot change scores."""
    receipt_json: str
    contract: DevEvaluationContract
    arm: str
    replicate: int

    def __post_init__(self):
        if type(self.receipt_json) is not str:
            raise ValueError("EVALUATOR_BOUNDARY_IMMUTABLE_RECEIPT_REQUIRED")
        decoded = json.loads(self.receipt_json)
        _validate_receipt(decoded, self.contract, self.arm, self.replicate)
        if _canonical(decoded) != self.receipt_json:
            raise ValueError("EVALUATOR_BOUNDARY_NONCANONICAL_RECEIPT")

    @classmethod
    def validate(cls, receipt, contract, *, arm, replicate):
        _validate_receipt(receipt, contract, arm, replicate)
        return cls(_canonical(receipt), contract, arm, replicate)

    def indicators(self):
        return _validate_receipt(json.loads(self.receipt_json), self.contract,
                                 self.arm, self.replicate)


def ingest_owner_receipt(raw_bytes, *, receipt_sha256, contract, arm, replicate):
    """Adapter from independently captured owner output; never fills fields.

    The caller pins these bytes in its immutable evaluator-output inventory and
    separately verifies the owner executable/delivery identities in ``contract``.
    This method checks the handoff bytes and requires the explicit extension.
    If the old evaluator emits only aggregate/header data, ingestion blocks;
    owner-side extension support must be established before future scoring.
    """
    from .evaluator_reconciliation import EvaluationContext, ingest_owner_receipt as ingest_v2
    if type(contract) is EvaluationContext:
        if (contract.arm != arm or contract.replicate != replicate
                or type(replicate) is not int):
            raise ValueError("EVALUATOR_BOUNDARY_INVALID_ARM_REPLICATE")
        return ingest_v2(raw_bytes, receipt_sha256=receipt_sha256, context=contract)
    if (type(raw_bytes) is not bytes or not _sha(receipt_sha256)
            or hashlib.sha256(raw_bytes).hexdigest() != receipt_sha256):
        raise ValueError("EVALUATOR_BOUNDARY_OWNER_HANDOFF_HASH_MISMATCH")
    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("EVALUATOR_BOUNDARY_DUPLICATE_JSON_FIELD")
            result[name] = value
        return result
    def reject_constant(value):
        raise ValueError("EVALUATOR_BOUNDARY_NONFINITE_JSON_NUMBER:" + value)
    receipt = json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=unique_object,
                         parse_constant=reject_constant)
    return ValidatedDevEvaluation.validate(receipt, contract, arm=arm, replicate=replicate)


@dataclass(frozen=True)
class ReconciledE1Evaluation:
    """All six owner outputs must agree with the same frozen population."""
    receipts: tuple[ValidatedDevEvaluation, ...]

    def __post_init__(self):
        from .evaluator_reconciliation import ValidatedEvaluation
        if (type(self.receipts) is tuple and len(self.receipts) == 6
                and all(type(r) is ValidatedEvaluation for r in self.receipts)):
            first = self.receipts[0].context
            for receipt in self.receipts:
                context = receipt.context
                if (context.benchmark != BENCHMARK or context.release != RELEASE
                        or context.split != "dev" or context.task != TASK
                        or len(context.question_ids) != 16 or len(context.eligible_ids) != 8
                        or context.question_ids != first.question_ids
                        or context.eligible_ids != first.eligible_ids
                        or dict(context.owner_identity) != dict(first.owner_identity)):
                    raise ValueError("EVALUATOR_BOUNDARY_DEV_CONTEXT_REQUIRED")
                receipt.indicators()
            actual = {(r.context.arm, r.context.replicate) for r in self.receipts}
            if actual != {(a, r) for a in ARMS for r in (1, 2, 3)}:
                raise ValueError("EVALUATOR_BOUNDARY_ARM_OR_REPLICATE_ALIGNMENT_MISMATCH")
            return
        if (type(self.receipts) is not tuple or len(self.receipts) != 6
                or any(type(r) is not ValidatedDevEvaluation for r in self.receipts)):
            raise ValueError("EVALUATOR_BOUNDARY_SIX_VALIDATED_RECEIPTS_REQUIRED")
        contract = self.receipts[0].contract
        actual = [(r.arm, r.replicate) for r in self.receipts]
        if (len(set(actual)) != 6
                or set(actual) != {(a, r) for a in ARMS for r in (1, 2, 3)}
                or any(r.contract != contract for r in self.receipts)):
            raise ValueError("EVALUATOR_BOUNDARY_ARM_OR_REPLICATE_ALIGNMENT_MISMATCH")
        for receipt in self.receipts:
            receipt.indicators()

    @property
    def contract(self):
        from .evaluator_reconciliation import ValidatedEvaluation
        if type(self.receipts[0]) is ValidatedEvaluation:
            context = self.receipts[0].context
            return DevEvaluationContract(context.question_ids, context.eligible_ids,
                **{name: context.owner_identity[name] for name in OWNER_IDENTITY_FIELDS})
        return self.receipts[0].contract

    def endpoint_records(self):
        from .paired_analysis import EndpointRecord
        from .evaluator_reconciliation import ValidatedEvaluation
        return tuple(EndpointRecord(q,
                         r.context.replicate if type(r) is ValidatedEvaluation else r.replicate,
                         r.context.arm if type(r) is ValidatedEvaluation else r.arm, value)
                     for r in self.receipts for q, value in sorted(r.indicators().items()))

    def receipt_hashes(self):
        return tuple(hashlib.sha256(r.receipt_json.encode("utf-8")).hexdigest()
                     for r in self.receipts)
