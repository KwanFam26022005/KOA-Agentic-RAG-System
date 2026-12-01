"""Durable execution journal; recovery never resends a provider request.

The journal is independent of datasets and evaluators. Every transition is an
immutable, verified JSON artifact. A recorded intent without a usable captured
response is ambiguous even when a process might have died before HTTP dispatch.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from time import time_ns
from typing import Any, Callable


class DurabilityError(ValueError):
    """A journal identity or persistence invariant failed closed."""


class AmbiguousExecution(DurabilityError):
    """A provider call intent exists without a provably usable response."""


def _encoded(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"),
                       ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def _hash(value: Any) -> str:
    return hashlib.sha256(_encoded(value)).hexdigest()


def _file_identity(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def _token(value: str) -> str:
    if type(value) is not str or not value:
        raise DurabilityError("nonempty logical identity required")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def atomic_create_json(path: Path, value: Any) -> dict[str, Any]:
    """Flush and verify a temporary file, then publish without replacing a file.

    A same-directory hard link gives an atomic no-overwrite publication on both
    Windows/NTFS and POSIX. Unsupported filesystems fail closed; no overwrite or
    partially-written final-file fallback is used. This is process-interruption
    protection, not a guarantee against storage-device/power-loss corruption.
    """
    path = Path(path)
    raw = _encoded(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        if temporary.read_bytes() != raw:
            raise DurabilityError("temporary artifact verification failed")
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise DurabilityError("immutable artifact already exists: " + str(path)) from exc
        if path.read_bytes() != raw:
            raise DurabilityError("published artifact verification failed")
        return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    finally:
        temporary.unlink(missing_ok=True)


def transport_response_projection(response: Any) -> dict[str, Any]:
    """Capture the production TransportResponse without modifying its contents."""
    from .runner import safe_data
    payload = safe_data(response)
    # Usability here means persistence can reconstruct the exact transport value;
    # schema/reference/semantic acceptance remains the production parser's job.
    _encoded(payload)
    status = payload.get("status") if type(payload) is dict else None
    return {"usable": status == "completed", "payload": payload}


def sdk_response_projection(response: Any) -> dict[str, Any]:
    """Capture raw output plus allowlisted SDK completeness metadata.

    SDK request/header objects, user metadata, instructions and authentication
    fields are excluded. Output text is preserved exactly before JSON parsing.
    """
    from .runner import safe_data
    def field(value, key):
        return value.get(key) if isinstance(value, dict) else getattr(value, key, None)
    def plain(value):
        if value is None or type(value) in (str, int, float, bool):
            return value
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items()
                    if key.lower() not in {"headers", "authorization", "api_key", "request_headers",
                                           "http_request", "http_response", "request", "_request_id"}}
        dump = getattr(value, "model_dump", None)
        if callable(dump):
            return plain(dump(mode="json"))
        # Only known nested metadata objects use this fallback in SDK mocks.
        if hasattr(value, "__dict__"):
            return plain(vars(value))
        return safe_data(value)
    fields = ("id", "status", "model", "output", "output_text", "usage", "created_at",
              "max_output_tokens", "finish_reason", "stop_reason", "termination_reason")
    envelope = {key: plain(field(response, key)) for key in fields}
    details = field(response, "incomplete_details")
    envelope["incomplete_details"] = None if details is None else {"reason": plain(field(details, "reason"))}
    error = field(response, "error")
    envelope["error"] = None if error is None else {key: plain(field(error, key))
                                                    for key in ("code", "type", "param")}
    request_id = field(response, "_request_id")
    if type(request_id) is str:
        import re
        request_id = request_id if re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", request_id) else None
    else:
        request_id = None
    envelope["provider_request_id"] = request_id
    _encoded(envelope)
    return envelope


class DurableCampaign:
    """Exactly-once dispatch gate and immutable call/cell persistence boundary.

    Reopening an existing journal only validates and inventories it. Existing
    call intent always prevents provider_call from invoking the callback again.
    recover_response is explicit offline reconciliation, not automatic execution.
    """
    SCHEMA = "campaign.durable-journal.v1"

    def __init__(self, root: Path, campaign_id: str, binding_identity: dict[str, Any],
                 *, fault_hook: Callable[[str], None] | None = None):
        self.root = Path(root).resolve()
        self.campaign_id = campaign_id
        self.binding_identity = binding_identity
        self.binding_hash = _hash(binding_identity)
        _token(campaign_id)
        self.fault_hook = fault_hook or (lambda _point: None)
        self.finalization_errors: list[dict[str, str]] = []
        manifest = {"schema": self.SCHEMA, "campaign_id": campaign_id,
                    "binding_identity": binding_identity, "binding_hash": self.binding_hash,
                    "automatic_provider_retry": False}
        manifest_path = self.root / "manifest.json"
        if manifest_path.exists():
            if self._read(manifest_path) != manifest:
                raise DurabilityError("durable campaign identity mismatch")
        else:
            atomic_create_json(manifest_path, manifest)

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        value = json.loads(path.read_text(encoding="utf-8"))
        if type(value) is not dict:
            raise DurabilityError("journal object required")
        return value

    def _call_directory(self, logical_call_id: str) -> Path:
        return self.root / "calls" / _token(logical_call_id)

    def _call_identity(self, logical_call_id: str, cell_id: str,
                       request_identity: dict[str, Any]) -> dict[str, Any]:
        _token(cell_id)
        if type(request_identity) is not dict:
            raise DurabilityError("structured request identity required")
        return {"campaign_id": self.campaign_id, "logical_call_id": logical_call_id,
                "cell_id": cell_id, "binding_hash": self.binding_hash,
                "request_identity": request_identity, "request_hash": _hash(request_identity)}

    def _check_intent(self, logical_call_id: str, request_identity=None) -> dict[str, Any]:
        value = self._read(self._call_directory(logical_call_id) / "intent.json")
        if (value.get("logical_call_id") != logical_call_id
                or value.get("campaign_id") != self.campaign_id
                or value.get("binding_hash") != self.binding_hash
                or value.get("request_hash") != _hash(value.get("request_identity"))
                or (request_identity is not None
                    and value.get("request_identity") != request_identity)):
            raise DurabilityError("logical call provenance mismatch")
        return value

    def call_state(self, logical_call_id: str) -> str:
        folder = self._call_directory(logical_call_id)
        if not (folder / "intent.json").exists():
            return "CALL_NOT_STARTED"
        intent = self._check_intent(logical_call_id)
        expected_identity = {k: intent[k] for k in
            ("campaign_id", "logical_call_id", "cell_id", "binding_hash", "request_hash")}
        if (folder / "sdk_response.json").exists():
            sdk = self._read(folder / "sdk_response.json")
            if sdk.get("identity") != expected_identity or sdk.get("payload_hash") != _hash(sdk.get("payload")):
                raise DurabilityError("raw SDK response provenance/integrity mismatch")
        if (folder / "failure.json").exists():
            return "CALL_FAILED_NO_RETRY"
        if not (folder / "response.json").exists():
            return "AMBIGUOUS_EXECUTION"
        response = self._read(folder / "response.json")
        if (response.get("identity") != expected_identity
                or response.get("payload_hash") != _hash(response.get("payload"))):
            raise DurabilityError("captured response provenance/integrity mismatch")
        if response.get("usable") is not True:
            return "RESPONSE_CAPTURED_UNUSABLE"
        if (folder / "artifact.json").exists():
            artifact = self._read(folder / "artifact.json")
            target = self._artifact_path(artifact["relative_path"])
            if _file_identity(target) != artifact["file_identity"]:
                raise DurabilityError("committed response artifact integrity mismatch")
            return "ARTIFACT_COMMITTED"
        return "RESPONSE_CAPTURED"

    def provider_call(self, logical_call_id: str, cell_id: str,
                      request_identity: dict[str, Any], invoke: Callable[[], Any],
                      capture_response: Callable[[Any], dict[str, Any]] = transport_response_projection):
        """Invoke once after durable intent; capture first, then return unchanged."""
        folder = self._call_directory(logical_call_id)
        if (folder / "intent.json").exists():
            self._check_intent(logical_call_id, request_identity)
            state = self.call_state(logical_call_id)
            if state == "AMBIGUOUS_EXECUTION":
                raise AmbiguousExecution("existing intent forbids resend: " + logical_call_id)
            raise DurabilityError("logical call already dispatched; reconcile without resend: " + state)
        identity = self._call_identity(logical_call_id, cell_id, request_identity)
        self.fault_hook("before_provider_invocation")
        atomic_create_json(folder / "intent.json", {**identity, "state": "CALL_INTENT_RECORDED"})
        self.fault_hook("after_call_intent")
        try:
            response = invoke()
        except BaseException as exc:
            # Preserve the original provider/interrupt error even when persistence
            # itself fails. Without failure.json the intent remains ambiguous.
            try:
                atomic_create_json(folder / "failure.json", {"identity": identity,
                    "state": "CALL_FAILED_NO_RETRY", "error_type": type(exc).__name__})
            except BaseException as persistence_error:
                self.finalization_errors.append({"stage": "call_failure_capture",
                                                "error_type": type(persistence_error).__name__})
            raise
        self.fault_hook("before_response_persistence")
        projection = capture_response(response)
        if (type(projection) is not dict or set(projection) != {"usable", "payload"}
                or type(projection["usable"]) is not bool):
            raise DurabilityError("explicit response capture projection required")
        response_identity = {k: identity[k] for k in
            ("campaign_id", "logical_call_id", "cell_id", "binding_hash", "request_hash")}
        atomic_create_json(folder / "response.json", {"identity": response_identity,
            "state": "RESPONSE_CAPTURED", **projection, "payload_hash": _hash(projection["payload"])})
        self.fault_hook("after_response_persistence")
        return response

    def recover_response(self, logical_call_id: str, request_identity: dict[str, Any]) -> Any:
        """Return the exact captured JSON projection for explicit reconciliation."""
        self._check_intent(logical_call_id, request_identity)
        state = self.call_state(logical_call_id)
        if state not in ("RESPONSE_CAPTURED", "ARTIFACT_COMMITTED"):
            raise AmbiguousExecution("no provably usable persisted response: " + state)
        return self._read(self._call_directory(logical_call_id) / "response.json")["payload"]

    def capture_sdk_response(self, logical_call_id: str, request_identity: dict[str, Any],
                             response: Any):
        """Persist the SDK envelope before parser/schema execution, without resend.

        Raw capture alone does not authorize recovery: only a later usable,
        validated transport response can pass recover_response.
        """
        intent = self._check_intent(logical_call_id, request_identity)
        identity = {key: intent[key] for key in
                    ("campaign_id", "logical_call_id", "cell_id", "binding_hash", "request_hash")}
        envelope = sdk_response_projection(response)
        atomic_create_json(self._call_directory(logical_call_id) / "sdk_response.json",
            {"state": "SDK_RESPONSE_CAPTURED", "identity": identity,
             "payload": envelope, "payload_hash": _hash(envelope),
             "parse_schema_validation": "NOT_REACHED_AT_CAPTURE"})

    def _artifact_path(self, relative_path: str) -> Path:
        if type(relative_path) is not str or not relative_path:
            raise DurabilityError("relative artifact path required")
        target = (self.root / "artifacts" / relative_path).resolve()
        if not target.is_relative_to(self.root / "artifacts"):
            raise DurabilityError("artifact path outside durable namespace")
        return target

    def artifact_commit(self, logical_call_id: str, relative_path: str, payload: Any):
        if self.call_state(logical_call_id) != "RESPONSE_CAPTURED":
            raise DurabilityError("usable captured response required before artifact commit")
        self.fault_hook("during_artifact_write")
        identity = atomic_create_json(self._artifact_path(relative_path), payload)
        self.fault_hook("after_artifact_publication")
        self.fault_hook("during_campaign_state_update")
        atomic_create_json(self._call_directory(logical_call_id) / "artifact.json",
            {"state": "ARTIFACT_COMMITTED", "relative_path": relative_path, "file_identity": identity})

    def reconcile_artifact(self, logical_call_id: str, request_identity: dict[str, Any],
                           relative_path: str, payload: Any):
        """Commit a provably identical already-published artifact without dispatch.

        This explicit path repairs a journal-write interruption after publication;
        it cannot accept an arbitrary unrelated file or an ambiguous provider call.
        """
        self.recover_response(logical_call_id, request_identity)
        if self.call_state(logical_call_id) != "RESPONSE_CAPTURED":
            raise DurabilityError("reconciliation requires uncommitted captured response")
        target = self._artifact_path(relative_path)
        if target.read_bytes() != _encoded(payload):
            raise DurabilityError("existing artifact does not match exact reconciliation payload")
        atomic_create_json(self._call_directory(logical_call_id) / "artifact.json",
            {"state": "ARTIFACT_COMMITTED", "relative_path": relative_path,
             "file_identity": _file_identity(target), "reconciled_without_dispatch": True})

    def commit_cell(self, cell_id: str, payload: Any, *, logical_call_ids=()):
        _token(cell_id)
        if len(set(logical_call_ids)) != len(logical_call_ids):
            raise DurabilityError("duplicate logical call in cell")
        for call in logical_call_ids:
            intent = self._check_intent(call)
            if intent["cell_id"] != cell_id or self.call_state(call) != "ARTIFACT_COMMITTED":
                raise DurabilityError("cell commit requires exact artifact-committed calls")
        atomic_create_json(self.root / "cells" / (_token(cell_id) + ".json"),
            {"state": "CELL_COMMITTED", "cell_id": cell_id, "binding_hash": self.binding_hash,
             "logical_call_ids": list(logical_call_ids), "payload": payload, "payload_hash": _hash(payload)})
        self.fault_hook("after_cell_commit")

    def inventory(self) -> dict[str, Any]:
        calls = []
        call_root = self.root / "calls"
        for intent_path in sorted(call_root.glob("*/intent.json")):
            intent = self._read(intent_path)
            state = self.call_state(intent["logical_call_id"])
            calls.append({"logical_call_id": intent["logical_call_id"], "cell_id": intent["cell_id"],
                          "request_hash": intent["request_hash"], "state": state})
        cells = []
        for path in sorted((self.root / "cells").glob("*.json")):
            value = self._read(path)
            if (value.get("binding_hash") != self.binding_hash
                    or value.get("payload_hash") != _hash(value.get("payload"))):
                raise DurabilityError("cell integrity mismatch")
            for call in value["logical_call_ids"]:
                if (self._check_intent(call)["cell_id"] != value["cell_id"]
                        or self.call_state(call) != "ARTIFACT_COMMITTED"):
                    raise DurabilityError("cell call integrity mismatch")
            cells.append({"cell_id": value["cell_id"], "state": "CELL_COMMITTED"})
        files = {str(p.relative_to(self.root)).replace("\\", "/"): _file_identity(p)
                 for p in sorted(self.root.rglob("*")) if p.is_file()
                 and not p.name.startswith(".pending-") and "finalizations" not in p.parts}
        return {"campaign_id": self.campaign_id, "binding_hash": self.binding_hash,
                "calls": calls, "cells": cells, "files": files,
                "ambiguous_calls": sum(c["state"] == "AMBIGUOUS_EXECUTION" for c in calls),
                "automatic_provider_retries": 0}

    def finalize(self, status: str, *, original_error: BaseException | None = None):
        if status not in ("COMPLETE", "BLOCKED"):
            raise DurabilityError("closed finalization status required")
        inventory = self.inventory()
        if inventory["ambiguous_calls"]:
            status = "BLOCKED"
        if status == "COMPLETE" and any(c["state"] != "ARTIFACT_COMMITTED" for c in inventory["calls"]):
            raise DurabilityError("uncommitted call forbids complete finalization")
        committed_cells = {cell["cell_id"] for cell in inventory["cells"]}
        if status == "COMPLETE" and any(call["cell_id"] not in committed_cells for call in inventory["calls"]):
            raise DurabilityError("uncommitted cell forbids complete finalization")
        token = str(time_ns())
        self.fault_hook("during_inventory_write")
        inventory_path = self.root / "finalizations" / (token + "-inventory.json")
        identity = atomic_create_json(inventory_path, inventory)
        self.fault_hook("during_summary_write")
        receipt = {"status": status, "campaign_id": self.campaign_id,
            "binding_hash": self.binding_hash, "inventory": str(inventory_path.relative_to(self.root)),
            "inventory_identity": identity, "original_error_type": (
                type(original_error).__name__ if original_error is not None else None),
            "secondary_finalization_errors": list(self.finalization_errors),
            "automatic_provider_retries": 0}
        atomic_create_json(self.root / "finalizations" / (token + "-receipt.json"), receipt)
        return receipt

    def run(self, workflow: Callable[[], Any]):
        """Top-level boundary covering provider, artifact, reporting, interruption."""
        try:
            result = workflow()
            receipt = self.finalize("COMPLETE")
            if receipt["status"] != "COMPLETE":
                raise AmbiguousExecution("ambiguous execution forbids successful workflow completion")
            return result
        except BaseException as original_error:
            try:
                self.finalize("BLOCKED", original_error=original_error)
            except BaseException as finalization_error:
                self.finalization_errors.append({"stage": "blocked_finalization",
                                                "error_type": type(finalization_error).__name__})
                if hasattr(original_error, "add_note"):
                    original_error.add_note("Durable finalization also failed: " + type(finalization_error).__name__)
            raise
