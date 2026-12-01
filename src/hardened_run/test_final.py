"""Targeted regressions for Task 21R final routing and budget hardening (no paid calls)."""
from contextlib import closing
from email.message import Message
from io import BytesIO
import json
import os
import threading
from urllib.error import HTTPError

import pytest

from ev_arag.common import Failure, canonical
from ev_arag.wire import obj, STR
from evaluation.infra import Checkpoints

from . import final_guard, final_transport, transport
from .test_runtime import Exchange, NoWait, chat, native

LOCATION_CHAT = {"error": {"code": 400, "message": "Provider returned error", "metadata": {
    "provider_name": "Google AI Studio",
    "raw": '{ "error": { "code": 400, "message": "User location is not supported for the API use.", '
           '"status": "FAILED_PRECONDITION" } }'}}}
LOCATION_NATIVE = {"error": {"code": 400, "message": 'HTTP 400: {"error":{"message":"User location is not '
                                                     'supported for the API use.","code":"invalid_request"}}'}}
KEY_LIMIT = {"error": {"code": 403, "message": "Key limit exceeded (total limit). Manage it using [redacted] "
                                               "$7.01 of $7.00 used; does not reset."}}


def http(status, envelope):
    headers = Message()
    headers["cf-ray"] = "fixture-HKG"
    return HTTPError(transport.ORIGIN, status, "x", headers, BytesIO(canonical(envelope).encode()))


class FakeProbe:
    def __init__(self, available=5.0):
        self.available = available
        self.calls = 0

    def snapshot(self):
        self.calls += 1
        return {"external_available_usd": self.available, "key_limit_remaining_usd": 50,
                "account_credit_remaining_usd": self.available, "effective_budget_remaining_usd": 50}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test-secret-private")
    monkeypatch.setattr(transport.time, "sleep", lambda _: None)
    monkeypatch.setattr(final_transport.time, "sleep", lambda _: None)
    with closing(final_transport.FinalJournal(tmp_path / "ledger.sqlite", 8)) as journal:
        def make(*replies, available=5.0, guard=None):
            probe = FakeProbe(available)
            guard = guard or final_guard.BudgetGuard(None, probe, margin_usd="0", refresh_seconds=10**9,
                                                     refresh_calls=10**9)
            guard.refresh(journal)
            exchange = Exchange([])
            exchange.replies = iter(replies)
            router = final_transport.FinalRouter(journal, NoWait(), guard, opener=exchange)
            return router.for_cell("sample"), exchange, guard

        yield journal, make


def call(cell, stage="synthetic"):
    return cell.chat(stage, "hydrogen", "Inspect the fixture.", {"question": "a focused simulation"},
                     obj(result=STR), max_tokens=384)


# ---------------------------------------------------------------- provider location


@pytest.mark.parametrize("status,envelope", [(400, LOCATION_CHAT), (400, LOCATION_NATIVE)])
def test_classifier_reads_location_from_body_not_status(status, envelope):
    code, policy = final_guard.classify(status, envelope["error"])
    assert (code, policy) == ("PROVIDER_LOCATION_INELIGIBLE", "same_route_once")
    assert final_guard.classify(400, {"message": "Schema is too complex"}) == ("HTTP_400", "never")


def test_location_precondition_redispatches_identical_request_once_on_same_route(setup):
    journal, make = setup
    cell, exchange, guard = make(http(400, LOCATION_CHAT), chat())
    assert call(cell) == {"result": "valid"}
    first, second = journal.telemetry()
    assert first["status"] == "retryable" and first["error"] == "PROVIDER_LOCATION_INELIGIBLE"
    assert first["underlying_error"] == "HTTP_400" and first["recovery"] == "same_route_single_redispatch"
    assert second["status"] == "ok"
    assert exchange.bodies[0] == exchange.bodies[1]
    assert exchange.bodies[0]["provider"]["only"] == ["google-ai-studio"]
    assert exchange.bodies[0]["provider"]["allow_fallbacks"] is False
    assert not guard.suspended.is_set()


