"""Safe execution evidence; no credentials, response bodies or evaluator input."""
import hashlib
import importlib.metadata
import re
from urllib.parse import urlsplit, urlunsplit

from .experiment import ConfigurationError
from .runner_config import canonical, digest


EXECUTION_VERSIONS = {"openai": "3.15.0", "httpx2": "2.13.0", "httpcore2": "2.13.0"}
TIMEOUT_SCOPE = "HTTPX_TRANSPORT_PHASE_CONNECT_READ_WRITE_POOL_REQUEST_OVERRIDE"


def client_request_headers(identity=None):
    """Opaque physical-request correlation, not idempotency or billing evidence."""
    if identity is None:
        from uuid import uuid4
        identity=uuid4().hex
    if type(identity) is not str or not identity:
        raise ValueError('PHYSICAL_REQUEST_IDENTITY_REQUIRED')
    return {'X-Client-Request-Id':'koa-'+hashlib.sha256(identity.encode('utf-8')).hexdigest()}


def execution_environment():
    versions = {}
    for name in EXECUTION_VERSIONS:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    projection = {"schema_version": "phase4.execution-environment.v1", "versions": versions}
    return {**projection, "sha256": digest(projection)}


def validate_execution_environment(qualified):
    """Authorization never falls back to an unbound historical environment."""
    if type(qualified) is not dict or set(qualified) != {"schema_version", "versions", "sha256"}:
        raise ConfigurationError("EXECUTION_ENVIRONMENT_UNBOUND_REQUALIFICATION_REQUIRED")
    current = execution_environment()
    if current["versions"] != EXECUTION_VERSIONS or qualified != current:
        raise ConfigurationError("EXECUTION_ENVIRONMENT_DRIFT_REQUALIFICATION_REQUIRED")
    return current


def request_metadata(request, kwargs):
    """Hash the actual SDK input and complete safe SDK argument projection.

    UTF-8 canonical JSON is specified explicitly; hashes are not wire-byte hashes.
    The prompt itself is fingerprinted without persisting its contents.
    """
    serialized = canonical(kwargs)
    input_text = kwargs["input"]
    payload = request.input_payload
    evidence = payload.get("evidence", ())
    claims = payload.get("claims", ())
    answer = payload.get("answer", {})
    answer_text = answer.get("text", "") if isinstance(answer, dict) else ""
    return {"serialization": "CANONICAL_JSON_SORTED_UTF8_V1",
        "request_payload_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        "request_payload_bytes": len(serialized.encode("utf-8")),
        "request_payload_chars": len(serialized),
        "request_input_sha256": hashlib.sha256(input_text.encode("utf-8")).hexdigest(),
        "request_input_bytes": len(input_text.encode("utf-8")),
        "request_input_chars": len(input_text),
        "input_projection_sha256": digest(dict(payload)),
        "evidence_count": len(evidence) if isinstance(evidence, (list, tuple)) else None,
        "claim_count": len(claims) if isinstance(claims, (list, tuple)) else None,
        "answer_chars": len(answer_text) if isinstance(answer_text, str) else None}


def safe_redirect_location(value):
    """No query, fragment, userinfo or control characters are persisted."""
    if type(value) is not str or len(value) > 2048 or any(ord(c) < 32 for c in value):
        return None
    try:
        url = urlsplit(value)
        if url.username is not None or url.password is not None:
            return None
        if url.scheme and url.scheme.lower() not in {"http", "https"}:
            return None
        return urlunsplit((url.scheme, url.netloc, url.path, "", "")) or None
    except ValueError:
        return None


def failure_provenance(exc, *, code, retryable, latency_ms=None, logical_attempt=1):
    """Inspect classes/causes only. Never serialize exception text or headers."""
    phase_names = {"ConnectTimeout": "connect", "ReadTimeout": "read",
                   "WriteTimeout": "write", "PoolTimeout": "pool",
                   "ConnectError": "connect", "ReadError": "read", "WriteError": "write"}
    chain, seen = [], set()
    cause = exc
    while cause is not None and id(cause) not in seen and len(chain) < 8:
        seen.add(id(cause))
        chain.append(cause)
        cause = cause.__cause__
    transport = next((e for e in chain if type(e).__name__ in phase_names
        or type(e).__module__.split(".")[0] in {"httpx2", "httpcore2"}), None)
    phase = next((phase_names[type(e).__name__] for e in chain
                  if type(e).__name__ in phase_names), "unknown")
    response = getattr(exc, "response", None)
    status = getattr(exc, "status_code", getattr(response, "status_code", None))
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    request_id = getattr(exc, "request_id", None)
    if request_id is None and response is not None:
        request_id = response.headers.get("x-request-id")
    if type(request_id) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", request_id) is None:
        request_id = None
    result = {"normalized_code": code, "sdk_exception_class": type(exc).__name__,
        "exception_cause_classes": [type(e).__name__ for e in chain[1:]],
        "transport_exception_class": None if transport is None else type(transport).__name__,
        "transport_phase": phase, "http_status": status, "provider_request_id": request_id,
        "retryable": retryable, "logical_attempt": logical_attempt, "latency_ms": latency_ms,
        "usage_availability": "UNKNOWN"}
    if code == "provider_redirect_rejected":
        result.update(redirect_status=status,
            redirect_location=safe_redirect_location(response.headers.get("location"))
                if response is not None else None,
            automatic_redirects=False, redirect_resend_performed=False)
    return result
