"""Task 21R final: credential binding, body-based error classes and the external budget guard.

Nothing here changes request payloads, prompts, schemas, models or provider routes.
"""
from decimal import Decimal
import hashlib
import json
import os
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from ev_arag.common import Failure, canonical
from ev_arag.__main__ import load_env_file

ORIGIN = "https://openrouter.ai"
NANO = Decimal(1_000_000_000)

# ---------------------------------------------------------------- credentials


def key_fingerprint(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def bind_credential(env_file):
    """The explicit key file always wins over an inherited (possibly stale) environment value."""
    inherited = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if env_file:
        load_env_file(env_file)  # overwrites os.environ["OPENROUTER_API_KEY"]
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise Failure("OPENROUTER_KEY_ABSENT")
    return {
        "source": "explicit_env_file" if env_file else "inherited_environment",
        "fingerprint_sha256_12": key_fingerprint(key),
        "inherited_environment_value_replaced": bool(env_file and inherited and inherited != key),
    }


# ------------------------------------------------------------ classification

LOCATION = re.compile(r"user location is not supported", re.I)
KEY_LIMIT = re.compile(r"key limit exceeded", re.I)
CREDITS = re.compile(r"insufficient credits|can only afford|requires more credits|balance cannot cover", re.I)
WORKSPACE = re.compile(r"workspace budget", re.I)
GUARDRAIL = re.compile(r"guardrail", re.I)
MODERATION = re.compile(r"flagged|moderation", re.I)

# Error classes that must stop every further dispatch immediately and are never retried.
SUSPEND = {
    "KEY_LIMIT_EXHAUSTED", "ACCOUNT_CREDITS_EXHAUSTED", "WORKSPACE_BUDGET_EXHAUSTED",
    "GUARDRAIL_BUDGET_EXHAUSTED", "CREDENTIAL_REJECTED", "PAYMENT_REQUIRED_UNCLASSIFIED",
    "FORBIDDEN_UNCLASSIFIED",
}
# Pre-dispatch budget refusals raised locally (no request leaves the process).
LOCAL_REFUSALS = {"DISPATCH_SUSPENDED", "INSUFFICIENT_REMAINING_BUDGET", "BUDGET_EXHAUSTED",
                  "EXTERNAL_BUDGET_EXHAUSTED"}


def classify(http_status, body):
    """Map an HTTP status plus the sanitized error body to a stable class.

    Returns (code, retry_policy) where retry_policy is one of
    'never', 'same_route_once' (location precondition), 'transient' (existing policy).
    """
    text = canonical(body) if not isinstance(body, str) else body
    source = None
    if isinstance(body, dict):
        source = body.get("limit_source")
    if http_status == 401:
        return "CREDENTIAL_REJECTED", "never"
    if http_status == 402:
        if source == "openrouter_in_flight_budget":
            return "IN_FLIGHT_BUDGET_BUSY", "transient"
        if source == "openrouter_key_limit" or KEY_LIMIT.search(text):
            return "KEY_LIMIT_EXHAUSTED", "never"
        if source == "openrouter_credits" or CREDITS.search(text):
            return "ACCOUNT_CREDITS_EXHAUSTED", "never"
        return "PAYMENT_REQUIRED_UNCLASSIFIED", "never"
    if http_status == 403:
        if source == "openrouter_key_limit" or KEY_LIMIT.search(text):
            return "KEY_LIMIT_EXHAUSTED", "never"
        if source == "openrouter_workspace_budget" or WORKSPACE.search(text):
            return "WORKSPACE_BUDGET_EXHAUSTED", "never"
        if source == "openrouter_guardrail_budget" or GUARDRAIL.search(text):
            return "GUARDRAIL_BUDGET_EXHAUSTED", "never"
        if MODERATION.search(text):
            return "MODERATION_BLOCKED", "never"
        return "FORBIDDEN_UNCLASSIFIED", "never"
    if http_status == 400 and LOCATION.search(text):
        return "PROVIDER_LOCATION_INELIGIBLE", "same_route_once"
    if http_status == 400:
        return "HTTP_400", "never"
    return None, None


# ------------------------------------------------------------- budget guard


class Probe:
    """GET /api/v1/key and /api/v1/credits; free, read-only."""

    def __init__(self, opener=None, timeout=30):
        self.opener = opener or build_opener()
        self.timeout = timeout

    def _get(self, path):
        key = os.environ["OPENROUTER_API_KEY"].strip()
        req = Request(ORIGIN + path, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        try:
            with self.opener.open(req, timeout=self.timeout) as res:
                return res.status, json.loads(res.read(200_000))
        except HTTPError as exc:
            try:
                body = json.loads(exc.read(20_000))
            except ValueError:
                body = {}
            return exc.code, body
        except (URLError, OSError, ValueError):
            raise Failure("BUDGET_PROBE_UNAVAILABLE") from None

    def snapshot(self):
        status, key = self._get("/api/v1/key")
        if status == 401:
            raise Failure("CREDENTIAL_REJECTED")
        if status != 200 or not isinstance(key.get("data"), dict):
            raise Failure("BUDGET_PROBE_UNAVAILABLE")
        info = key["data"]
        if info.get("is_management_key") or info.get("is_provisioning_key"):
            raise Failure("INFERENCE_KEY_REQUIRED")
        cstatus, credits = self._get("/api/v1/credits")
        account = None
        if cstatus == 200 and isinstance(credits.get("data"), dict):
            d = credits["data"]
            account = Decimal(str(d["total_credits"])) - Decimal(str(d["total_usage"]))
        eff = info.get("effective_budget") or {}
        limits = {
            "key_limit_remaining_usd": info.get("limit_remaining"),
            "effective_budget_remaining_usd": eff.get("remaining_usd"),
            "account_credit_remaining_usd": float(account) if account is not None else None,
        }
        present = [Decimal(str(v)) for v in limits.values() if v is not None]
        if account is None:
            raise Failure("ACCOUNT_BALANCE_UNVERIFIED")
        return {
            "at_epoch": time.time(), **limits,
            "key_limit_usd": info.get("limit"), "key_usage_usd": info.get("usage"),
            "effective_budget_scope": eff.get("scope"), "expires_at": info.get("expires_at"),
            "is_free_tier": info.get("is_free_tier"), "workspace_bound": info.get("workspace_id") is not None,
            "allowed_data_regions": info.get("allowed_data_regions"),
            "external_available_usd": float(min(present)),
        }


class BudgetGuard:
    """Cumulative + external budget gate with in-flight reservations and dispatch suspension.

    External headroom is monotone non-increasing between refreshes: a refresh can only lower it,
    so OpenRouter usage-reporting lag can never inflate available budget.
    """

    def __init__(self, journal_db_lock, probe, *, margin_usd="0.15", refresh_seconds=120, refresh_calls=40,
                 location_window=50, location_threshold=3, clock=time.time):
        self.lock = journal_db_lock
        self.probe = probe
        self.margin = int(Decimal(margin_usd) * NANO)
        self.refresh_seconds, self.refresh_calls = refresh_seconds, refresh_calls
        self.location_window, self.location_threshold = location_window, location_threshold
        self.clock = clock
        self.suspended = threading.Event()
        self.reason = None
        self.recent = []  # rolling list of booleans: location incident per dispatch outcome
        self.state_lock = threading.Lock()
        self.reservations_since_refresh = 0
        self.last_refresh = 0.0

    # Persistence lives in the journal (see final_transport.FinalJournal).
    def suspend(self, reason, journal=None):
        with self.state_lock:
            if not self.suspended.is_set():
                self.reason = reason
                self.suspended.set()
                if journal is not None:
                    journal.persist_suspension(reason)

    def check_open(self):
        if self.suspended.is_set():
            raise Failure("DISPATCH_SUSPENDED")

    def due(self):
        with self.state_lock:
            return (self.clock() - self.last_refresh >= self.refresh_seconds
                    or self.reservations_since_refresh >= self.refresh_calls)

    def refresh(self, journal):
        snap = self.probe.snapshot()
        journal.record_snapshot(snap)
        with self.state_lock:
            self.last_refresh = self.clock()
            self.reservations_since_refresh = 0
        return snap

    def counted(self):
        with self.state_lock:
            self.reservations_since_refresh += 1

    def observe(self, location_incident, journal=None):
        with self.state_lock:
            self.recent.append(bool(location_incident))
            self.recent = self.recent[-self.location_window:]
            tripped = sum(self.recent) >= self.location_threshold
        if tripped:
            self.suspend("LOCATION_INCIDENT_RATE", journal)
