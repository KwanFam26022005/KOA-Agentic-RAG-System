"""Pinned transport with durable attempt evidence and bounded recovery."""
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import math
import re
import socket
from threading import Lock, Semaphore
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

from ev_arag.common import Failure, LIMITS, canonical, digest
from ev_arag.openrouter import (
    CHAT, DECISIONS, DECISION_CONTEXT, ERROR_HINTS, ORIGIN, ROUTES, Cell, Journal,
    OpenRouter, _bad_number, _nano, _strict_pairs, _telemetry, active_key,
)
from ev_arag.wire import array, check, obj, provider_schema
from evaluation import external, koa_score
from ev_arag import method, verification

REVISION = "t21r.transport.v1"
GAPS = {"hydrogen": 4.0, "neon": 2.0, "decision": 0.4}
SLOTS = {"hydrogen": 2, "neon": 2, "decision": 2}
COOLDOWN = 65
MAX_RETRY_AFTER = 120
TIMEOUT = 90
MAX_REPLY_BYTES = 4_000_000
TRANSIENT = {408, 429, 500, 502, 503, 504}
NETWORK = {"CONNECTION_TIMEOUT", "CONNECTION_FAILURE", "INTERRUPTED_RESPONSE"}
QUOTA = re.compile(r"insufficient (?:credit|balance)|billing limit|daily (?:quota|limit)|"
                   r"(?:quota|credits?|balance) (?:exhausted|depleted)|hard limit|quota_exceeded", re.I)
ID = re.compile(r"[A-Za-z0-9_.:-]{1,256}")


class Pacer:
    """Share provider pacing across all workers, including retries."""

    def __init__(self):
        self.slots = {name: Semaphore(count) for name, count in SLOTS.items()}
        self.next = dict.fromkeys(GAPS, 0.0)
        self.lock = Lock()

    def acquire(self, profile):
        self.slots[profile].acquire()
        while True:
            with self.lock:
                now = time.monotonic()
                wait = self.next[profile] - now
                if wait <= 0:
                    self.next[profile] = now + GAPS[profile]
                    return
            time.sleep(min(wait, 2))

    def release(self, profile, delay=0):
        if delay:
            with self.lock:
                self.next[profile] = max(self.next[profile], time.monotonic() + delay)
        self.slots[profile].release()


