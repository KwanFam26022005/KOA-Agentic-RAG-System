"""Full offline success is a source-bound precondition for live qualification.

This module validates local evidence only. It never constructs a provider client
and does not grant live-call permission or scientific authorization.
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path

from .experiment import ConfigurationError, build_source_identity
from .runner_config import digest
from .runtime_contracts import E1_VERSION, VERIFIER_MODEL_E1_VERSION, LEGACY_VERSION, explicit_backend


SCHEMA_VERSION = "phase4.offline-readiness.v1"
CORRECTNESS_SCHEMA_VERSION = "m2.correctness-offline-readiness.v1"


def _correctness_binding(contracts, backend_config, contract_version):
    from .post_qualification import correctness_runtime_binding, runtime_correctness_contract
    from .answer_correctness import contract, FEEDBACK_VERSION
    hashes = correctness_runtime_binding(contracts)
    if any(c.contract_version != contract_version or c.to_dict()["backend_config"] != backend_config.to_dict()
           for c in contracts.values()):
        raise ConfigurationError("OFFLINE_CORRECTNESS_RUNTIME_MISMATCH")
    return {"runtime_contract_hashes": hashes, "question_correctness_contract": runtime_correctness_contract(contracts),
            "revision_feedback_version": FEEDBACK_VERSION}


def test_file_hashes(workspace):
    root = Path(workspace).resolve()
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / "tests").rglob("*.py"))}


def _read_pinned(root, pin):
    if type(pin) is not dict or set(pin) != {"path", "sha256", "bytes"}:
        raise ConfigurationError("OFFLINE_GATE_INVALID_ARTIFACT_PIN")
    path = (root / pin["path"]).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ConfigurationError("OFFLINE_GATE_ARTIFACT_OUTSIDE_WORKSPACE")
    data = path.read_bytes()
    if len(data) != pin["bytes"] or hashlib.sha256(data).hexdigest() != pin["sha256"]:
        raise ConfigurationError("OFFLINE_GATE_ARTIFACT_DRIFT")
    return json.loads(data)


def validate_offline_results(report, *, workspace, expected_source):
    modules = sorted(p.stem for p in (Path(workspace) / "tests").glob("test_*.py"))
    suite = report.get("suite", {})
    if (report.get("status") != "PASS" or report.get("source") != expected_source
            or report.get("modules") != modules or not modules
            or any(report.get(key) != "PASS" for key in ("AST", "strict_schemas", "git_diff_check"))
            or any(type(suite.get(key)) is not int for key in ("tests", "failures", "errors", "skipped"))
            or suite["tests"] <= 0 or suite["failures"] != 0 or suite["errors"] != 0
            or not 0 <= suite["skipped"] < suite["tests"]
            or report.get("test_file_hashes") != test_file_hashes(workspace)):
        raise ConfigurationError("FULL_OFFLINE_READINESS_GATE_REQUIRED")
    return report


def offline_readiness_receipt(*, workspace, report_pin, source_hash, backend_config,
                              contract_version, completed_at_utc, runtime_contracts=None):
    root = Path(workspace).resolve(strict=True)
    report = _read_pinned(root, report_pin)
    validate_offline_results(report, workspace=root, expected_source=source_hash)
    current = runtime_contracts is not None
    binding = _correctness_binding(runtime_contracts, backend_config, contract_version) if current else {}
    if not current and contract_version not in {E1_VERSION, VERIFIER_MODEL_E1_VERSION, LEGACY_VERSION}:
        raise ConfigurationError("UNKNOWN_RUNTIME_CONTRACT_VERSION")
    return {"schema_version": CORRECTNESS_SCHEMA_VERSION if current else SCHEMA_VERSION, "status": "PASS", "source_hash": source_hash,
        "runtime_contract_version": contract_version, "backend_config": backend_config.to_dict(),
        "backend_config_hash": digest(backend_config.to_dict()), "report_pin": report_pin,
        "test_file_hashes": report["test_file_hashes"], "completed_at_utc": completed_at_utc,
        "provider_calls": 0, "authorizes_live_calls": False, **binding}


def require_offline_readiness(workspace, receipt_path, *, source_freeze_path, backend_config, runtime_contracts=None):
    """PASS report -> matching source freeze -> live harness may be entered.

    A missing, stale, partial or drifted gate fails before provider construction.
    A later source/test change invalidates the receipt even if counts stay green.
    """
    try:
        root = Path(workspace).resolve(strict=True)
        path = Path(receipt_path).resolve(strict=True)
        freeze_path = Path(source_freeze_path).resolve(strict=True)
        if not path.is_relative_to(root) or not freeze_path.is_relative_to(root):
            raise ConfigurationError("OFFLINE_GATE_OUTSIDE_WORKSPACE")
        raw = path.read_bytes()
        gate = json.loads(raw)
        freeze = json.loads(freeze_path.read_bytes())
        fields = {"schema_version", "status", "source_hash", "runtime_contract_version",
            "backend_config", "backend_config_hash", "report_pin", "test_file_hashes",
            "completed_at_utc", "provider_calls", "authorizes_live_calls"}
        current = type(gate) is dict and gate.get("schema_version") == CORRECTNESS_SCHEMA_VERSION
        if current:
            from .runtime_contracts import current_e1_contract
            contracts = runtime_contracts if runtime_contracts is not None else {
                a: current_e1_contract(a, backend_config=backend_config)
                for a in ("METHOD_FULL_DVOGEC", "MATCHED_GENERIC_PRESTATE")}
            binding = _correctness_binding(contracts, backend_config, gate.get("runtime_contract_version"))
            fields.update(binding)
            if any(gate.get(k) != v or freeze.get(k) != v for k,v in binding.items()):
                raise ConfigurationError("OFFLINE_CORRECTNESS_BINDINGS_REQUIRED")
        if type(gate) is not dict or set(gate) != fields:
            raise ConfigurationError("OFFLINE_READINESS_GATE_REQUIRED")
        source = build_source_identity(root).source_hash
        if (gate["schema_version"] != (CORRECTNESS_SCHEMA_VERSION if current else SCHEMA_VERSION) or gate["status"] != "PASS"
                or gate["source_hash"] != source or freeze.get("source_hash") != source
                or (not current and gate["runtime_contract_version"] not in {E1_VERSION, VERIFIER_MODEL_E1_VERSION, LEGACY_VERSION})
                or freeze.get("runtime_contract_version") != gate["runtime_contract_version"]
                or gate["backend_config_hash"] != digest(backend_config.to_dict())
                or freeze.get("backend_config_hash") != gate["backend_config_hash"]
                or explicit_backend(gate["backend_config"]) != backend_config
                or freeze.get("offline_readiness_sha256") != hashlib.sha256(raw).hexdigest()
                or gate["provider_calls"] != 0 or gate["authorizes_live_calls"] is not False):
            raise ConfigurationError("OFFLINE_GATE_SOURCE_RUNTIME_OR_FREEZE_MISMATCH")
        finished = datetime.fromisoformat(gate["completed_at_utc"])
        frozen = datetime.fromisoformat(freeze["timestamp"])
        if finished.tzinfo is None or frozen.tzinfo is None or frozen < finished:
            raise ConfigurationError("OFFLINE_PASS_MUST_PRECEDE_SOURCE_FREEZE")
        report = _read_pinned(root, gate["report_pin"])
        validate_offline_results(report, workspace=root, expected_source=source)
        if gate["test_file_hashes"] != report["test_file_hashes"]:
            raise ConfigurationError("OFFLINE_GATE_TEST_INVENTORY_MISMATCH")
        return gate
    except ConfigurationError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ConfigurationError("OFFLINE_READINESS_GATE_REQUIRED") from exc
