"""Provider alias evidence, not a fabricated immutable model revision.

Receipts are researcher-reviewed local artifacts pinned by SHA-256 in config.
This boundary does not authorize calls or read credentials. No evaluator input.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .experiment import ConfigurationError
from .runner_config import canonical, digest


RUNTIME_QUALIFICATION_MANIFEST_SCHEMA = "r7.runtime-qualification-manifest.v1"
VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA = "r7.runtime-qualification-manifest.v2"
ENDPOINT_QUALIFICATION_BINDING_SCHEMA = "r7.endpoint-qualification-binding.v1"
_PUBLIC_ROLE_NAMES = {"decomposer": "claim_decomposer"}


ALIAS_POLICY = {
    "version": "r6.provider-alias.v1", "provider": "openai",
    "requested_model_alias": "gpt-5.6-luna",
    "immutable_revision": None, "immutable_revision_status": "UNRESOLVED_PROVIDER_ALIAS",
    "transport": "OpenAIResponsesTransport",
    "identity_drift": "INVALIDATE_MATCHED_CAMPAIGN_AND_FAIL_CLOSED",
    "missing_metadata": "RECORD_NULL_NEVER_INVENT",
    "capture": ["provider", "requested_model_alias", "request_timestamp", "sdk_version",
                "returned_model", "system_fingerprint", "role", "operation", "prompt_hash",
                "schema_hash", "actual_settings", "usage", "latency_ms", "status"],
}


def alias_policy():
    return json.loads(canonical(ALIAS_POLICY))


def provider_audit_capture(native_request_bytes, wire_response_bytes, *, binding):
    """Executor-owned integrity evidence, never provider-produced telemetry.

    Applicability follows SharedLLMBackend's operation/schema registry rule,
    not the fields present in a response. Native request bytes are already
    pinned by the durable INTENT; response bytes are the original HTTP capture.
    """
    from .reference_integrity import ReferenceRegistry, has_reference_fields
    operations = {"planner": "planner", "pre_verifier": "pre_verifier",
        "matched_generic_prestate": "pre_verifier", "generate": "generator",
        "revise": "generator", "claim_decomposer": "claim_decomposer",
        "post_verifier_pairs": "post_verifier", "post_verifier_primitives": "post_verifier",
        "post_verifier_diagnosis": "post_verifier", "post_verifier_remedies": "post_verifier"}
    try:
        if type(native_request_bytes) is not bytes or type(wire_response_bytes) is not bytes:
            raise ValueError()
        request, response = json.loads(native_request_bytes), json.loads(wire_response_bytes)
        if (operations.get(request["operation"]) != request["role"]
                or request["operation"] != binding["operation"] or request["role"] != binding["role"]
                or hashlib.sha256(native_request_bytes).hexdigest() != binding["native_request_sha256"]
                or response["id"] != binding["provider_response_id"]):
            raise ValueError()
        text = "".join(c["text"] for item in response["output"] if item["type"] == "message"
            for c in item["content"] if c["type"] == "output_text")
        output = json.loads(text)
        applicable = has_reference_fields(request["schema"]) or request["operation"] == "post_verifier_pairs"
        registry = ReferenceRegistry.from_payload(request["request_id"], request["input_payload"]) if applicable else None
        if registry is not None and registry.constrain(request["schema"]) != request["schema"]:
            raise ValueError()
        return {"schema_version": "m2.local-provider-capture-integrity.v1",
            "producer": "LOCAL_EXECUTOR_NOT_PROVIDER", "physical_binding": dict(binding),
            "native_request_sha256": hashlib.sha256(native_request_bytes).hexdigest(),
            "wire_response_sha256": hashlib.sha256(wire_response_bytes).hexdigest(),
            "output_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "reference_telemetry_applicability": "REQUIRED" if applicable else "NOT_APPLICABLE",
            "applicability_rule": "SharedLLMBackend.complete: registered schema fields OR post_verifier_pairs",
            "expected_registry": None if registry is None else registry.binding(),
            "expected_reference_integrity": None if registry is None else registry.inspect(output, request["role"])}
    except (KeyError, TypeError, ValueError):
        raise ConfigurationError("PROVIDER_AUDIT_LOCAL_CAPTURE_BINDING_REQUIRED") from None


def correlate_provider_audit(records, original_audit, *, binding, expected_binding,
        native_request_bytes=None, wire_response_bytes=None, expected_transport="OPENAI_LIVE"):
    """Resolve one physical call without trusting a backend-local request ID.

    The coordinator supplies the immutable slot/request/SDK-response binding
    captured for that call, independently of the mutable role-stage snapshot.
    This selects an existing native record; it never repairs its telemetry.
    """
    fields = {"source", "case_id", "operation", "role", "slot_id",
              "native_request_sha256", "provider_response_id"}
    if (expected_transport not in {"OPENAI_LIVE", "INJECTED_CLIENT"}
            or (expected_transport == "INJECTED_CLIENT" and native_request_bytes is None)
            or type(binding) is not dict or type(expected_binding) is not dict
            or set(binding) != fields or binding != expected_binding
            or any(type(v) is not str or not v for v in binding.values())
            or len(binding["source"]) != 64 or len(binding["native_request_sha256"]) != 64
            or type(original_audit) is not dict
            or original_audit.get("transport") != expected_transport
            or original_audit.get("operation") != binding["operation"]
            or original_audit.get("role") != binding["role"]
            or not original_audit.get("provider_request_id")):
        raise ConfigurationError("PROVIDER_AUDIT_PHYSICAL_BINDING_REQUIRED")
    keys = ("provider_request_id", "request_id", "role", "operation",
            "prompt_hash", "schema_hash", "raw_output_sha256",
            "endpoint_binding_sha256", "request_metadata")
    required = keys
    if native_request_bytes is not None or wire_response_bytes is not None:
        capture = provider_audit_capture(native_request_bytes, wire_response_bytes, binding=binding)
        request = json.loads(native_request_bytes)
        expected = {"request_id": request["request_id"], "role": request["role"],
            "operation": request["operation"], "prompt_hash": hashlib.sha256(request["prompt"].encode()).hexdigest(),
            "schema_hash": digest(request["schema"]), "reference_registry": capture["expected_registry"],
            "reference_integrity": capture["expected_reference_integrity"],
            "raw_output_sha256": capture["output_text_sha256"] if capture["expected_registry"] is not None else None}
        if (type(original_audit.get("request_metadata")) is not dict
                or type(original_audit.get("completeness_telemetry")) is not dict
                or any(original_audit.get(k) != v for k,v in expected.items())
                or original_audit.get("request_metadata", {}).get("input_projection_sha256") != digest(request["input_payload"])
                or original_audit.get("completeness_telemetry", {}).get("response_id") != binding["provider_response_id"]
                or original_audit.get("completeness_telemetry", {}).get("provider_request_id") != original_audit["provider_request_id"]):
            raise ConfigurationError("PROVIDER_AUDIT_NATIVE_CAPTURE_MISMATCH")
        if capture["reference_telemetry_applicability"] == "NOT_APPLICABLE":
            required = tuple(k for k in keys if k != "raw_output_sha256")
        # Only role-stage accounting may advance after the transport capture.
        keys = tuple(set(keys) | (set(original_audit) - {"stage_accounting"}))
    # The historical API preserves its original v10 non-null identity guard.
    if any(original_audit.get(k) is None for k in required):
        raise ConfigurationError("PROVIDER_AUDIT_ORIGINAL_IDENTITY_REQUIRED")
    matches = [r for r in records if type(r) is dict
               and r.get("transport") == original_audit["transport"]
               and all(r.get(k) == original_audit.get(k) for k in keys)]
    if len(matches) != 1 or sum(type(r) is dict and r.get("provider_request_id") == original_audit["provider_request_id"] for r in records) != 1:
        raise ConfigurationError("PROVIDER_AUDIT_CORRELATION_AMBIGUOUS_OR_MISSING")
    return json.loads(canonical(matches[0]))


class ProviderEndpointMismatch(ConfigurationError):
    def __init__(self):
        super().__init__("PROVIDER_ENDPOINT_MISMATCH")


def endpoint_identity(value):
    """Closed URL identity. Reject rather than serialize credentials/query data."""
    from urllib.parse import urlsplit
    try:
        if not isinstance(value, str) or any(c.isspace() for c in value):
            raise ValueError()
        url = urlsplit(value)
        if (url.scheme.lower() != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or "?" in value or "#" in value
                or url.path.rstrip("/") != "/v1"):
            raise ValueError()
        host = url.hostname.lower()
        if not all(c.isascii() and (c.isalnum() or c in ".-") for c in host):
            raise ValueError()
        port = url.port
        authority = host if port in (None, 443) else host + ":" + str(port)
        return {"provider": "openai", "normalized_endpoint": "https://" + authority + "/v1",
                "policy": "r6.5.qualified-endpoint.v1"}
    except Exception:
        raise ProviderEndpointMismatch() from None


def validate_endpoint_receipt(receipt, *, contract_hash, identity):
    if (not isinstance(receipt, dict) or receipt.get("status") != "PASS"
            or receipt.get("historical_provider_receipt_sha256") != contract_hash
            or receipt.get("endpoint_identity") != identity
            or receipt.get("live_calls") != 1 or receipt.get("endpoint_path_count") != 1
            or receipt.get("transport") != "OPENAI_LIVE"
            or receipt.get("response_success") is not True):
        raise ProviderEndpointMismatch()
    if endpoint_identity(identity.get("normalized_endpoint")) != identity:
        raise ProviderEndpointMismatch()


def _closed_mapping(value, fields, error):
    if type(value) is not dict or set(value) != set(fields):
        raise ConfigurationError(error)


def _hex_sha256(value, error):
    import re
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ConfigurationError(error)
    return value


def _public_role_name(runtime_role):
    return _PUBLIC_ROLE_NAMES.get(runtime_role, runtime_role)


def _resolve_child_artifact(parent_path, relative_value):
    if type(relative_value) is not str or not relative_value:
        raise ConfigurationError("invalid qualification child path")
    relative = Path(relative_value)
    if relative.is_absolute() or ".." in relative.parts or relative.name != relative_value:
        raise ConfigurationError("invalid qualification child path")
    root = Path(parent_path).resolve().parent
    try:
        child = (root / relative).resolve(strict=True)
    except (OSError, RuntimeError):
        raise ConfigurationError("qualification child receipt missing") from None
    if not child.is_file() or not child.is_relative_to(root):
        raise ConfigurationError("qualification child path escapes artifact directory")
    return child


def validate_endpoint_artifact(path, expected_hash, *, contract_hash, identity):
    """Validate a legacy endpoint receipt or a binding to immutable evidence."""
    artifact = load_qualification(path, expected_hash)
    if artifact.get("schema_version") != ENDPOINT_QUALIFICATION_BINDING_SCHEMA:
        validate_endpoint_receipt(artifact, contract_hash=contract_hash, identity=identity)
        return artifact
    _closed_mapping(artifact, {"schema_version", "status", "runtime_qualification_sha256",
        "endpoint_identity", "evidence_receipt_path", "evidence_receipt_sha256",
        "evidence_contract_sha256"}, "invalid endpoint qualification binding")
    if (artifact["status"] != "PASS"
            or _hex_sha256(artifact["runtime_qualification_sha256"],
                           "invalid endpoint runtime qualification hash") != contract_hash
            or artifact["endpoint_identity"] != identity):
        raise ProviderEndpointMismatch()
    evidence_path = _resolve_child_artifact(path, artifact["evidence_receipt_path"])
    evidence_hash = _hex_sha256(artifact["evidence_receipt_sha256"],
                               "invalid endpoint evidence hash")
    evidence = load_qualification(evidence_path, evidence_hash)
    evidence_contract = _hex_sha256(artifact["evidence_contract_sha256"],
                                    "invalid endpoint evidence contract hash")
    validate_endpoint_receipt(evidence, contract_hash=evidence_contract, identity=identity)
    return artifact


def request_setting_capabilities(config, *, temperature=None, seed=None, top_p=None):
    if any(value is not None for value in (temperature, seed, top_p)):
        raise ConfigurationError("unsupported non-null temperature/seed/top_p")
    return {
        "temperature": {"configured": None, "supported": False, "applied": False},
        "seed": {"configured": None, "supported": False, "applied": False},
        "top_p": {"configured": None, "supported": False, "applied": False},
        "max_output_tokens": {"configured": config.global_output_token_limit, "supported": True},
        "reasoning_effort": {"configured": config.reasoning_effort, "supported": True},
        "response_format": {"configured": "strict_json_schema", "supported": True},
        "tools": {"configured": False, "supported": False, "applied": False},
    }


@dataclass
class CampaignIdentityGuard:
    """A frozen qualification baseline is shared by every campaign replicate.

    Identity drift permanently invalidates this instance, even if a later call
    returns the old identity. None is honest missing evidence, never an alias.
    """
    expected_model: str | None
    expected_fingerprint: str | None
    invalidated: bool = False
    expected_environment: dict | None = None

    def check_environment(self):
        from .execution_metadata import execution_environment, validate_execution_environment
        try:
            validate_execution_environment(self.expected_environment
                if self.expected_environment is not None else execution_environment())
        except ConfigurationError:
            self.invalidated = True
            raise

    def check(self, returned_model, fingerprint):
        if self.invalidated or (returned_model, fingerprint) != (self.expected_model, self.expected_fingerprint):
            self.invalidated = True
            raise ConfigurationError("PROVIDER_IDENTITY_DRIFT_CAMPAIGN_INVALID")


@dataclass
class RoleCampaignIdentityGuard:
    """Separate frozen identities only for the explicitly amended verifier."""
    guards: dict

    @property
    def invalidated(self):
        return any(guard.invalidated for guard in self.guards.values())

    def check_environment(self):
        for guard in self.guards.values():
            guard.check_environment()

    def check_for_role(self, role, returned_model, fingerprint):
        public = "decomposer" if role == "claim_decomposer" else role
        if public not in self.guards:
            raise ConfigurationError("UNQUALIFIED_PROVIDER_ROLE")
        self.guards[public].check(returned_model, fingerprint)


def _qualification_role_backend(settings, backbone, runtime_contract):
    from .runtime_contracts import VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION, explicit_backend
    if runtime_contract is not None and runtime_contract.contract_version in {VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION}:
        return explicit_backend(settings["settings"]["backend_config"])
    return backbone


def _role_guard_set(guards, role_names, runtime_contract):
    from .runtime_contracts import VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION
    if runtime_contract is not None and runtime_contract.contract_version in {VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION}:
        other = {(g.expected_model,g.expected_fingerprint) for n,g in zip(role_names,guards) if n != "post_verifier"}
        if len(other) != 1:
            raise ConfigurationError("qualification backbone identity mismatch")
        return RoleCampaignIdentityGuard(dict(zip(role_names,guards)))
    identities={(g.expected_model,g.expected_fingerprint) for g in guards}
    if len(identities)!=1:
        raise ConfigurationError("qualification child provider identity mismatch")
    return guards[0]


def role_contract_hash(settings):
    return digest(settings)


def _validate_qualification_source(receipt, source_hash):
    expected = _hex_sha256(source_hash, "invalid qualification source identity")
    if receipt.get("source_identity") != expected:
        raise ConfigurationError("provider qualification source identity mismatch")


def validate_qualification(receipt, *, roles, backend_config, contract_version=None):
    """Require actual live adapter parsing evidence for every enabled role.

    Fake/fixture receipts cannot claim qualification. The separately approved
    harness must finish before a researcher pins this receipt in DEV config.
    """
    if (type(receipt) is not dict or receipt.get("status") != "PASS"
            or receipt.get("transport") != "OPENAI_LIVE"
            or receipt.get("input_class") != "SYNTHETIC_NONCLINICAL_NONBENCHMARK"
            or type(receipt.get("live_calls")) is not int or receipt["live_calls"] < 1
            or receipt.get("alias_policy_hash") != digest(alias_policy())
            or receipt.get("backend_config_hash") != digest(backend_config.to_dict())):
        raise ConfigurationError("LIVE_PROVIDER_QUALIFICATION_REQUIRED")
    if contract_version is not None and receipt.get("runtime_contract_version") != contract_version:
        raise ConfigurationError("ROLE_QUALIFICATION_RUNTIME_VERSION_MISMATCH")
    contracts = receipt.get("contracts", {})
    for name, settings in roles.items():
        if name == "policy":
            continue
        entry = contracts.get(role_contract_hash(settings))
        if (type(entry) is not dict or entry.get("adapter_parsed") is not True
                or entry.get("schema_valid") is not True or entry.get("metadata_captured") is not True
                or entry.get("transport") != "OPENAI_LIVE"):
            raise ConfigurationError("LIVE_ROLE_QUALIFICATION_REQUIRED: " + name)
    for name in ("returned_model", "system_fingerprint"):
        value = receipt.get(name)
        if value is not None and (type(value) is not str or not value):
            raise ConfigurationError("invalid qualification identity metadata")
    from .runtime_contracts import VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION
    if contract_version in {VERIFIER_MODEL_E1_VERSION, CORRECTNESS_VERIFIER_VERSION}:
        for name, settings in roles.items():
            if name == "policy":
                continue
            revision = settings["revision"]
            expected_model = (settings["model"] if revision == "UNRESOLVED_PROVIDER_ALIAS" else revision)
            if receipt.get("returned_model") != expected_model:
                raise ConfigurationError("ROLE_QUALIFICATION_VERIFIER_IDENTITY_MISMATCH")
    from .execution_metadata import validate_execution_environment
    environment = validate_execution_environment(receipt.get("execution_environment"))
    return CampaignIdentityGuard(receipt.get("returned_model"), receipt.get("system_fingerprint"),
        expected_environment=environment)


def runtime_qualification_manifest(*, roles, backend_config, source_hash, manifest_path,
                                   role_receipts, runtime_contract=None):
    """Compose references to immutable receipts; never copy qualification evidence."""
    required = {name: settings for name, settings in roles.items() if name != "policy"}
    if runtime_contract is not None:
        from .runtime_contracts import validate_role_runtime_binding
        validate_role_runtime_binding(runtime_contract, roles=roles, backend_config=backend_config)
    if set(role_receipts) != set(required):
        raise ConfigurationError("runtime qualification role coverage mismatch")
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    bindings = []
    guards = []
    for runtime_role in sorted(required, key=_public_role_name):
        child = Path(role_receipts[runtime_role]).resolve(strict=True)
        if child.parent != root or not child.is_file():
            raise ConfigurationError("qualification child must share manifest artifact directory")
        raw = child.read_bytes()
        receipt = json.loads(raw)
        guards.append(validate_qualification(receipt, roles={runtime_role: required[runtime_role]},
            backend_config=_qualification_role_backend(required[runtime_role],backend_config,runtime_contract), contract_version=(
                runtime_contract.contract_version if runtime_contract is not None else None)))
        _validate_qualification_source(receipt, source_hash)
        bindings.append({"role": _public_role_name(runtime_role), "receipt_path": child.name,
            "receipt_sha256": hashlib.sha256(raw).hexdigest(),
            "role_contract_hash": role_contract_hash(required[runtime_role])})
    _role_guard_set(guards, sorted(required,key=_public_role_name),runtime_contract)
    result = {"schema_version": RUNTIME_QUALIFICATION_MANIFEST_SCHEMA, "status": "PASS",
        "source_identity": _hex_sha256(source_hash, "invalid qualification source identity"),
        "provider": backend_config.provider_id, "requested_model_alias": backend_config.model_id,
        "backend_config_hash": digest(backend_config.to_dict()),
        "alias_policy_hash": digest(alias_policy()), "role_bindings": bindings,
        "execution_environment": guards[0].expected_environment}
    if runtime_contract is not None:
        result.update(schema_version=VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA,
            runtime_contract=runtime_contract.to_dict(), runtime_contract_hash=runtime_contract.fingerprint)
    return result


def validate_runtime_qualification_manifest(manifest, *, manifest_path, roles,
                                            backend_config, source_hash, runtime_contract=None):
    fields = {"schema_version", "status", "source_identity", "provider",
              "requested_model_alias", "backend_config_hash", "alias_policy_hash",
              "role_bindings", "execution_environment"}
    versioned = (type(manifest) is dict and manifest.get("schema_version")
                 == VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA)
    if versioned:
        fields |= {"runtime_contract", "runtime_contract_hash"}
    _closed_mapping(manifest, fields, "invalid runtime qualification manifest")
    if versioned or runtime_contract is not None:
        if not versioned or runtime_contract is None:
            raise ConfigurationError("VERSIONED_RUNTIME_QUALIFICATION_REQUIRED")
        from .runtime_contracts import validate_runtime_contract_binding, validate_role_runtime_binding
        validate_runtime_contract_binding(manifest["runtime_contract"], runtime_contract)
        validate_role_runtime_binding(runtime_contract, roles=roles, backend_config=backend_config)
        if manifest["runtime_contract_hash"] != runtime_contract.fingerprint:
            raise ConfigurationError("RUNTIME_CONTRACT_HASH_MISMATCH")
    from .execution_metadata import validate_execution_environment
    environment = validate_execution_environment(manifest["execution_environment"])
    if (manifest["schema_version"] != (VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA
                                       if versioned else RUNTIME_QUALIFICATION_MANIFEST_SCHEMA)
            or manifest["status"] != "PASS"
            or manifest["source_identity"] != source_hash
            or manifest["provider"] != backend_config.provider_id
            or manifest["requested_model_alias"] != backend_config.model_id
            or manifest["backend_config_hash"] != digest(backend_config.to_dict())
            or manifest["alias_policy_hash"] != digest(alias_policy())):
        raise ConfigurationError("runtime qualification manifest identity mismatch")
    required = {name: settings for name, settings in roles.items() if name != "policy"}
    expected_public = {_public_role_name(name): name for name in required}
    bindings = manifest["role_bindings"]
    if type(bindings) is not list:
        raise ConfigurationError("runtime qualification bindings must be a list")
    names = []
    guards = []
    binding_fields = {"role", "receipt_path", "receipt_sha256", "role_contract_hash"}
    for binding in bindings:
        _closed_mapping(binding, binding_fields, "invalid runtime qualification role binding")
        public_name = binding["role"]
        if type(public_name) is not str or public_name not in expected_public:
            raise ConfigurationError("unknown runtime qualification role")
        names.append(public_name)
        runtime_role = expected_public[public_name]
        expected_contract = role_contract_hash(required[runtime_role])
        if (_hex_sha256(binding["role_contract_hash"], "invalid role contract hash")
                != expected_contract):
            raise ConfigurationError("runtime qualification role contract mismatch")
        child = _resolve_child_artifact(manifest_path, binding["receipt_path"])
        child_hash = _hex_sha256(binding["receipt_sha256"], "invalid child receipt hash")
        receipt = load_qualification(child, child_hash)
        guards.append(validate_qualification(receipt, roles={runtime_role: required[runtime_role]},
            backend_config=_qualification_role_backend(required[runtime_role],backend_config,runtime_contract), contract_version=(
                runtime_contract.contract_version if runtime_contract is not None else None)))
        _validate_qualification_source(receipt, source_hash)
    if len(names) != len(set(names)):
        raise ConfigurationError("duplicate runtime qualification role")
    if set(names) != set(expected_public):
        raise ConfigurationError("runtime qualification required role missing")
    guard = _role_guard_set(guards,[expected_public[name] for name in names],runtime_contract)
    if isinstance(guard,CampaignIdentityGuard):
        guard.expected_environment=environment
    return guard


def validate_qualification_artifact(path, expected_hash, *, roles, backend_config,
                                    source_hash, runtime_contract=None):
    """One authority for legacy receipts and composed runtime manifests."""
    artifact = load_qualification(path, expected_hash)
    if artifact.get("schema_version") in {RUNTIME_QUALIFICATION_MANIFEST_SCHEMA,
            VERSIONED_RUNTIME_QUALIFICATION_MANIFEST_SCHEMA}:
        return validate_runtime_qualification_manifest(artifact, manifest_path=path, roles=roles,
            backend_config=backend_config, source_hash=source_hash, runtime_contract=runtime_contract)
    if runtime_contract is not None:
        raise ConfigurationError("VERSIONED_RUNTIME_QUALIFICATION_REQUIRED")
    guard = validate_qualification(artifact, roles=roles, backend_config=backend_config)
    _validate_qualification_source(artifact, source_hash)
    return guard


def load_qualification(path: Path, expected_hash: str):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ConfigurationError("provider qualification receipt hash drift")
    return json.loads(raw)