class EvidenceJournal(Journal):
    """One new approval ledger shared by qualification and the fresh run."""

    def __init__(self, path, cap):
        super().__init__(path, cap, "KOA-T21R-owner-approval")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS request_payloads (
                cell TEXT NOT NULL, stage TEXT NOT NULL, identity TEXT NOT NULL,
                endpoint TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (cell, stage)
            );
            CREATE TABLE IF NOT EXISTS raw_responses (
                cell TEXT NOT NULL, stage TEXT NOT NULL, attempt INTEGER NOT NULL, body TEXT,
                PRIMARY KEY (cell, stage, attempt)
            );
        """)

    def bind_request(self, cell, stage, identity, endpoint, body):
        self.db.execute("INSERT OR IGNORE INTO request_payloads VALUES (?,?,?,?,?)",
                        (cell, stage, identity, endpoint, body.decode("utf-8")))
        recorded = self.db.execute("SELECT identity FROM request_payloads WHERE cell=? AND stage=?",
                                   (cell, stage)).fetchone()
        if recorded["identity"] != identity:
            raise Failure("OBSERVATION_INPUT_CHANGED")

    def finish_attempt(self, cell, stage, attempt, status, metadata, result, raw):
        with self.transaction():
            row = self.db.execute("SELECT reserve,status FROM calls WHERE cell=? AND stage=? AND attempt=?",
                                  (cell, stage, attempt)).fetchone()
            if row is None or row["status"] != "reserved":
                raise Failure("RESERVATION_ALREADY_FINALIZED")
            actual = metadata.get("billed_usd")
            charge = row["reserve"] if actual is None else _nano(actual)
            exceeded = charge > row["reserve"]
            if exceeded:
                status, result = "error", None
                metadata.update(underlying_error=metadata.get("error"), error="PROVIDER_CHARGE_EXCEEDS_RESERVATION")
            self.db.execute("INSERT INTO raw_responses VALUES (?,?,?,?)", (cell, stage, attempt, raw))
            self.db.execute("""UPDATE calls SET status=?,charged=?,metadata=?,result=?
                               WHERE cell=? AND stage=? AND attempt=?""",
                            (status, charge, canonical(metadata),
                             canonical(result) if result is not None else None,
                             cell, stage, attempt))
        if exceeded:
            raise Failure("PROVIDER_CHARGE_EXCEEDS_RESERVATION")

    def reconcile_interrupted(self):
        """Called under the process writer lock, before starting any workers."""
        with self.transaction():
            pending = self.db.execute("SELECT * FROM calls WHERE status='reserved'").fetchall()
            for row in pending:
                used = self.db.execute("SELECT 1 FROM calls WHERE cell=? AND attempt>0",
                                       (row["cell"],)).fetchone()
                self.db.execute("UPDATE calls SET status=?,metadata=? WHERE cell=? AND stage=? AND attempt=?",
                                ("error" if used else "retryable", canonical({
                                    "error": "INTERRUPTED_DISPATCH_UNKNOWN", "cost_metadata": "unresolved",
                                    "reconciled_with_exclusive_writer_lock": True, "validation": "not_reached",
                                }), row["cell"], row["stage"], row["attempt"]))
        return len(pending)

    def last_attempt(self, cell, stage):
        return self.db.execute("SELECT * FROM calls WHERE cell=? AND stage=? ORDER BY attempt DESC LIMIT 1",
                               (cell, stage)).fetchone()


def _retry_after(headers):
    value = headers.get("Retry-After", "").strip()
    if value.isascii() and value.isdigit() and len(value) <= 10:
        return int(value)
    try:
        end = parsedate_to_datetime(value)
        return max(0, math.ceil((end - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return None


def _sanitize(value, key):
    text = str(value).replace(key, "[redacted]") if key else str(value)
    text = re.sub(r"(?i)\b(?:Bearer\s+|sk-or-v1-)[A-Za-z0-9._-]+", "[redacted]", text)
    text = re.sub(r"(?i)(?:api[_-]?key|authorization|token)\s*[:=]\s*[\"']?[A-Za-z0-9._-]{12,}",
                  "[redacted]", text)
    return " ".join(text.split())[:1200]


def _diagnostics(data, key):
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return {}
    result = {name: _sanitize(error[name], key) for name in ("code", "message", "type")
              if isinstance(error.get(name), (str, int))}
    metadata = error.get("metadata")
    if isinstance(metadata, dict):
        for field in ("provider_name", "error_type", "code", "raw"):
            if field in metadata and metadata[field] is not None:
                result[field] = _sanitize(metadata[field], key)
    return result


def _effective_error(data, status, key):
    body = _diagnostics(data, key)
    apparent = body.get("code", "")
    status_code = status
    if status == 200:
        status_code = int(apparent) if re.fullmatch(r"[45]\d{2}", apparent) else None
    if status_code == 429 and QUOTA.search(canonical(body)):
        code = "PROVIDER_QUOTA_EXHAUSTED"
    else:
        code = "HTTP_" + str(status_code) if status_code is not None else "PROVIDER_ERROR_RESPONSE"
    hint = next((label for search, label in ERROR_HINTS if search in canonical(body).casefold()), None)
    return Failure(code, status=status_code), body, hint


class HardenedRouter(OpenRouter):
    def __init__(self, journal, pacer, *, opener=None):
        super().__init__(journal, opener=opener, timeout=TIMEOUT)
        self.pacer = pacer

    def for_cell(self, cell):
        return HardenedCell(self, cell)

    def exchange(self, endpoint, body):
        key = active_key()
        request = Request(ORIGIN + endpoint, data=body, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json", "X-OpenRouter-Title": "KOA Task 21R",
        })
        try:
            try:
                response = self.opener.open(request, timeout=self.timeout)
            except HTTPError as error:
                response = error
            with response as res:
                status = res.code
                raw = res.read(MAX_REPLY_BYTES + 1)
                headers = res.headers
        except URLError as exc:
            code = "CONNECTION_TIMEOUT" if isinstance(exc.reason, TimeoutError) else "CONNECTION_FAILURE"
            raise Failure(code) from None
        except (TimeoutError, socket.timeout):
            raise Failure("CONNECTION_TIMEOUT") from None
        except HTTPException:
            raise Failure("INTERRUPTED_RESPONSE") from None
        except OSError:
            raise Failure("CONNECTION_FAILURE") from None
        allowed = ("x-request-id", "x-openrouter-request-id", "cf-ray", "x-ratelimit-limit",
                   "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after")
        safe_headers = {name: _sanitize(headers[name], key) for name in allowed if name in headers}
        return status, raw, safe_headers, _retry_after(headers)


def judge_output_cap(original_cap):
    # The original large packet used 8450 tokens before a stop was available.
    return min(16_384, original_cap + 3500)


def _closed_schema(schema):
    kind = schema.get("type") if isinstance(schema, dict) else None
    if kind == "object":
        properties = schema.get("properties")
        if (set(schema) != {"type", "properties", "required", "additionalProperties"} or
                not isinstance(properties, dict) or not isinstance(schema["required"], list) or
                any(not isinstance(k, str) for k in schema["required"]) or
                sorted(schema["required"]) != sorted(properties) or schema["additionalProperties"] is not False):
            raise Failure("REQUEST_SCHEMA_UNSUPPORTED")
        for child in properties.values():
            _closed_schema(child)
    elif kind == "array" and set(schema) == {"type", "items"}:
        _closed_schema(schema["items"])
    elif kind in {"string", "integer", "boolean"} and set(schema) == {"type"}:
        return
    elif kind == "string" and set(schema) == {"type", "enum"}:
        values = schema["enum"]
        if not isinstance(values, list) or not values or any(type(x) is not str for x in values):
            raise Failure("REQUEST_SCHEMA_UNSUPPORTED")
        if len(set(values)) != len(values):
            raise Failure("REQUEST_SCHEMA_UNSUPPORTED")
    else:
        raise Failure("REQUEST_SCHEMA_UNSUPPORTED")


def _decision_request(state, questions):
    if not isinstance(state, dict) or not isinstance(questions, dict):
        raise Failure("DECISION_REQUEST_SHAPE_INVALID")
    if not 1 <= len(questions) <= LIMITS["max_decision_questions"]:
        raise Failure("DECISION_QUESTION_LIMIT")
    for name, question in questions.items():
        if not isinstance(name, str) or not ID.fullmatch(name) or not isinstance(question, dict):
            raise Failure("DECISION_QUESTION_SCHEMA_INVALID")
        criteria = question.get("criteria")
        kind = question.get("type")
        expected = {"choice": dict, "score": list}.get(kind) if isinstance(kind, str) else None
        if (question.keys() != {"type", "instructions", "criteria"} or type(criteria) is not expected
                or not isinstance(question["instructions"], str) or not question["instructions"].strip()
                or not 2 <= len(criteria) <= 255):
            raise Failure("DECISION_QUESTION_SCHEMA_INVALID")
        if kind == "choice" and any(not isinstance(key, str) or not ID.fullmatch(key) for key in criteria):
            raise Failure("DECISION_CHOICE_ID_INVALID")
        values = criteria.values() if kind == "choice" else criteria
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise Failure("DECISION_CRITERION_TEXT_INVALID")


def _application_schema(stage, contents):
    if stage in {"external_v0", "external_neon"}:
        return external.OUTPUT
    if stage.endswith(("_planner", "_draft", "_deep")):
        return {"planner": method.PLAN, "draft": method.DRAFT,
                "deep": obj(observations=array(verification.DEEP_ROW, 8, 1))}[stage.rsplit("_", 1)[1]]
    if stage.endswith("_decompose"):
        ids = contents["draft_paragraphs"]
        if list(ids) != [f"U{i + 1}" for i in range(len(ids))] or not 0 < len(ids) <= LIMITS["verification_units"]:
            raise Failure("DECOMPOSITION_REQUEST_IDS_INVALID")
        return obj(units=obj(**dict.fromkeys(ids, method.DECOMPOSITION_UNIT)))
    if stage == koa_score.JUDGE_STAGE:
        return koa_score.SCHEMA
    return None


def _native_fields(data):
    answers = data.get("answers")
    if not isinstance(answers, dict):
        return
    for row in answers.values():
        if isinstance(row, dict) and row.get("confidence") is not None:
            number = row["confidence"]
            if type(number) not in (float, int) or not 0 <= number <= 1:
                raise Failure("DECISION_CONFIDENCE_INVALID")


def _finish_metadata(data):
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return {}
    return {name: choices[0][name] for name in ("finish_reason", "native_finish_reason")
            if isinstance(choices[0].get(name), str) and ID.fullmatch(choices[0][name])}


def strict_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=_strict_pairs, parse_constant=_bad_number)
    except Failure:
        raise
    except (ValueError, UnicodeError):
        raise Failure("INVALID_PROVIDER_JSON") from None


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


class HardenedCell(Cell):
    def decide(self, stage, state, questions):
        _decision_request(state, questions)
        return super().decide(stage, state, questions)

    def _prepare(self, stage, profile, endpoint, payload, max_tokens, input_limit, input_token_limit):
        spec = ROUTES[profile]
        payload["model"] = spec["model"]
        payload["provider"] = {
            "only": [spec["provider"]], "allow_fallbacks": False,
            "max_price": {"prompt": spec["input_per_million"], "completion": spec["output_per_million"],
                          "request": "0"},
        }
        local_schema = None
        if endpoint == CHAT:
            if profile not in {"hydrogen", "neon"}:
                raise Failure("REQUEST_ENDPOINT_MODEL_MISMATCH")
            payload["provider"]["require_parameters"] = True
            schema = payload["response_format"]["json_schema"]["schema"]
            _closed_schema(schema)
            contents = strict_json(payload["messages"][1]["content"])
            local_schema = _application_schema(stage, contents)
            if local_schema is not None and provider_schema(local_schema) != schema:
                raise Failure("REQUEST_LOCAL_SCHEMA_VERSION_MISMATCH")
            if stage == koa_score.JUDGE_STAGE:
                max_tokens = payload["max_tokens"] = judge_output_cap(max_tokens)
        elif endpoint != DECISIONS or profile != "decision":
            raise Failure("REQUEST_ENDPOINT_MODEL_MISMATCH")
        body = canonical(payload).encode("utf-8")
        if len(body) + 1024 > input_limit:
            raise Failure("INPUT_BUDGET_EXHAUSTED")
        input_ceiling = DECISION_CONTEXT if endpoint == DECISIONS else len(body) + 1024
        maximum = (input_ceiling * Decimal(spec["input_per_million"])
                   + max_tokens * Decimal(spec["output_per_million"])) / 1_000_000
        identity = digest({"runtime": REVISION, "endpoint": endpoint, "payload": payload,
                           "canonical_slug": spec["canonical_slug"], "input_ceiling": input_ceiling,
                           "declared_input_token_limit": input_token_limit})
        return body, identity, local_schema, input_ceiling, max_tokens, maximum

    def _perform(self, stage, profile, endpoint, payload, decode, max_tokens, input_limit, *,
                 input_token_limit=None):
        body, identity, local_schema, input_ceiling, max_tokens, reserve = self._prepare(
            stage, profile, endpoint, payload, max_tokens, input_limit, input_token_limit)
        key = active_key()
        if key.encode() in body:
            raise Failure("CREDENTIAL_IN_REQUEST_CONTENT")
        journal = self.api.journal
        journal.bind_request(self.cell, stage, identity, endpoint, body)
        while True:
            prior = journal.settled_stage(self.cell, stage, identity)
            if prior is not None:
                return prior
            last = journal.last_attempt(self.cell, stage)
            if last is not None:
                at = json.loads(last["metadata"]).get("retry_at_epoch", 0)
                time.sleep(max(0, at - time.time()))
            self.api.pacer.acquire(profile)
            cooldown = 0
            try:
                attempt = journal.reserve(self.cell, stage, identity, profile, reserve)
                if attempt is None:
                    return journal.settled_stage(self.cell, stage, identity)
                outcome, meta, result, raw, error, cooldown = self._attempt(
                    endpoint, body, profile, decode, local_schema, input_ceiling, max_tokens,
                    input_token_limit, key, journal.rows(self.cell), attempt)
                journal.finish_attempt(self.cell, stage, attempt, outcome, meta, result, raw)
            finally:
                self.api.pacer.release(profile, cooldown)
            if outcome == "ok":
                return result
            if outcome == "error":
                raise error

    def _attempt(self, endpoint, body, profile, decode, local_schema, input_ceiling, max_tokens,
                 input_token_limit, key, history, attempt):
        now = time.perf_counter()
        meta = {
            "runtime": REVISION, "endpoint": endpoint, "request_bytes": len(body),
            "input_ceiling": input_ceiling, "output_ceiling": max_tokens,
            "billed_usd": None, "cost_metadata": "unresolved", "validation": "not_reached",
        }
        error = result = saved_raw = retry_after = None
        cooldown = 0
        try:
            status, raw, headers, retry_after = self.api.exchange(endpoint, body)
            meta.update(http_status=status, response_headers=headers, response_bytes=len(raw))
            if len(raw) > MAX_REPLY_BYTES:
                raise Failure("UNSAFE_PROVIDER_RESPONSE", status=status)
            contains_key = key.encode() in raw
            if status == 200 and not contains_key:
                saved_raw = raw.decode("utf-8", errors="replace")
            try:
                data = strict_json(raw)
            except Failure:
                if status == 200:
                    raise
                data = None
                meta["sanitized_error_body"] = _sanitize(raw[:2000].decode("utf-8", errors="replace"), key)
            if isinstance(data, dict):
                meta.update(_telemetry(data, profile), **_finish_metadata(data))
                meta["cost_metadata"] = "provider_reported" if meta["billed_usd"] is not None else "unresolved"
            if status != 200 or isinstance(data, dict) and data.get("error") is not None:
                error, sanitized, hint = _effective_error(data, status, key)
                meta.update(provider_error_code=sanitized.get("code"), provider_hint=hint,
                            sanitized_error_body=sanitized or meta.get("sanitized_error_body"))
                saved_raw = None
                raise error
            if not isinstance(data, dict):
                raise Failure("INVALID_PROVIDER_RESPONSE")
            if contains_key or key in json.dumps(data, ensure_ascii=False):
                saved_raw = None
                raise Failure("CREDENTIAL_IN_RESPONSE_CONTENT")
            if not meta["returned_model"] or not meta["provider"] or meta["is_byok"]:
                raise Failure("MODEL_PROVIDER_CONTRACT_MISMATCH")
            if ((meta["input_tokens"] or 0) > input_ceiling or
                    endpoint == CHAT and (meta["output_tokens"] or 0) > max_tokens):
                raise Failure("PROVIDER_TOKEN_CEILING_VIOLATION")
            if input_token_limit is not None and (meta["input_tokens"] is None
                                                   or meta["input_tokens"] > input_token_limit):
                raise Failure("ROLE_INPUT_TOKEN_LIMIT_UNVERIFIED")
            if (meta["output_tokens"] is not None and meta["reasoning_tokens"] is not None
                    and meta["reasoning_tokens"] > meta["output_tokens"]):
                raise Failure("REASONING_USAGE_CONTRACT_MISMATCH")
            if endpoint == DECISIONS:
                _native_fields(data)
            result = _decode_chat(data) if endpoint == CHAT else decode(data)
            if local_schema is not None:
                check(result, local_schema)
            if key in canonical(result):
                saved_raw = None
                raise Failure("CREDENTIAL_IN_RESPONSE_CONTENT")
            meta["validation"] = "passed_native_contract" if endpoint == DECISIONS else "passed_chat_schema"
        except Failure as exc:
            error = exc
            if exc.code == "CHAT_COMPLETION_INCOMPLETE" and (
                    meta.get("finish_reason") == "length" or meta.get("output_tokens") == max_tokens):
                error = Failure("CHAT_OUTPUT_TRUNCATED", status=200)
            can_retry = error.code in NETWORK or error.code.startswith("HTTP_") and error.status in TRANSIENT
            if error.code == "HTTP_429":
                cooldown = max(COOLDOWN, retry_after or 0)
            used_retry = any(row["attempt"] > 0 for row in history)
            retry = can_retry and attempt == 0 and not used_retry and (retry_after or 0) <= MAX_RETRY_AFTER
            delay = max(cooldown, retry_after or 0, 2) if retry else 0
            meta.update(error=error.code, effective_error_status=error.status,
                        retry_after_seconds=retry_after, retry_delay_seconds=delay,
                        retry_at_epoch=time.time() + delay if retry else None,
                        validation="failed" if meta.get("http_status") == 200 else "not_reached")
        else:
            retry = False
        counts_present = meta.get("input_tokens") is not None and meta.get("output_tokens") is not None
        if counts_present:
            spec = ROUTES[profile]
            estimate = (Decimal(str(meta["input_tokens"])) * Decimal(spec["input_per_million"])
                        + Decimal(str(meta["output_tokens"])) * Decimal(spec["output_per_million"])) / 1_000_000
            meta["locally_estimated_usd"] = float(estimate)
        meta["latency_ms"] = round(1000 * (time.perf_counter() - now), 3)
        return ("retryable" if retry else "error" if error else "ok", meta,
                None if error else result, saved_raw, error, cooldown)
