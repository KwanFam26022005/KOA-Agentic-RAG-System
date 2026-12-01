"""Google-only OpenRouter client with durable reservations and response replay."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
from math import isfinite
import os
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .common import Failure, LIMITS, canonical, digest
from .costs import ROUTES

ORIGIN = "https://openrouter.ai"
CHAT = "/api/v1/chat/completions"
DECISIONS = "/api/alpha/decisions"
NANO = Decimal(1_000_000_000)
DECISION_CONTEXT = 262_144
ERROR_HINTS = (
    ("too many states", "STRUCTURED_SCHEMA_TOO_COMPLEX"),
    ("schema is too complex", "STRUCTURED_SCHEMA_TOO_COMPLEX"),
    ("schema complexity", "STRUCTURED_SCHEMA_TOO_COMPLEX"),
    ("nesting depth", "STRUCTURED_SCHEMA_NESTING_LIMIT"),
    ("unsupported schema", "STRUCTURED_SCHEMA_FEATURE_UNSUPPORTED"),
    ("additionalproperties", "STRUCTURED_SCHEMA_ADDITIONAL_PROPERTIES"),
    ("maxitems", "STRUCTURED_SCHEMA_ARRAY_BOUNDS"),
    ("response_schema", "UPSTREAM_RESPONSE_SCHEMA"),
    ("response schema", "UPSTREAM_RESPONSE_SCHEMA"),
    ("response_format", "RESPONSE_FORMAT_REJECTED"),
    ("invalid argument", "UPSTREAM_INVALID_ARGUMENT"),
    ("no auth credentials", "NO_AUTH_CREDENTIALS"),
    ("user not found", "ACCOUNT_NOT_FOUND"),
    ("invalid api key", "INVALID_KEY"),
    ("insufficient", "INSUFFICIENT_CREDIT_OR_PROVIDER_ACCESS"),
    ("disabled", "DISABLED_KEY_OR_ROUTE"),
    ("not allowed", "AUTH_SCOPE_OR_PROVIDER_POLICY_DENIED"),
    ("no endpoints", "NO_COMPATIBLE_ENDPOINT"),
    ("api alpha", "ALPHA_ACCESS_ERROR"),
)


def _nano(usd):
    return int((Decimal(str(usd)) * NANO).to_integral_value(rounding=ROUND_CEILING))


def active_key():
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        raise Failure("OPENROUTER_KEY_ABSENT")
    return os.environ["OPENROUTER_API_KEY"].strip()


def _strict_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Failure("DUPLICATE_JSON_KEY")
    return result


def _bad_number(_):
    raise Failure("NONFINITE_JSON_VALUE")


def strict_json(body):
    try:
        return json.loads(body, object_pairs_hook=_strict_pairs, parse_constant=_bad_number)
    except (ValueError, UnicodeError):
        raise Failure("INVALID_PROVIDER_JSON") from None


class Journal:
    """One durable ledger per authorization across smoke, dev and future scopes."""

    def __init__(self, path, cap_usd, authorization_id, *, supersedes=None):
        cap = Decimal(str(cap_usd))
        if not cap.is_finite() or not Decimal(0) < cap <= Decimal("100000"):
            raise Failure("INVALID_APPROVED_CAP")
        self.cap = int(cap * NANO)  # floor, never allow a fractional nano-dollar overspend
        self.authorization_id = authorization_id
        self.path = path
        self.db = sqlite3.connect(path, timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS approval (id TEXT PRIMARY KEY, cap INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS calls (
                cell TEXT NOT NULL, stage TEXT NOT NULL, attempt INTEGER NOT NULL,
                identity TEXT NOT NULL, profile TEXT NOT NULL, at TEXT NOT NULL,
                reserve INTEGER NOT NULL, charged INTEGER NOT NULL, status TEXT NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}', result TEXT,
                PRIMARY KEY (cell, stage, attempt)
            );
        """)
        with self.transaction():
            self.db.execute("INSERT INTO approval SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM approval)",
                            (authorization_id, self.cap))
            record = self.db.execute("SELECT * FROM approval").fetchone()
            if record["id"] != authorization_id or record["cap"] != self.cap:
                if record["id"] != supersedes or self.cap < record["cap"]:
                    raise Failure("APPROVAL_LEDGER_MISMATCH")
                self.db.execute("UPDATE approval SET id=?,cap=? WHERE id=?",
                                (authorization_id, self.cap, supersedes))

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

    def rows(self, cell=None):
        if cell is None:
            return self.db.execute("SELECT * FROM calls ORDER BY rowid").fetchall()
        return self.db.execute("SELECT * FROM calls WHERE cell=? ORDER BY rowid", (cell,)).fetchall()

    def settled_stage(self, cell, stage, identity):
        rows = self.db.execute("SELECT * FROM calls WHERE cell=? AND stage=? ORDER BY attempt",
                               (cell, stage)).fetchall()
        if any(row["identity"] != identity for row in rows):
            raise Failure("OBSERVATION_INPUT_CHANGED")
        if not rows:
            return None
        last = rows[-1]
        status = last["status"]
        if status == "reserved":
            raise Failure("INTERRUPTED_OR_ACTIVE_API_REQUEST")
        if status == "ok":
            return json.loads(last["result"])
        metadata = json.loads(last["metadata"])
        if status == "error":
            raise Failure(metadata["error"], status=metadata.get("http_status"))
        return None  # recorded retryable error, the single retry is still available

    def reserve(self, cell, stage, identity, profile, usd):
        cost = _nano(usd)
        with self.transaction():
            current = self.db.execute("SELECT id,cap FROM approval").fetchone()
            if (current["id"], current["cap"]) != (self.authorization_id, self.cap):
                raise Failure("ACTIVE_BUDGET_APPROVAL_CHANGED")
            if self.settled_stage(cell, stage, identity) is not None:
                return None
            used = self.db.execute("SELECT coalesce(sum(charged), 0) FROM calls").fetchone()[0]
            exceeded = self.db.execute("SELECT 1 FROM calls WHERE charged > reserve LIMIT 1").fetchone()
            if exceeded:
                raise Failure("PROVIDER_CHARGE_EXCEEDS_RESERVATION")
            if used + cost > self.cap:
                raise Failure("BUDGET_EXHAUSTED")
            count = self.db.execute("SELECT count(*) FROM calls WHERE cell=? AND stage=?",
                                    (cell, stage)).fetchone()[0]
            used_retry = self.db.execute("SELECT 1 FROM calls WHERE cell=? AND attempt>0 LIMIT 1",
                                         (cell,)).fetchone()
            if count and used_retry:
                raise Failure("INFRASTRUCTURE_RETRY_EXHAUSTED")
            self.db.execute(
                "INSERT INTO calls(cell,stage,attempt,identity,profile,at,reserve,charged,status)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (cell, stage, count, identity, profile, datetime.now(timezone.utc).isoformat(), cost, cost,
                 "reserved"),
            )
        return count

    def finish(self, cell, stage, attempt, status, metadata, result=None):
        actual = metadata.get("billed_usd")
        with self.transaction():
            row = self.db.execute("SELECT reserve,status FROM calls WHERE cell=? AND stage=? AND attempt=?",
                                  (cell, stage, attempt)).fetchone()
            if row["status"] != "reserved":
                raise Failure("RESERVATION_ALREADY_FINALIZED")
            charge = row["reserve"] if actual is None else _nano(actual)
            if charge > row["reserve"]:
                status = "error"
                metadata["error"] = "PROVIDER_CHARGE_EXCEEDS_RESERVATION"
                result = None
            self.db.execute(
                "UPDATE calls SET status=?,charged=?,metadata=?,result=? WHERE cell=? AND stage=? AND attempt=?",
                (status, charge, canonical(metadata), canonical(result) if result is not None else None,
                 cell, stage, attempt),
            )
        if charge > row["reserve"]:
            raise Failure("PROVIDER_CHARGE_EXCEEDS_RESERVATION")

    def telemetry(self, cell=None):
        return [
            {"cell": r["cell"], "stage": r["stage"], "attempt": r["attempt"], "profile": r["profile"],
             "started_at": r["at"], "status": r["status"], "reserved_usd": r["reserve"] / 1e9,
             "accounted_usd": r["charged"] / 1e9, **json.loads(r["metadata"])}
            for r in self.rows(cell)
        ]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _numbers(raw, names):
    return {name: raw[name] for name in names if type(raw.get(name)) in (float, int)
            and isfinite(raw[name]) and raw[name] >= 0}