def test_location_persisting_on_retry_is_terminal_and_suspends(setup):
    journal, make = setup
    cell, exchange, guard = make(http(400, LOCATION_CHAT), http(400, LOCATION_CHAT))
    with pytest.raises(Failure, match="PROVIDER_LOCATION_INELIGIBLE"):
        call(cell)
    assert [r["status"] for r in journal.telemetry()] == ["retryable", "error"]
    assert guard.suspended.is_set() and guard.reason == "LOCATION_PERSISTED_ON_SAME_ROUTE_RETRY"
    assert journal.open_suspensions()[0]["reason"] == "LOCATION_PERSISTED_ON_SAME_ROUTE_RETRY"


def test_location_incident_rate_trips_circuit_breaker():
    guard = final_guard.BudgetGuard(None, FakeProbe(), location_window=10, location_threshold=3)
    for flag in (True, False, True, False):
        guard.observe(flag)
    assert not guard.suspended.is_set()
    guard.observe(True)
    assert guard.suspended.is_set() and guard.reason == "LOCATION_INCIDENT_RATE"


def test_location_retry_does_not_exceed_single_cell_retry_budget(setup):
    journal, make = setup
    cell, exchange, _ = make(http(400, LOCATION_CHAT), chat(), http(400, LOCATION_CHAT))
    call(cell)
    with pytest.raises(Failure, match="PROVIDER_LOCATION_INELIGIBLE"):
        call(cell, stage="other")
    assert len(exchange.bodies) == 3


# ------------------------------------------------------------- non-retryable provider


def test_other_http400_stays_terminal_without_redispatch(setup):
    journal, make = setup
    cell, exchange, guard = make(http(400, {"error": {"code": 400, "message": "Schema is too complex"}}))
    with pytest.raises(Failure, match="HTTP_400"):
        call(cell)
    assert len(exchange.bodies) == 1 and not guard.suspended.is_set()


def test_moderation_403_is_terminal_but_does_not_suspend(setup):
    journal, make = setup
    cell, exchange, guard = make(http(403, {"error": {"code": 403, "message": "Input was flagged by moderation"}}))
    with pytest.raises(Failure, match="MODERATION_BLOCKED"):
        call(cell)
    assert not guard.suspended.is_set()


# ---------------------------------------------------------------- key/quota limits


@pytest.mark.parametrize("status,envelope,code", [
    (403, KEY_LIMIT, "KEY_LIMIT_EXHAUSTED"),
    (402, {"error": {"code": 402, "message": "Insufficient credits", "metadata": {"limit_source": "openrouter_credits"}}},
     "ACCOUNT_CREDITS_EXHAUSTED"),
    (402, {"error": {"code": 402, "message": "Limit", "metadata": {"limit_source": "openrouter_key_limit"}}},
     "KEY_LIMIT_EXHAUSTED"),
    (403, {"error": {"code": 403, "message": "Budget", "metadata": {"limit_source": "openrouter_workspace_budget"}}},
     "WORKSPACE_BUDGET_EXHAUSTED"),
    (401, {"error": {"code": 401, "message": "User not found."}}, "CREDENTIAL_REJECTED"),
])
def test_quota_exhaustion_is_never_retried_and_suspends_all_dispatch(setup, status, envelope, code):
    journal, make = setup
    cell, exchange, guard = make(http(status, envelope), chat())
    with pytest.raises(Failure, match=code):
        call(cell)
    assert len(exchange.bodies) == 1
    assert guard.suspended.is_set() and guard.reason == code
    [row] = journal.telemetry()
    assert row["status"] == "suspended"
    # Another cell cannot dispatch at all while suspended.
    other = final_transport.FinalRouter(journal, NoWait(), guard, opener=exchange).for_cell("other")
    with pytest.raises(Failure, match="DISPATCH_SUSPENDED"):
        call(other)
    assert len(exchange.bodies) == 1
    # A suspended (not terminal) stage stays resumable after explicit clearance.
    identity = journal.rows("sample")[0]["identity"]
    assert journal.settled_stage("sample", "synthetic", identity) is None


