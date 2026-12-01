"""Explicit retrieval envelopes; current construction never rewrites history."""
from dataclasses import dataclass
import hashlib
import json

from .experiment import ConfigurationError

LEGACY_QUERY_VERSION = "medcpt.query-envelope.v1"
CURRENT_QUERY_VERSION = "medcpt.query-envelope.v2"
HISTORICAL_RETRIEVAL_HASHES = {
    "8ad28c825e423a92c3bd03fd17e92ba46e30cbedee12628adfcd189c38f18e6c": 64,
    "69aae85ee5cb6287fec2131bb0f2f89a58fc0df01d87964123e6a30234a6d4f5": 128,
}


@dataclass(frozen=True)
class QueryEnvelope:
    contract_version: str
    initial_query_max_tokens: int
    corrective_query_max_tokens: int
    truncation: bool
    special_tokens_included: bool

    def __post_init__(self):
        if (type(self.initial_query_max_tokens) is not int
                or type(self.corrective_query_max_tokens) is not int
                or self.truncation is not False or self.special_tokens_included is not True):
            raise ConfigurationError("INVALID_EXPLICIT_QUERY_ENVELOPE")
        # These are permanent version meanings, not mutable construction defaults.
        if self.contract_version == LEGACY_QUERY_VERSION:
            valid = (self.initial_query_max_tokens == self.corrective_query_max_tokens
                     and self.initial_query_max_tokens in (64, 128))
        elif self.contract_version == CURRENT_QUERY_VERSION:
            valid = (self.initial_query_max_tokens, self.corrective_query_max_tokens) == (128, 256)
        else:
            raise ConfigurationError("UNKNOWN_QUERY_ENVELOPE_VERSION")
        if not valid:
            raise ConfigurationError("QUERY_ENVELOPE_VERSION_VALUES_MISMATCH")

    def to_dict(self):
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != set(cls.__dataclass_fields__):
            raise ConfigurationError("EXPLICIT_QUERY_ENVELOPE_VALUES_REQUIRED")
        return cls(**value)


def current_query_envelope():
    return QueryEnvelope(CURRENT_QUERY_VERSION, 128, 256, False, True)


def historical_query_envelope(token_limit):
    """Explicit test/replay construction; this does not authorize a current run."""
    return QueryEnvelope(LEGACY_QUERY_VERSION, token_limit, token_limit, False, True)