def _telemetry(data, profile):
    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    prompt, completion = ("input_tokens", "output_tokens") if profile == "decision" else (
        "prompt_tokens", "completion_tokens")
    details = usage.get("completion_tokens_details") or usage.get("output_tokens_details")
    counts = _numbers(usage, (prompt, completion, "cost", "total_tokens"))
    reasoning = _numbers(details, ("reasoning_tokens",)).get("reasoning_tokens") if isinstance(details, dict) else None
    provider = data.get("provider")
    model = data.get("model")
    spec = ROUTES[profile]
    rid = data.get("id")
    return {
        "returned_model": model if model in (spec["model"], spec["canonical_slug"]) else None,
        "provider": "google-ai-studio" if provider in ("Google AI Studio", "google-ai-studio") else None,
        "response_id": rid if isinstance(rid, str) and re.fullmatch(r"(?:gen|dec|req)[-\w.]{1,128}", rid) else None,
        "input_tokens": counts.get(prompt), "output_tokens": counts.get(completion),
        "reasoning_tokens": reasoning, "billed_usd": counts.get("cost") if not usage.get("is_byok") else None,
        "is_byok": usage.get("is_byok") is True,
    }


def decode_decisions(data, questions):
    answers = data.get("answers")
    if not isinstance(answers, dict) or set(answers) != questions.keys():
        raise Failure("DECISION_ANSWER_KEYS_MISMATCH")
    result = {}
    for name, spec in questions.items():
        raw = answers[name]
        if not isinstance(raw, dict):
            raise Failure("DECISION_ANSWER_INVALID")
        kind = raw.get("type")
        if kind == "refusal":
            raise Failure("DECISION_REFUSED")
        if kind != spec["type"]:
            raise Failure("DECISION_ANSWER_TYPE_MISMATCH")
        if kind == "choice":
            choice = raw.get("choice")
            if not isinstance(choice, str) or choice not in spec["criteria"]:
                raise Failure("DECISION_CHOICE_NOT_ALLOWED")
            row = {"choice": choice}
        elif kind == "score":
            score = raw.get("score")
            if type(score) not in (int, float) or not isfinite(score):
                raise Failure("DECISION_SCORE_INVALID")
            row = {"score": score}
        else:
            raise Failure("UNSUPPORTED_DECISION_TYPE")
        confidence = _numbers(raw, ("confidence",)).get("confidence")
        row["confidence"] = confidence if confidence is not None and confidence <= 1 else None
        if isinstance(raw.get("probabilities"), dict):
            row["probabilities"] = {
                k: v for k, v in _numbers(raw["probabilities"], raw["probabilities"]).items()
                if v <= 1 and (k.isascii() and k.isdigit() and len(k) <= 4
                               if kind == "score" else k in spec["criteria"])
            }
        if kind == "score" and isinstance(raw.get("legend"), dict):
            row["legend_keys"] = sorted(k for k in raw["legend"] if k.isascii() and k.isdigit() and len(k) <= 4)
        result[name] = row
    return result