def test_in_flight_budget_402_is_transient():
    assert final_guard.classify(402, {"limit_source": "openrouter_in_flight_budget"}) == (
        "IN_FLIGHT_BUDGET_BUSY", "transient")


# ------------------------------------------------------------ insufficient budget


def test_external_headroom_blocks_reservation_before_dispatch(setup):
    journal, make = setup
    cell, exchange, _ = make(chat(), available=0.0001)
    with pytest.raises(Failure, match="EXTERNAL_BUDGET_EXHAUSTED"):
        call(cell)
    assert exchange.bodies == [] and journal.rows() == []


def test_reservation_requires_a_budget_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test-secret-private")
    with closing(final_transport.FinalJournal(tmp_path / "l.sqlite", 8)) as journal:
        with pytest.raises(Failure, match="EXTERNAL_BUDGET_UNVERIFIED"):
            journal.reserve("c", "s", "i", "hydrogen", 0.01)


def test_refresh_can_only_lower_headroom_and_subtracts_in_flight(tmp_path):
    with closing(final_transport.FinalJournal(tmp_path / "l.sqlite", 8)) as journal:
        journal.record_snapshot({"external_available_usd": 1.0})
        journal.reserve("c", "s", "i", "hydrogen", 0.25)          # in flight
        assert journal.external_headroom_usd() == pytest.approx(0.75)
        journal.record_snapshot({"external_available_usd": 3.0})  # lagging/raised server value
        assert journal.external_headroom_usd() == pytest.approx(0.75)
        journal.record_snapshot({"external_available_usd": 0.5})  # lower server value minus in-flight
        assert journal.external_headroom_usd() == pytest.approx(0.25)


def test_cumulative_cap_still_enforced(tmp_path):
    with closing(final_transport.FinalJournal(tmp_path / "l.sqlite", "0.1")) as journal:
        journal.record_snapshot({"external_available_usd": 50})
        with pytest.raises(Failure, match="BUDGET_EXHAUSTED"):
            journal.reserve("c", "s", "i", "hydrogen", 0.2)


