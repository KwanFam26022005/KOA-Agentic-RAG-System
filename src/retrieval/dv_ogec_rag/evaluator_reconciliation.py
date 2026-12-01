"""Gold-free reconciliation of owner-produced, context-bound evaluation records.

The owner evaluates; this module verifies the serialized records and aggregates.
It contains no evaluator, benchmark reader, medical judgment or statistical
estimator.  Expected identities and the owner-record projection hash must be
captured independently of the receipt being checked.
"""
from dataclasses import dataclass
import hashlib
import json
import math
from types import MappingProxyType
from typing import Mapping


RECEIPT_SCHEMA = "phase4.recovery-reconciliation.v2"
OWNER_IDENTITY_FIELDS = ("release_manifest_sha256", "scoring_contract_sha256",
                         "evaluator_sha256", "adapter_sha256")


def canonical(value):
    """Explicit structured serialization; never a Python repr identity."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _sha(value):
    return (type(value) is str and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _identifier(value):
    return (type(value) is str and bool(value)
            and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value))


def _ids(value, name, *, frozen=False):
    expected_type = tuple if frozen else list
    if (type(value) is not expected_type or not value
            or any(not _identifier(q) for q in value)
            or len(value) != len(set(value))):
        raise ValueError("EVALUATOR_RECONCILIATION_INVALID_IDS:" + name)
    return tuple(sorted(value))


def records_hash(records):
    """Identity of the exact owner-state projection, independent of row order.

    The caller must build the *expected* projection from captured owner state,
    rather than deriving the expected hash from the candidate receipt.
    """
    if type(records) not in (list, tuple):
        raise ValueError("EVALUATOR_RECONCILIATION_INVALID_RECORD_PROJECTION")
    for row in records:
        if (type(row) is not dict
                or set(row) != {"question_id", "eligible_for_endpoint", "false_abstention"}
                or not _identifier(row["question_id"])
                or type(row["eligible_for_endpoint"]) is not bool):
            raise ValueError("EVALUATOR_RECONCILIATION_INVALID_RECORD_PROJECTION")
        indicator = row["false_abstention"]
        if (row["eligible_for_endpoint"] and (type(indicator) is not int or indicator not in (0, 1))
                or not row["eligible_for_endpoint"] and indicator is not None):
            raise ValueError("EVALUATOR_RECONCILIATION_INVALID_RECORD_PROJECTION")
    ids = [r["question_id"] for r in records]
    if len(ids) != len(set(ids)):
        raise ValueError("EVALUATOR_RECONCILIATION_DUPLICATE_RECORD")
    return digest(sorted(records, key=lambda row: row["question_id"]))


records_sha256 = records_hash


@dataclass(frozen=True)
class EvaluationContext:
    """Independent immutable invocation context; no fixed DEV denominator."""
    benchmark: str
    release: str
    split: str
    task: str
    question_ids: tuple[str, ...]
    eligible_ids: tuple[str, ...]
    owner_identity: Mapping[str, str]
    arm: str
    replicate: int
    prediction_set_sha256: str
    owner_state_sha256: str
    expected_records_sha256: str

    def __post_init__(self):
        population = _ids(self.question_ids, "frozen_population", frozen=True)
        eligible = _ids(self.eligible_ids, "frozen_eligible", frozen=True)
        if (any(type(getattr(self, key)) is not str or not getattr(self, key)
                for key in ("benchmark", "release", "split", "task", "arm"))
                or type(self.replicate) is not int or self.replicate < 1
                or not set(eligible).issubset(population)
                or type(self.owner_identity) is not dict
                or set(self.owner_identity) != set(OWNER_IDENTITY_FIELDS)
                or any(not _sha(self.owner_identity[k]) for k in OWNER_IDENTITY_FIELDS)
                or any(not _sha(getattr(self, key)) for key in
                    ("prediction_set_sha256", "owner_state_sha256", "expected_records_sha256"))):
            raise ValueError("EVALUATOR_RECONCILIATION_INVALID_FROZEN_CONTEXT")
        object.__setattr__(self, "question_ids", population)
        object.__setattr__(self, "eligible_ids", eligible)
        object.__setattr__(self, "owner_identity", MappingProxyType(dict(self.owner_identity)))


def reconciliation_schema(context):
    """Closed receipt schema whose limits and identities bind the invocation."""
    if type(context) is not EvaluationContext:
        raise ValueError("EVALUATOR_RECONCILIATION_FROZEN_CONTEXT_REQUIRED")

    def obj(properties):
        return {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}

    def const(value, kind):
        return {"type": kind, "const": value}

    def ids(values):
        return {"type": "array", "minItems": len(values), "maxItems": len(values),
                "uniqueItems": True, "items": {"type": "string", "enum": list(values)}}

    rows = []
    for q in context.question_ids:
        eligible = q in context.eligible_ids
        rows.append(obj({"question_id": const(q, "string"),
            "eligible_for_endpoint": const(eligible, "boolean"),
            "false_abstention": {"type": "integer", "enum": [0, 1]} if eligible
                                else {"type": "null"}}))
    n = len(context.eligible_ids)
    return obj({"schema_version": const(RECEIPT_SCHEMA, "string"),
        **{key: const(getattr(context, key), "string")
           for key in ("benchmark", "release", "split", "task", "arm")},
        "replicate": const(context.replicate, "integer"),
        "prediction_count": const(len(context.question_ids), "integer"),
        "prediction_set_sha256": const(context.prediction_set_sha256, "string"),
        "question_ids": ids(context.question_ids), "eligible_ids": ids(context.eligible_ids),
        "per_question_records": {"type": "array", "minItems": len(rows),
            "maxItems": len(rows), "uniqueItems": True, "items": {"oneOf": rows}},
        "counts": obj({"N_found": const(n, "integer"),
            "false_abstentions": {"type": "integer", "minimum": 0, "maximum": n}}),
        "metrics": obj({"false_abstention_rate": {"type": "number", "minimum": 0, "maximum": 1}}),
        "validation": obj({"status": const("PASS", "string"),
                           "prediction_ids_exact": const(True, "boolean")}),
        "owner_identity": obj({k: const(context.owner_identity[k], "string")
                               for k in OWNER_IDENTITY_FIELDS}),
        "owner_state_sha256": const(context.owner_state_sha256, "string")})


schema = reconciliation_schema


def _checked(receipt, context):
    if type(context) is not EvaluationContext:
        raise ValueError("EVALUATOR_RECONCILIATION_FROZEN_CONTEXT_REQUIRED")
    required = {"schema_version", "benchmark", "release", "split", "task", "arm",
        "replicate", "prediction_count", "prediction_set_sha256", "question_ids",
        "eligible_ids", "per_question_records", "counts", "metrics", "validation",
        "owner_identity", "owner_state_sha256"}
    if type(receipt) is not dict or set(receipt) != required:
        raise ValueError("EVALUATOR_RECONCILIATION_EXTENSION_REQUIRED")
    expected = {"schema_version": RECEIPT_SCHEMA,
        **{k: getattr(context, k) for k in ("benchmark", "release", "split", "task", "arm")}}
    if (any(type(receipt[k]) is not str or receipt[k] != value for k, value in expected.items())
            or type(receipt["replicate"]) is not int or receipt["replicate"] != context.replicate
            or type(receipt["prediction_count"]) is not int
            or receipt["prediction_count"] != len(context.question_ids)
            or receipt["prediction_set_sha256"] != context.prediction_set_sha256
            or receipt["owner_state_sha256"] != context.owner_state_sha256):
        raise ValueError("EVALUATOR_RECONCILIATION_INVOCATION_IDENTITY_MISMATCH")
    if (_ids(receipt["question_ids"], "receipt_population") != context.question_ids
            or _ids(receipt["eligible_ids"], "receipt_eligible") != context.eligible_ids
            or type(receipt["owner_identity"]) is not dict
            or set(receipt["owner_identity"]) != set(OWNER_IDENTITY_FIELDS)
            or receipt["owner_identity"] != dict(context.owner_identity)
            or type(receipt["validation"]) is not dict
            or set(receipt["validation"]) != {"status", "prediction_ids_exact"}
            or receipt["validation"]["status"] != "PASS"
            or type(receipt["validation"]["prediction_ids_exact"]) is not bool
            or not receipt["validation"]["prediction_ids_exact"]):
        raise ValueError("EVALUATOR_RECONCILIATION_POPULATION_OR_OWNER_MISMATCH")
    rows = receipt["per_question_records"]
    if type(rows) is not list or len(rows) != len(context.question_ids):
        raise ValueError("EVALUATOR_RECONCILIATION_RECORD_COUNT_MISMATCH")
    observed = {}
    for row in rows:
        if (type(row) is not dict
                or set(row) != {"question_id", "eligible_for_endpoint", "false_abstention"}
                or not _identifier(row["question_id"])
                or row["question_id"] not in context.question_ids
                or row["question_id"] in observed
                or type(row["eligible_for_endpoint"]) is not bool
                or row["eligible_for_endpoint"] != (row["question_id"] in context.eligible_ids)):
            raise ValueError("EVALUATOR_RECONCILIATION_INVALID_OR_DUPLICATE_RECORD")
        indicator = row["false_abstention"]
        if ((row["eligible_for_endpoint"] and
                (type(indicator) is not int or indicator not in (0, 1)))
                or (not row["eligible_for_endpoint"] and indicator is not None)):
            raise ValueError("EVALUATOR_RECONCILIATION_INVALID_ENDPOINT_INDICATOR")
        observed[row["question_id"]] = row
    if set(observed) != set(context.question_ids):
        raise ValueError("EVALUATOR_RECONCILIATION_RECORD_IDS_MISMATCH")
    if records_hash(rows) != context.expected_records_sha256:
        raise ValueError("EVALUATOR_RECONCILIATION_OWNER_RECORD_PROJECTION_MISMATCH")
    counts, metrics = receipt["counts"], receipt["metrics"]
    numerator = sum(observed[q]["false_abstention"] for q in context.eligible_ids)
    denominator = len(context.eligible_ids)
    if (type(counts) is not dict or set(counts) != {"N_found", "false_abstentions"}
            or type(counts["N_found"]) is not int or counts["N_found"] != denominator
            or type(counts["false_abstentions"]) is not int
            or counts["false_abstentions"] != numerator
            or type(metrics) is not dict or set(metrics) != {"false_abstention_rate"}):
        raise ValueError("EVALUATOR_RECONCILIATION_NUMERATOR_DENOMINATOR_MISMATCH")
    metric = metrics["false_abstention_rate"]
    if (type(metric) not in (int, float) or not math.isfinite(metric)
            or not 0 <= metric <= 1 or metric != numerator / denominator):
        raise ValueError("EVALUATOR_RECONCILIATION_METRIC_MISMATCH")
    return tuple(observed[q] for q in context.question_ids)


def _decode(raw_bytes):
    def unique_object(pairs):
        obj = {}
        for name, value in pairs:
            if name in obj:
                raise ValueError("EVALUATOR_RECONCILIATION_DUPLICATE_JSON_FIELD")
            obj[name] = value
        return obj

    def reject_constant(value):
        raise ValueError("EVALUATOR_RECONCILIATION_NONFINITE_JSON_NUMBER:" + value)

    return json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=reject_constant)


@dataclass(frozen=True)
class ValidatedEvaluation:
    """Immutable canonical receipt; accessors expose independent copies."""
    receipt_json: str
    context: EvaluationContext

    def __post_init__(self):
        if type(self.receipt_json) is not str:
            raise ValueError("EVALUATOR_RECONCILIATION_IMMUTABLE_RECEIPT_REQUIRED")
        decoded = _decode(self.receipt_json.encode("utf-8"))
        _checked(decoded, self.context)
        if canonical(decoded) != self.receipt_json:
            raise ValueError("EVALUATOR_RECONCILIATION_NONCANONICAL_RECEIPT")

    @classmethod
    def validate(cls, receipt, context):
        _checked(receipt, context)
        return cls(canonical(receipt), context)

    def records(self):
        return _checked(_decode(self.receipt_json.encode("utf-8")), self.context)

    def indicators(self):
        return {row["question_id"]: row["false_abstention"] for row in self.records()
                if row["eligible_for_endpoint"]}


def ingest_owner_receipt(raw_bytes, *, receipt_sha256, context):
    """Hash-bound owner handoff; old aggregate-only receipts remain insufficient."""
    if (type(raw_bytes) is not bytes or not _sha(receipt_sha256)
            or hashlib.sha256(raw_bytes).hexdigest() != receipt_sha256):
        raise ValueError("EVALUATOR_RECONCILIATION_OWNER_HANDOFF_HASH_MISMATCH")
    return ValidatedEvaluation.validate(_decode(raw_bytes), context)


def validate(receipt, context):
    return ValidatedEvaluation.validate(receipt, context)


ingest = ingest_owner_receipt


@dataclass(frozen=True)
class PairedEvaluation:
    """Aligned question-level vectors, with no estimator or C1 calculation."""
    first: ValidatedEvaluation
    second: ValidatedEvaluation

    def __post_init__(self):
        if type(self.first) is not ValidatedEvaluation or type(self.second) is not ValidatedEvaluation:
            raise ValueError("EVALUATOR_RECONCILIATION_VALIDATED_PAIR_REQUIRED")
        a, b = self.first.context, self.second.context
        keys = ("benchmark", "release", "split", "task", "question_ids", "eligible_ids", "replicate")
        if (any(getattr(a, k) != getattr(b, k) for k in keys)
                or dict(a.owner_identity) != dict(b.owner_identity) or a.arm == b.arm):
            raise ValueError("EVALUATOR_RECONCILIATION_PAIR_ALIGNMENT_MISMATCH")
        self.first.records()
        self.second.records()

    @property
    def question_ids(self):
        return self.first.context.eligible_ids

    def vectors(self):
        a, b = self.first.indicators(), self.second.indicators()
        return tuple(a[q] for q in self.question_ids), tuple(b[q] for q in self.question_ids)


def align_paired(first, second):
    return PairedEvaluation(first, second)