def _decode_chat(data):
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise Failure("CHAT_COMPLETION_MISSING")
    choice = choices[0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise Failure("CHAT_COMPLETION_INCOMPLETE")
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("refusal"):
        raise Failure("CHAT_REFUSED")
    text = message.get("content")
    if not isinstance(text, str) or not text.strip():
        raise Failure("CHAT_CONTENT_MISSING")
    payload = strict_json(text)
    if not isinstance(payload, dict):
        raise Failure("CHAT_JSON_OBJECT_REQUIRED")
    return payload


class OpenRouter:
    def __init__(self, journal, *, opener=None, timeout=45):
        self.journal = journal
        self.opener = opener or build_opener(_NoRedirect())
        self.timeout = timeout

    def for_cell(self, cell):
        return Cell(self, cell)

    def _http(self, path, body=None):
        key = active_key()
        if body is not None and key.encode() in body:
            raise Failure("CREDENTIAL_IN_REQUEST_CONTENT")
        req = Request(ORIGIN + path, data=body,
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                               "Accept": "application/json", "X-OpenRouter-Title": "KOA Task 20"})
        try:
            with self.opener.open(req, timeout=self.timeout) as res:
                raw = res.read(4_000_001)
                safe_headers = {
                    name: int(res.headers[name])
                    for name in ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after")
                    if res.headers.get(name, "").isdigit() and len(res.headers[name]) < 20
                }
                status = res.status
        except HTTPError as exc:
            status = exc.code
            delay = exc.headers.get("Retry-After", "")
            retry = int(delay) if delay.isdigit() and len(delay) <= 4 else None
            hint = None
            try:
                envelope = strict_json(exc.read(32_768))
                error = envelope.get("error") if isinstance(envelope, dict) else None
                if isinstance(error, dict):
                    metadata = error.get("metadata")
                    diagnostic = error.get("message", "")
                    if isinstance(metadata, dict):
                        diagnostic = canonical([diagnostic, metadata.get("raw", "")])
                    if isinstance(diagnostic, str):
                        hint = next((code for snippet, code in ERROR_HINTS if snippet in diagnostic.casefold()), None)
            except (Failure, OSError):
                pass
            # An error may still be billed; leave its reservation charged.
            exc.close()
            exc = Failure("HTTP_" + str(status), status=status, retry_after=retry)
            exc.provider_hint = hint
            raise exc from None
        except (URLError, TimeoutError, OSError):
            raise Failure("TRANSPORT_FAILURE") from None
        if len(raw) > 4_000_000 or key.encode() in raw:
            raise Failure("UNSAFE_PROVIDER_RESPONSE")
        data = strict_json(raw)
        if not isinstance(data, dict):
            raise Failure("INVALID_PROVIDER_RESPONSE")
        return data, safe_headers, status

    def auth_smoke(self):
        data, headers, status = self._http("/api/v1/key")
        if not isinstance(data.get("data"), dict):
            raise Failure("AUTH_SCHEMA_INVALID")
        info = data["data"]
        return {"http_status": status, "rate_limit_headers": headers, "is_free_tier": info.get("is_free_tier"),
                "is_management_key": info.get("is_management_key"),
                "is_provisioning_key": info.get("is_provisioning_key"),
                "limit_exhausted": info.get("limit_remaining") == 0 if "limit_remaining" in info else None}