def query_envelope_from_retrieval(config):
    """Old format adapts only exact proven hashes; no missing value is guessed."""
    if type(config) is not dict:
        raise ConfigurationError("EXPLICIT_RETRIEVAL_CONFIG_REQUIRED")
    if "query_envelope" in config:
        envelope = QueryEnvelope.from_dict(config["query_envelope"])
    else:
        raw = json.dumps(config, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
        proven = HISTORICAL_RETRIEVAL_HASHES.get(hashlib.sha256(raw).hexdigest())
        if proven is None:
            raise ConfigurationError("HISTORICAL_QUERY_ENVELOPE_NOT_PROVABLE")
        envelope = historical_query_envelope(proven)
    try:
        capacity = config["models"]["query"]["effective_max_tokens"]
    except (KeyError, TypeError) as exc:
        raise ConfigurationError("EXPLICIT_MEDCPT_QUERY_CAPACITY_REQUIRED") from exc
    if type(capacity) is not int or capacity != envelope.corrective_query_max_tokens:
        raise ConfigurationError("QUERY_ENCODER_ENVELOPE_MISMATCH")
    return envelope


QUALIFICATION_SCHEMA = "medcpt.retrieval-qualification.v2"
IMPACT_PATHS = frozenset({"FULL_TYPICAL", "GENERIC_TYPICAL", "GENERIC_HIGH_GAP",
                          "FULL_MIXED_SOURCE", "GENERIC_MIXED_SOURCE"})


def validate_retrieval_qualification_identity(receipt, *, expected_source, contracts, historical=False):
    """Current authorization requires equal, explicit, source-bound capacities."""
    from .runner_config import current_retrieval_contract
    from .runtime_contracts import E1_VERSION, QUERY_256_E1_VERSION
    from .post_qualification import RETRIEVAL_MAPPING_SCHEMA, validate_retrieval_mapping_identity
    from .qualification_admission_v2 import RETRIEVAL_MAPPING_SCHEMA as V2_MAPPING_SCHEMA
    from .qualification_admission_v2 import CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA
    if not historical and receipt.get("schema_version") == CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA:
        from .qualification_admission_v2 import validate_correctness_retrieval_mapping_identity
        return validate_correctness_retrieval_mapping_identity(receipt,
            expected_source=expected_source, contracts=contracts)
    if not historical and receipt.get("schema_version") == V2_MAPPING_SCHEMA:
        from .qualification_admission_v2 import validate_retrieval_mapping_identity as validate_v2_mapping_identity
        return validate_v2_mapping_identity(receipt, expected_source=expected_source, contracts=contracts)
    if not historical and receipt.get("schema_version") == RETRIEVAL_MAPPING_SCHEMA:
        return validate_retrieval_mapping_identity(receipt, expected_source=expected_source, contracts=contracts)
    fields = {"schema_version", "status", "source", "retrieval_contract",
        "runtime_contract_hashes", "arm_query_envelopes", "offline_results_pin",
        "live_results_pin", "unchanged_coverage_pin"}
    arms = {"METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE"}
    if (type(receipt) is not dict or set(receipt) != fields
            or receipt["schema_version"] != QUALIFICATION_SCHEMA or receipt["status"] != "PASS"
            or receipt["source"] != expected_source or set(contracts) != arms
            or any(c.contract_version != (QUERY_256_E1_VERSION if historical else E1_VERSION) for c in contracts.values())
            or receipt["retrieval_contract"] != current_retrieval_contract()
            or receipt["runtime_contract_hashes"] != {a: c.fingerprint for a,c in contracts.items()}
            or receipt["arm_query_envelopes"] != {a: current_query_envelope().to_dict() for a in arms}):
        raise ConfigurationError("CURRENT_RETRIEVAL_QUALIFICATION_IDENTITY_MISMATCH")
    return receipt


def validate_retrieval_qualification_artifact(path, expected_hash, *, workspace,
                                             expected_source, contracts, historical=False):
    """Validate pinned offline and live impact evidence; old coverage stays old.

    Native source-bound role and endpoint authorization is still required by
    the caller. Historical envelope/downstream evidence covers only explicitly
    unchanged contracts, never the changed retrieval path or current roles.
    """
    from pathlib import Path
    from .offline_readiness import _read_pinned
    from .runtime_contracts import FrozenRuntimeContract
    root = Path(workspace).resolve(strict=True)
    target = Path(path).resolve(strict=True)
    if not target.is_relative_to(root):
        raise ConfigurationError("RETRIEVAL_QUALIFICATION_OUTSIDE_WORKSPACE")
    raw = target.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ConfigurationError("RETRIEVAL_QUALIFICATION_ARTIFACT_DRIFT")
    receipt = validate_retrieval_qualification_identity(json.loads(raw),
        expected_source=expected_source, contracts=contracts, historical=historical)
    from .post_qualification import RETRIEVAL_MAPPING_SCHEMA, validate_retrieval_mapping_artifact
    from .qualification_admission_v2 import RETRIEVAL_MAPPING_SCHEMA as V2_MAPPING_SCHEMA
    from .qualification_admission_v2 import CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA
    if receipt["schema_version"] == CORRECTNESS_RETRIEVAL_MAPPING_SCHEMA:
        from .qualification_admission_v2 import validate_correctness_retrieval_mapping_artifact
        return validate_correctness_retrieval_mapping_artifact(receipt, workspace=root,
            expected_source=expected_source, contracts=contracts)
    if receipt["schema_version"] == V2_MAPPING_SCHEMA:
        from .qualification_admission_v2 import validate_retrieval_mapping_artifact as validate_v2_mapping_artifact
        return validate_v2_mapping_artifact(receipt, workspace=root,
            expected_source=expected_source, contracts=contracts)
    if receipt["schema_version"] == RETRIEVAL_MAPPING_SCHEMA:
        return validate_retrieval_mapping_artifact(receipt, workspace=root,
            expected_source=expected_source, contracts=contracts)
    offline = _read_pinned(root, receipt["offline_results_pin"])
    checks = ("backward_tokenization", "backward_embeddings", "backward_top8",
              "new_envelope", "overflow_before_forward", "corrective_paths",
              "O_blind", "source_policy_symmetry", "one_correction", "common_downstream")
    if (offline.get("status") != "PASS" or offline.get("source") != expected_source
            or offline.get("retrieval_contract") != receipt["retrieval_contract"]
            or offline.get("backward_queries") != 29 or offline.get("shared_64_128_queries") != 27
            or offline.get("equivalence_tolerance") != "BYTE_IDENTICAL"
            or any(offline.get(k) != "PASS" for k in checks)):
        raise ConfigurationError("RETRIEVAL_OFFLINE_QUALIFICATION_REQUIRED")
    live = _read_pinned(root, receipt["live_results_pin"])
    paths = live.get("paths", [])
    if (live.get("status") != "PASS" or live.get("source") != expected_source
            or live.get("runtime_contract_hashes") != receipt["runtime_contract_hashes"]
            or len(paths) != len(IMPACT_PATHS) or {p.get("path_id") for p in paths} != IMPACT_PATHS
            or any(p.get("status") != "PASS" or p.get("corrective_retrieval_count") != 1
                   or p.get("O_blind") != "PASS" or p.get("source_policy_symmetry") != "PASS"
                   for p in paths)):
        raise ConfigurationError("CURRENT_RETRIEVAL_LIVE_IMPACT_QUALIFICATION_REQUIRED")
    for p in paths:
        call = _read_pinned(root, p["call_pin"])
        audit = call.get("provider_audit_record") or {}
        telemetry = call.get("completeness_telemetry") or {}
        refs = call.get("reference_integrity") or {}
        if (call.get("status") != "PASS" or call.get("source_identity") != expected_source
                or call.get("HTTP_attempts") != 1 or call.get("HTTP_status") != 200
                or audit.get("schema_valid") is not True or telemetry.get("response_status") != "completed"
                or refs.get("membership_result") != "PASS"):
            raise ConfigurationError("RETRIEVAL_LIVE_CALL_NOT_USABLE")
    coverage = _read_pinned(root, receipt["unchanged_coverage_pin"])
    if (coverage.get("classification") != "UNAFFECTED_HISTORICAL_COVERAGE_NOT_CURRENT_ROLE_AUTHORIZATION"
            or coverage.get("source") == expected_source):
        raise ConfigurationError("HISTORICAL_COVERAGE_SCOPE_MISMATCH")
    frozen = _read_pinned(root, coverage["freeze_pin"])
    envelope = _read_pinned(root, coverage["envelope_pin"])
    chain = _read_pinned(root, coverage["chain_pin"])
    if (frozen.get("source_hash") != coverage.get("source")
            or envelope.get("status") != "PASS" or envelope.get("calls") != 22
            or chain.get("status") != "PASS" or len(chain.get("scenarios", [])) != 3
            or any(row.get("status") != "PASS" for row in chain["scenarios"])):
        raise ConfigurationError("UNAFFECTED_COVERAGE_PROOF_REQUIRED")
    for arm, current in contracts.items():
        old = FrozenRuntimeContract.from_dict(frozen["current_runtime_contracts"][arm])
        if old.fingerprint != frozen["current_runtime_contract_hashes"][arm]:
            raise ConfigurationError("HISTORICAL_COVERAGE_CONTRACT_DRIFT")
        before, after = old.to_dict(), current.to_dict()
        before.pop("contract_version"); after.pop("contract_version")
        after["boundary_contracts"].pop("retrieval_contract")
        if before != after:
            raise ConfigurationError("IMPACT_MAPPING_CHANGED_AN_UNQUALIFIED_ROLE_CONTRACT")
    return receipt
