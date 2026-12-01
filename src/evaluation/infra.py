"""Task 21 spend controls, shared transport, and checkpoint receipts."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock

from ev_arag.common import Failure, digest, write_json
from ev_arag.openrouter import Journal, _nano, active_key


TASK = Path(__file__).resolve().parent
ROOT = TASK.parent
RUN = TASK / "runs" / "KOA-T21-v1"
LEDGER = RUN / "openrouter.sqlite"
LOCK = TASK / "protocol.json"
PHASE_LOCKS = {phase: TASK / f"protocol.{phase}.lock.json" for phase in ("external", "koa")}
ENGINEERING = RUN / "engineering.json"
AUTHORIZED = Decimal("8")
PHASE_FRACTIONS = {"contract": Decimal("0.05625"), "external": Decimal("0.3375"),
                   "koa": Decimal("0.60625")}
ADMISSION_FAILURES = frozenset({
    "OPENROUTER_KEY_ABSENT", "HTTP_401", "HTTP_402", "HTTP_403", "OPENROUTER_KEY_CAP_EXHAUSTED",
    "BUDGET_EXHAUSTED", "PHASE_BUDGET_EXHAUSTED", "PROVIDER_CHARGE_EXCEEDS_RESERVATION",
    "OBSERVATION_INPUT_CHANGED", "ACTIVE_BUDGET_APPROVAL_CHANGED", "INTERRUPTED_OR_ACTIVE_API_REQUEST",
})


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cap_from_env():
    try:
        cap = Decimal(os.environ.get("TASK21_MAX_SPEND_USD", ""))
    except InvalidOperation:
        raise Failure("TASK21_MAX_SPEND_USD_ABSENT_OR_INVALID") from None
    if not cap.is_finite() or not 0 < cap <= AUTHORIZED:
        raise Failure("TASK21_CAP_OUTSIDE_OWNER_AUTHORIZATION")
    return cap


def phase_for(cell):
    namespace = cell.split("/", 1)[0]
    return {"engineering": "contract", "calibration": "contract", "external": "external",
            "koa": "koa", "koa-judge": "koa"}.get(namespace)


class TaskJournal(Journal):
    """Apply phase limits in the same SQLite transaction as the global reserve."""

    def __init__(self, path, cap, *, initialize=False):
        super().__init__(path, cap, "KOA-T21-owner-8USD")
        if initialize:
            self.db.execute("CREATE TABLE IF NOT EXISTS task21_caps (phase TEXT PRIMARY KEY, cap INTEGER)")
            with self.transaction():
                self.db.executemany("INSERT OR IGNORE INTO task21_caps VALUES (?,?)", [
                    (phase, _nano(cap * fraction)) for phase, fraction in PHASE_FRACTIONS.items()])
            self.db.execute("""
                CREATE TRIGGER IF NOT EXISTS task21_phase_budget BEFORE INSERT ON calls
                BEGIN
                    SELECT CASE WHEN
                        (SELECT COALESCE(SUM(charged),0) FROM calls
                         WHERE task21_phase(cell) = task21_phase(NEW.cell)) + NEW.reserve
                        > (SELECT cap FROM task21_caps WHERE phase = task21_phase(NEW.cell))
                    THEN RAISE(ABORT, 'PHASE_BUDGET_EXHAUSTED') END;
                END
            """)
        self.db.create_function("task21_phase", 1, phase_for, deterministic=True)
        limits = dict(self.db.execute("SELECT phase,cap FROM task21_caps"))
        if limits != {phase: _nano(cap * frac) for phase, frac in PHASE_FRACTIONS.items()}:
            raise Failure("TASK21_PHASE_APPROVAL_MISMATCH")

    def reserve(self, cell, stage, identity, profile, usd):
        if phase_for(cell) is None:
            raise Failure("TASK21_UNKNOWN_COST_PHASE")
        try:
            return super().reserve(cell, stage, identity, profile, usd)
        except sqlite3.IntegrityError as exc:
            if exc.args == ("PHASE_BUDGET_EXHAUSTED",):
                raise Failure("PHASE_BUDGET_EXHAUSTED") from None
            raise


class LockedRetriever:
    def __init__(self, retriever):
        self.retriever = retriever
        self.lock = Lock()

    def search(self, *args, **kwargs):
        with self.lock:
            return self.retriever.search(*args, **kwargs)

    def get(self, *args, **kwargs):
        return self.retriever.get(*args, **kwargs)


class Checkpoints:
    """Seal case results independently and verify hashes before replay."""

    def __init__(self, directory, identity):
        self.directory = Path(directory)
        self.identity = identity

    def path(self, key):
        return self.directory / (digest(key) + ".json")

    def get(self, key):
        path = self.path(key)
        if not path.exists():
            return None
        data = read(path)
        if (data["id"] != key or data["lock_sha256"] != self.identity
                or digest(data["result"]) != data["result_sha256"]):
            raise Failure("TASK21_CHECKPOINT_IDENTITY_MISMATCH")
        return data["result"]

    def put(self, key, result):
        if self.path(key).exists():
            raise Failure("TASK21_DUPLICATE_CHECKPOINT")
        if active_key() in json.dumps(result, ensure_ascii=False):
            raise Failure("CREDENTIAL_IN_RESPONSE_CONTENT")
        write_json(self.path(key), {"id": key, "lock_sha256": self.identity,
                                   "result_sha256": digest(result), "result": result})


def ledger_summary(rows):
    billed = [r["billed_usd"] for r in rows if r.get("billed_usd") is not None]
    return {"requests": len(rows), "provider_billed_request_count": len(billed),
            "billed_usd_reported": round(sum(billed), 9),
            "requests_without_billed_usage": len(rows) - len(billed),
            "accounted_usd_including_missing_usage": round(sum(r["accounted_usd"] for r in rows), 9),
            "retry_requests": sum(r["attempt"] > 0 for r in rows),
            "input_tokens_reported": sum(r.get("input_tokens") or 0 for r in rows),
            "output_tokens_reported": sum(r.get("output_tokens") or 0 for r in rows),
            "reasoning_tokens_reported_subset_of_output": sum(r.get("reasoning_tokens") or 0 for r in rows)}
