"""Task 21R final transport: t21r.transport.v1 request bytes and identities, plus

* body-based classification of 400/401/402/403,
* one same-route re-dispatch for the Google "User location is not supported" precondition,
* immediate global dispatch suspension on quota/credential exhaustion (never retried),
* an atomic in-ledger external budget gate (key limit, workspace budget, account balance),
* periodic budget refresh and persisted suspension state.

Request payloads, prompts, schemas, models, provider pins, pacing, 429 handling and output caps are
inherited unchanged from transport.py (request identity still binds REVISION t21r.transport.v1).
"""
from datetime import datetime, timezone
import json
import threading
import time

from ev_arag.common import Failure, canonical
from ev_arag.openrouter import ROUTES, _nano

from . import transport
from .final_guard import LOCAL_REFUSALS, SUSPEND, classify

PATCH = "t21r.final.routing-budget.v2"
LOCATION_RETRY_DELAY = 20
_local = threading.local()


class FinalJournal(transport.EvidenceJournal):
    def __init__(self, path, cap, authorization_id="KOA-T21R-final-owner-approval-8usd"):
        transport.Journal.__init__(self, path, cap, authorization_id)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS request_payloads (
                cell TEXT NOT NULL, stage TEXT NOT NULL, identity TEXT NOT NULL,
                endpoint TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (cell, stage));
            CREATE TABLE IF NOT EXISTS raw_responses (
                cell TEXT NOT NULL, stage TEXT NOT NULL, attempt INTEGER NOT NULL, body TEXT,
                PRIMARY KEY (cell, stage, attempt));
            CREATE TABLE IF NOT EXISTS budget_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, boundary_rowid INTEGER NOT NULL,
                in_flight_nano INTEGER NOT NULL, available_nano INTEGER NOT NULL, snapshot TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS suspensions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, reason TEXT NOT NULL,
                cleared_at TEXT, clearance TEXT);
        """)
        self.margin_nano = 0

    # -- external budget snapshots --------------------------------------------------
    def _headroom(self):
        snap = self.db.execute("SELECT * FROM budget_snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if snap is None:
            return None
        since = self.db.execute("SELECT coalesce(sum(charged),0) FROM calls WHERE rowid > ?",
                                (snap["boundary_rowid"],)).fetchone()[0]
        return snap["available_nano"] - since

    def record_snapshot(self, snap):
        with self.transaction():
            boundary = self.db.execute("SELECT coalesce(max(rowid),0) FROM calls").fetchone()[0]
            in_flight = self.db.execute("SELECT coalesce(sum(charged),0) FROM calls WHERE status='reserved'"
                                        ).fetchone()[0]
            server = _nano(snap["external_available_usd"]) - in_flight
            previous = self._headroom()
            available = server if previous is None else min(server, previous)
            self.db.execute("INSERT INTO budget_snapshots(at,boundary_rowid,in_flight_nano,available_nano,snapshot)"
                            " VALUES (?,?,?,?,?)", (datetime.now(timezone.utc).isoformat(), boundary, in_flight,
                                                     available, canonical(snap)))
        return available

    def external_headroom_usd(self):
        value = self._headroom()
        return None if value is None else value / 1e9

    # -- suspension --------------------------------------------------------------
    def persist_suspension(self, reason):
        with self.transaction():
            self.db.execute("INSERT INTO suspensions(at,reason) VALUES (?,?)",
                            (datetime.now(timezone.utc).isoformat(), reason))

    def open_suspensions(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM suspensions WHERE cleared_at IS NULL")]

    def clear_suspensions(self, clearance):
        with self.transaction():
            self.db.execute("UPDATE suspensions SET cleared_at=?, clearance=? WHERE cleared_at IS NULL",
                            (datetime.now(timezone.utc).isoformat(), canonical(clearance)))

    # -- atomic reservation (cumulative cap + external headroom + in-flight) ---------
    def reserve(self, cell, stage, identity, profile, usd):
        cost = _nano(usd)
        with self.transaction():
            current = self.db.execute("SELECT id,cap FROM approval").fetchone()
            if (current["id"], current["cap"]) != (self.authorization_id, self.cap):
                raise Failure("ACTIVE_BUDGET_APPROVAL_CHANGED")
            if self.open_suspensions():
                raise Failure("DISPATCH_SUSPENDED")
            if self.settled_stage(cell, stage, identity) is not None:
                return None
            used = self.db.execute("SELECT coalesce(sum(charged), 0) FROM calls").fetchone()[0]
            if self.db.execute("SELECT 1 FROM calls WHERE charged > reserve LIMIT 1").fetchone():
                raise Failure("PROVIDER_CHARGE_EXCEEDS_RESERVATION")
            if used + cost > self.cap:
                raise Failure("BUDGET_EXHAUSTED")
            headroom = self._headroom()
            if headroom is None:
                raise Failure("EXTERNAL_BUDGET_UNVERIFIED")
            if cost + self.margin_nano > headroom:
                raise Failure("EXTERNAL_BUDGET_EXHAUSTED")
            count = self.db.execute("SELECT count(*) FROM calls WHERE cell=? AND stage=?", (cell, stage)).fetchone()[0]
            used_retry = self.db.execute("SELECT 1 FROM calls WHERE cell=? AND attempt>0 LIMIT 1", (cell,)).fetchone()
            if count and used_retry:
                raise Failure("INFRASTRUCTURE_RETRY_EXHAUSTED")
            self.db.execute(
                "INSERT INTO calls(cell,stage,attempt,identity,profile,at,reserve,charged,status)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (cell, stage, count, identity, profile, datetime.now(timezone.utc).isoformat(), cost, cost, "reserved"))
        return count


class FinalRouter(transport.HardenedRouter):
    def __init__(self, journal, pacer, guard, *, opener=None):
        super().__init__(journal, pacer, opener=opener)
        self.guard = guard
        journal.margin_nano = guard.margin

    def for_cell(self, cell):
        return FinalCell(self, cell)

    def exchange(self, endpoint, body):
        status, raw, headers, retry_after = super().exchange(endpoint, body)
        _local.limit_source = None
        if status in (402, 403):
            try:
                meta = (json.loads(raw).get("error") or {}).get("metadata") or {}
                source = meta.get("limit_source")
                _local.limit_source = source if isinstance(source, str) and len(source) < 64 else None
            except (ValueError, AttributeError):
                pass
        return status, raw, headers, retry_after


_refresh_lock = threading.Lock()


class FinalCell(transport.HardenedCell):
    def _prepare(self, stage, profile, endpoint, payload, *args):
        prepared = super()._prepare(stage, profile, endpoint, payload, *args)
        if payload["provider"]["only"] != [ROUTES[profile]["provider"]] or payload["provider"]["allow_fallbacks"]:
            raise Failure("PROVIDER_ROUTE_NOT_PINNED")
        return prepared

    def _perform(self, stage, profile, endpoint, payload, decode, max_tokens, input_limit, *,
                 input_token_limit=None):
        guard, journal = self.api.guard, self.api.journal
        body, identity, local_schema, input_ceiling, max_tokens, reserve = self._prepare(
            stage, profile, endpoint, payload, max_tokens, input_limit, input_token_limit)
        key = transport.active_key()
        if key.encode() in body:
            raise Failure("CREDENTIAL_IN_REQUEST_CONTENT")
        journal.bind_request(self.cell, stage, identity, endpoint, body)
        while True:
            prior = journal.settled_stage(self.cell, stage, identity)
            if prior is not None:
                return prior
            last = journal.last_attempt(self.cell, stage)
            if last is not None:
                at = json.loads(last["metadata"]).get("retry_at_epoch") or 0
                time.sleep(max(0, at - time.time()))
            guard.check_open()
            if guard.due() and _refresh_lock.acquire(blocking=False):
                try:
                    guard.refresh(journal)
                except Failure as exc:
                    if exc.code == "CREDENTIAL_REJECTED":
                        guard.suspend(exc.code, journal)
                        raise
                    # keep the last (monotone) snapshot; the gate stays conservative
                finally:
                    _refresh_lock.release()
            self.api.pacer.acquire(profile)
            cooldown = 0
            try:
                guard.check_open()
                attempt = journal.reserve(self.cell, stage, identity, profile, reserve)
                if attempt is None:
                    return journal.settled_stage(self.cell, stage, identity)
                guard.counted()
                outcome, meta, result, raw, error, cooldown = self._attempt(
                    endpoint, body, profile, decode, local_schema, input_ceiling, max_tokens,
                    input_token_limit, key, journal.rows(self.cell), attempt)
                outcome, meta, error = self._classify(outcome, meta, error, attempt, journal)
                journal.finish_attempt(self.cell, stage, attempt, outcome, meta, result, raw)
            finally:
                self.api.pacer.release(profile, cooldown)
            if outcome == "ok":
                return result
            if outcome in ("error", "suspended"):
                raise error

    def _classify(self, outcome, meta, error, attempt, journal):
        guard = self.api.guard
        meta["transport_patch"] = PATCH
        if outcome == "ok":
            guard.observe(False, journal)
            return outcome, meta, error
        status = meta.get("http_status")
        body = dict(meta.get("sanitized_error_body") or {}) if isinstance(meta.get("sanitized_error_body"), dict) else \
            {"message": meta.get("sanitized_error_body") or ""}
        source = getattr(_local, "limit_source", None)
        if source:
            body["limit_source"] = source
            meta["limit_source"] = source
        code, policy = classify(status, body) if status in (400, 401, 402, 403) else (None, None)
        if code is None:
            if outcome in ("error", "retryable"):
                guard.observe(False, journal)
            return outcome, meta, error
        meta.update(error_class=code, error_retry_policy=policy, underlying_error=meta.get("error"), error=code)
        if code == "PROVIDER_LOCATION_INELIGIBLE":
            guard.observe(True, journal)
            history_retry = any(r["attempt"] > 0 for r in journal.rows(self.cell))
            if attempt == 0 and not history_retry and not guard.suspended.is_set():
                meta.update(retry_delay_seconds=LOCATION_RETRY_DELAY, retry_at_epoch=time.time() + LOCATION_RETRY_DELAY,
                            recovery="same_route_single_redispatch")
                return "retryable", meta, Failure(code, status=400)
            if attempt > 0:
                guard.suspend("LOCATION_PERSISTED_ON_SAME_ROUTE_RETRY", journal)
            meta.update(retry_delay_seconds=0, retry_at_epoch=None)
            return "error", meta, Failure(code, status=400)
        meta.update(retry_delay_seconds=0, retry_at_epoch=None)
        if code in SUSPEND:
            guard.suspend(code, journal)
            return "suspended", meta, Failure(code, status=status)
        return "error", meta, Failure(code, status=status)


SUSPENSION_CODES = SUSPEND | LOCAL_REFUSALS | {"EXTERNAL_BUDGET_UNVERIFIED", "LOCATION_INCIDENT_RATE"}