def test_concurrent_reservations_are_atomic(tmp_path):
    path = tmp_path / "l.sqlite"
    with closing(final_transport.FinalJournal(path, 8)) as journal:
        journal.record_snapshot({"external_available_usd": 1.0})
    results = []

    def worker(i):
        with closing(final_transport.FinalJournal(path, 8)) as journal:
            try:
                journal.reserve(f"c{i}", "s", "i", "hydrogen", 0.3)
                results.append("ok")
            except Failure as exc:
                results.append(exc.code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 3 and results.count("EXTERNAL_BUDGET_EXHAUSTED") == 5


# -------------------------------------------------------------- credential rotation


def test_explicit_key_file_overrides_stale_inherited_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-stale-old-key")
    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=sk-or-v1-fresh-new-key\n", encoding="utf-8")
    info = final_guard.bind_credential(str(env))
    assert os.environ["OPENROUTER_API_KEY"] == "sk-or-v1-fresh-new-key"
    assert info["inherited_environment_value_replaced"] is True
    assert info["fingerprint_sha256_12"] == final_guard.key_fingerprint("sk-or-v1-fresh-new-key")
    assert "fresh" not in canonical(info)


def test_probe_rejects_revoked_key():
    class Opener:
        def open(self, req, timeout):
            raise http(401, {"error": {"code": 401, "message": "User not found."}})

    os.environ.setdefault("OPENROUTER_API_KEY", "sk-or-v1-x")
    with pytest.raises(Failure, match="CREDENTIAL_REJECTED"):
        final_guard.Probe(Opener()).snapshot()


def test_probe_uses_minimum_of_key_budget_and_account_balance():
    class Opener:
        def open(self, req, timeout):
            data = {"/api/v1/key": {"data": {"limit": 50, "limit_remaining": 50, "is_management_key": False,
                                             "effective_budget": {"remaining_usd": 50}, "usage": 0}},
                    "/api/v1/credits": {"data": {"total_credits": 15, "total_usage": 9.0177325}}}[
                req.full_url.removeprefix(final_guard.ORIGIN)]
            body = BytesIO(json.dumps(data).encode())
            body.status = 200
            body.__enter__ = lambda *a: body
            return body

    os.environ.setdefault("OPENROUTER_API_KEY", "sk-or-v1-x")
    snap = final_guard.Probe(Opener()).snapshot()
    assert snap["external_available_usd"] == pytest.approx(5.9822675)


# ------------------------------------------------------------- route consistency


def test_unexpected_provider_in_response_is_rejected(setup):
    journal, make = setup
    wrong = chat()
    wrong["provider"] = "Google"  # e.g. google-vertex
    cell, _, _ = make(wrong)
    with pytest.raises(Failure, match="MODEL_PROVIDER_CONTRACT_MISMATCH"):
        call(cell)


def test_request_identity_and_bytes_match_v1_transport(setup, tmp_path):
    journal, make = setup
    cell, exchange, _ = make(chat())
    call(cell)
    with closing(transport.EvidenceJournal(tmp_path / "v1.sqlite", 1)) as v1:
        old = Exchange([chat()])
        transport.HardenedRouter(v1, NoWait(), opener=old).for_cell("sample").chat(
            "synthetic", "hydrogen", "Inspect the fixture.", {"question": "a focused simulation"},
            obj(result=STR), max_tokens=384)
        assert old.bodies == exchange.bodies
        assert v1.rows()[0]["identity"] == journal.rows()[0]["identity"]


def test_native_decision_route_and_location_recovery(setup):
    journal, make = setup
    cell, exchange, _ = make(http(400, LOCATION_NATIVE), native({"relation": {"type": "choice", "choice": "SUPPORT"}}))
    from ev_arag.wire import choice
    out = cell.decide("external_v1", {"assertion": "a", "source_evidence": "b"},
                      {"relation": choice("Classify.", SUPPORT="s", NEUTRAL="n")})
    assert out["relation"]["choice"] == "SUPPORT"
    assert exchange.bodies[0]["provider"]["only"] == ["google-ai-studio"]


# ----------------------------------------------------------- checkpoint recovery


def test_interrupted_reservation_and_checkpoint_recovery(setup, tmp_path):
    journal, make = setup
    journal.record_snapshot({"external_available_usd": 5})
    journal.reserve("crash", "s", "id", "hydrogen", 0.01)
    assert journal.reconcile_interrupted() == 1
    assert journal.settled_stage("crash", "s", "id") is None  # retryable after crash, no silent loss
    points = Checkpoints(tmp_path / "cp", "lock")
    points.put("row", {"a": 1})
    assert points.get("row") == {"a": 1}
    with pytest.raises(Failure, match="TASK21_DUPLICATE_CHECKPOINT"):
        points.put("row", {"a": 2})


def test_suspension_persists_across_journal_reopen(tmp_path):
    path = tmp_path / "l.sqlite"
    with closing(final_transport.FinalJournal(path, 8)) as journal:
        journal.record_snapshot({"external_available_usd": 5})
        journal.persist_suspension("KEY_LIMIT_EXHAUSTED")
    with closing(final_transport.FinalJournal(path, 8)) as journal:
        with pytest.raises(Failure, match="DISPATCH_SUSPENDED"):
            journal.reserve("c", "s", "i", "hydrogen", 0.01)
        journal.clear_suspensions({"revalidated": True})
        assert journal.reserve("c", "s", "i", "hydrogen", 0.01) == 0
