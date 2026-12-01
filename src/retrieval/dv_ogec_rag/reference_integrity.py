"""Exact request-local evidence identity; no lookup, alias repair or semantics."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json


FIELDS = frozenset({"evidence_ids", "citation_evidence_ids"})
VERSION = "request-scoped-evidence-registry.v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def contract():
    value = {"version": VERSION, "fields": sorted(FIELDS), "normalization": "EXACT_STRING_IDENTITY",
             "aliases": "NONE", "scope": "EXPOSED_EVIDENCE_OR_DECOMPOSER_ANSWER_CITATIONS",
             "generation_constraint": "REQUEST_ENUM_EMPTY_ARRAY_WHEN_NO_EVIDENCE",
             "validation": "ATOMIC_POST_PARSE_BEFORE_TYPED_SEMANTIC_REDUCER",
             "duplicates": "REJECT_WITHIN_REFERENCE_ARRAY", "unknown": "FAIL_NO_REPAIR_NO_RETRY"}
    return {**value, "contract_hash": digest(value)}


def has_reference_fields(schema):
    if isinstance(schema, dict):
        if FIELDS.intersection(schema.get("properties", {})):
            return True
        return any(has_reference_fields(v) for v in schema.values())
    if isinstance(schema, list):
        return any(has_reference_fields(v) for v in schema)
    return False


def projection(payload):
    # Never inspect plan, debug metadata, global corpus or previous answers.
    if "evidence" in payload:
        evidence = payload["evidence"]
        if not isinstance(evidence, (list, tuple)) or any(not isinstance(x, dict) for x in evidence):
            raise ValueError("invalid_reference_projection")
        return {"evidence": deepcopy(list(evidence))}, [x.get("evidence_id") for x in evidence]
    if isinstance(payload.get("answer"), dict) and "citation_evidence_ids" in payload["answer"]:
        ids = payload["answer"]["citation_evidence_ids"]
        if not isinstance(ids, (list, tuple)):
            raise ValueError("invalid_reference_projection")
        return {"answer_citation_evidence_ids": list(ids)}, list(ids)
    raise ValueError("missing_reference_projection")


@dataclass(frozen=True)
class ReferenceRegistry:
    logical_call_id: str
    ids: tuple
    projection_json: str

    def __post_init__(self):
        if (type(self.logical_call_id) is not str or not self.logical_call_id
                or type(self.ids) is not tuple
                or any(type(x) is not str or not x for x in self.ids)
                or self.ids != tuple(sorted(set(self.ids)))):
            raise ValueError("invalid_reference_registry_ids")
        try:
            visible = json.loads(self.projection_json)
            if canonical(visible) != self.projection_json:
                raise ValueError()
            if set(visible) == {"answer_citation_evidence_ids"}:
                ids = visible["answer_citation_evidence_ids"]
            elif set(visible) == {"evidence"}:
                _, ids = projection(visible)
            else:
                raise ValueError()
            if (any(type(x) is not str or not x for x in ids)
                    or len(set(ids)) != len(ids) or tuple(sorted(ids)) != self.ids):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError("invalid_reference_projection") from None

    @classmethod
    def from_payload(cls, logical_call_id, payload):
        visible, ids = projection(payload)
        if type(logical_call_id) is not str or not logical_call_id:
            raise ValueError("invalid_reference_call_id")
        if any(type(x) is not str or not x for x in ids) or len(set(ids)) != len(ids):
            raise ValueError("invalid_reference_registry_ids")
        return cls(logical_call_id, tuple(sorted(ids)), canonical(visible))

    @property
    def projection_hash(self):
        return hashlib.sha256(self.projection_json.encode("utf-8")).hexdigest()

    def binding(self):
        v = {"contract_hash": contract()["contract_hash"], "logical_call_id": self.logical_call_id,
             "registry_ids": list(self.ids), "evidence_projection_hash": self.projection_hash}
        return {**v, "registry_hash": digest(v)}

    def validate_binding(self, payload, binding):
        if binding != self.binding() or ReferenceRegistry.from_payload(self.logical_call_id, payload) != self:
            raise ValueError("reference_registry_binding_mismatch")

    def constrain(self, schema):
        out = deepcopy(schema)
        def walk(node):
            if isinstance(node, dict):
                for name, field in node.get("properties", {}).items():
                    if name in FIELDS:
                        if field.get("type") != "array" or field.get("items", {}).get("type") != "string":
                            raise ValueError("unsupported_reference_schema")
                        if self.ids:
                            field["items"]["enum"] = list(self.ids)
                        else:
                            field["maxItems"] = 0
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(out)
        return out

    def inspect(self, output, role):
        entries = []
        def walk(node, path=""):
            if isinstance(node, dict):
                for key, value in node.items():
                    at = path + ("." if path else "") + key
                    if key in FIELDS:
                        values = value if isinstance(value, (list, tuple)) else [value]
                        seen = set()
                        for i, raw in enumerate(values):
                            valid_type = type(raw) is str and bool(raw) and isinstance(value, (list, tuple))
                            duplicate = valid_type and raw in seen
                            if valid_type:
                                seen.add(raw)
                            valid = valid_type and raw in self.ids and not duplicate
                            entries.append({"path": at + "[" + str(i) + "]", "raw_reference": deepcopy(raw),
                                "normalized_reference": deepcopy(raw), "valid": valid,
                                "reason": None if valid else "DUPLICATE" if duplicate else "UNKNOWN" if valid_type else "MALFORMED"})
                    else:
                        walk(value, at)
            elif isinstance(node, (list, tuple)):
                for i, value in enumerate(node):
                    walk(value, path + "[" + str(i) + "]")
        walk(output)
        invalid = [v for v in entries if not v["valid"]]
        code = None
        if invalid:
            code = "evidence_reference_contract_failure"
            if role == "generator":
                code = "invalid_answer_evidence_reference"
            elif role == "claim_decomposer":
                code = "invalid_claim_evidence_reference"
            elif role == "post_verifier":
                code = "invalid_post_evidence_reference"
            if role == "pre_verifier" and invalid[0]["path"].startswith("observations["):
                code = ("preverifier_unknown_discrepancy_evidence_id" if ".discrepancies[" in invalid[0]["path"]
                        else "preverifier_unknown_evidence_id") if all(x["reason"] == "UNKNOWN" for x in invalid) else "malformed_pre_evidence_ids"
        return {**self.binding(), "role": role, "references": entries, "invalid_references": invalid,
                "membership_result": "FAIL" if invalid else "PASS", "failure_code": code,
                "silent_correction": False, "atomic_rejection": bool(invalid)}


def validate_request_binding(request):
    if has_reference_fields(dict(request.schema)):
        registry = request.reference_registry
        if type(registry) is not ReferenceRegistry:
            raise ValueError("missing_reference_registry_binding")
        registry.validate_binding(request.input_payload, registry.binding())
        if registry.constrain(dict(request.schema)) != dict(request.schema):
            raise ValueError("missing_request_scoped_reference_constraint")


def validate_serialized_projection(request):
    """The real transport must expose the same payload as the registry binds."""
    validate_request_binding(request)
    if request.reference_registry is not None:
        serialized = json.dumps(request.input_payload, sort_keys=True,
            separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        if not request.prompt.endswith("INPUT_JSON:\n" + serialized):
            raise ValueError("reference_prompt_projection_mismatch")


def safe_diagnostic(result):
    """Exception diagnostics keep structural hashes; the audit retains exact IDs."""
    invalid = result["invalid_references"][0]
    value = invalid["raw_reference"]
    encoded = canonical(value)
    return {"validation_path": invalid["path"],
        "expected_relation": "member_of_request_evidence_ids",
        "observed_structure": {"value_type": type(value).__name__,
            "value_length": len(value) if type(value) is str else None,
            "value_sha256": hashlib.sha256((value if type(value) is str else encoded).encode()).hexdigest(),
            "reference_count": len(result["references"]),
            "unknown_reference_count": len(result["invalid_references"]),
            "memory_evidence_count": len(result["registry_ids"])}}