class Cell:
    def __init__(self, api, cell):
        self.api = api
        self.cell = cell

    def chat(self, stage, profile, instructions, contents, schema, *, max_tokens=1500,
             effort="low", input_limit=64_000, input_token_limit=None):
        if profile not in ("hydrogen", "neon") or not 1 <= max_tokens <= 16_384:
            raise Failure("CHAT_PROFILE_OR_LIMIT_NOT_ALLOWED")
        payload = {
            "messages": [{"role": "system", "content": instructions},
                         {"role": "user", "content": canonical(contents)}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "koa_" + re.sub(r"\W", "_", stage)[:48], "strict": True, "schema": schema,
            }},
            "max_tokens": max_tokens, "temperature": 0,
            "reasoning": {"effort": effort, "exclude": True}, "stream": False,
        }
        return self._perform(stage, profile, CHAT, payload, _decode_chat, max_tokens, input_limit,
                             input_token_limit=input_token_limit)

    def decide(self, stage, state, questions):
        if not 0 < len(questions) <= LIMITS["max_decision_questions"]:
            raise Failure("DECISION_QUESTION_LIMIT")
        expected = {"choice": dict, "score": list}
        if any(not q.get("instructions") or type(q.get("criteria")) is not expected.get(q.get("type"))
               or not 2 <= len(q["criteria"]) <= 255 for q in questions.values()):
            raise Failure("DECISION_QUESTION_SCHEMA_INVALID")
        payload = {"state": state, "questions": questions}
        return self._perform(stage, "decision", DECISIONS, payload,
                             lambda data: decode_decisions(data, questions), 0, 70_000)

    def _perform(self, stage, profile, endpoint, payload, decode, max_tokens, input_limit, *,
                 input_token_limit=None):
        spec = ROUTES[profile]
        payload["model"] = spec["model"]
        payload["provider"] = {
            "only": [spec["provider"]], "allow_fallbacks": False,
            "max_price": {"prompt": spec["input_per_million"], "completion": spec["output_per_million"],
                          "request": "0"},
        }
        if endpoint == CHAT:
            payload["provider"]["require_parameters"] = True
        body = canonical(payload).encode("utf-8")
        if len(body) + 1024 > input_limit:
            raise Failure("INPUT_BUDGET_EXHAUSTED")
        # Bytes plus framing conservatively bound text tokens. Decision reserves
        # the full advertised context while real shared-state usage is unverified.
        input_ceiling = DECISION_CONTEXT if endpoint == DECISIONS else len(body) + 1024
        maximum = (input_ceiling * Decimal(spec["input_per_million"])
                   + max_tokens * Decimal(spec["output_per_million"])) / 1_000_000
        journal = self.api.journal
        identity = digest({"endpoint": endpoint, "payload": payload, "canonical_slug": spec["canonical_slug"],
                           "input_ceiling": input_ceiling, "input_token_limit": input_token_limit})
        prior = journal.settled_stage(self.cell, stage, identity)
        if prior is not None:
            return prior

        while True:
            attempt = journal.reserve(self.cell, stage, identity, profile, maximum)
            if attempt is None:
                return journal.settled_stage(self.cell, stage, identity)
            start = time.perf_counter()
            meta = {}
            try:
                data, headers, status = self.api._http(endpoint, body)
                meta = _telemetry(data, profile)
                meta.update(http_status=status, rate_limit_headers=headers,
                            input_ceiling=input_ceiling, output_ceiling=max_tokens)
                if "error" in data:
                    raise Failure("PROVIDER_ERROR_RESPONSE")
                if not meta["returned_model"] or not meta["provider"] or meta["is_byok"]:
                    raise Failure("MODEL_PROVIDER_CONTRACT_MISMATCH")
                if profile == "decision" and any(type(meta[k]) is not int for k in ("input_tokens", "output_tokens")):
                    raise Failure("DECISION_USAGE_SCHEMA_MISMATCH")
                if (meta["input_tokens"] or 0) > input_ceiling or (profile != "decision" and
                        (meta["output_tokens"] or 0) > max_tokens):
                    raise Failure("PROVIDER_TOKEN_CEILING_VIOLATION")
                if input_token_limit is not None and (meta["input_tokens"] is None
                        or meta["input_tokens"] > input_token_limit):
                    raise Failure("ROLE_INPUT_TOKEN_LIMIT_UNVERIFIED")
                if (meta["output_tokens"] is not None and meta["reasoning_tokens"] is not None
                        and meta["reasoning_tokens"] > meta["output_tokens"]):
                    raise Failure("REASONING_USAGE_CONTRACT_MISMATCH")
                result = decode(data)
                # Serialize decoded JSON before storage and check escaped credentials too.
                if active_key() in canonical(result):
                    raise Failure("CREDENTIAL_IN_RESPONSE_CONTENT")
            except Failure as exc:
                retryable = exc.code == "TRANSPORT_FAILURE" or exc.status in (408, 429, 500, 502, 503, 504)
                has_retry = any(r["attempt"] > 0 for r in journal.rows(self.cell))
                retry = retryable and not has_retry and (exc.retry_after or 0) <= 10
                meta.update(error=exc.code, http_status=exc.status or meta.get("http_status"),
                            retry_after_seconds=exc.retry_after,
                            provider_hint=getattr(exc, "provider_hint", None),
                            latency_ms=round(1000 * (time.perf_counter() - start), 3))
                journal.finish(self.cell, stage, attempt, "retryable" if retry else "error", meta)
                if not retry:
                    raise
                time.sleep(exc.retry_after if exc.retry_after is not None else 1)
                continue
            meta["latency_ms"] = round(1000 * (time.perf_counter() - start), 3)
            journal.finish(self.cell, stage, attempt, "ok", meta, result)
            return result
