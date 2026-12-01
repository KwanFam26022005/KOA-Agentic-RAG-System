"""Replay fresh runtime and scoring from durable responses without paid calls."""
from contextlib import closing
import json
import sqlite3

from ev_arag.common import Failure, canonical, digest, file_hash, read_jsonl
from ev_arag.openrouter import CHAT
from ev_arag.retrieval import MiniLM
from ev_arag.wire import check
from evaluation import external, koa_score
from evaluation.infra import Checkpoints, LockedRetriever, read
from evaluation.reporting import reproduce_transport

from . import comparison, koa_runtime, transport
from .runner import ROOT, TASK, koa_references, planned_inputs, verify_original


class RecordedRouter:
    def __init__(self, db):
        self.db = db
        self.seen = set()
        self.redecoded = 0

    def for_cell(self, cell):
        return RecordedCell(self, cell)


class RecordedCell(transport.HardenedCell):
    def _perform(self, stage, profile, endpoint, payload, decode, max_tokens, input_limit, *, input_token_limit=None):
        body, identity, schema, *_ = self._prepare(
            stage, profile, endpoint, payload, max_tokens, input_limit, input_token_limit)
        db = self.api.db
        key = (self.cell, stage)
        evidence = db.execute("SELECT * FROM request_payloads WHERE cell=? AND stage=?", key).fetchone()
        if evidence is None:
            raise Failure("OFFLINE_REQUEST_PAYLOAD_NOT_RECORDED")
        if (evidence["identity"], evidence["endpoint"], evidence["payload"]) != (
                identity, endpoint, body.decode("utf-8")):
            raise Failure("REPLAY_REQUEST_IDENTITY_CHANGED")
        row = db.execute("""SELECT c.*, r.body AS response FROM calls c
                            LEFT JOIN raw_responses r USING(cell, stage, attempt)
                            WHERE cell=? AND stage=? ORDER BY attempt DESC LIMIT 1""", key).fetchone()
        if row is None or row["identity"] != identity:
            raise Failure("REPLAY_ATTEMPT_NOT_RECORDED")
        self.api.seen.add(key)
        if row["status"] == "error":
            meta = json.loads(row["metadata"])
            raise Failure(meta["error"], status=meta.get("http_status"))
        if row["status"] != "ok" or row["response"] is None:
            raise Failure("NO_SETTLED_RESPONSE_FOR_REPLAY")
        raw = transport.strict_json(row["response"])
        parsed = transport._decode_chat(raw) if endpoint == CHAT else decode(raw)
        if schema is not None:
            check(parsed, schema)
        if canonical(parsed) != row["result"]:
            raise Failure("STORED_DECODED_RESPONSE_CHANGED")
        self.api.redecoded += 1
        return parsed


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in value.items() if k not in {"wall_ms", "session_wall_ms", "usage"}}
    if isinstance(value, (list, tuple)):
        return [stable(item) for item in value]
    return value


def _predictions(run, protocol_sha, namespace, planned, identity=None):
    target = run / f"{namespace}_predictions.jsonl"
    receipt = read(run / f"{namespace}_execution.json")
    identity = identity or protocol_sha
    if receipt["predictions_sha256"] != file_hash(target) or receipt["protocol_lock_sha256"] != identity:
        raise Failure("SEALED_PREDICTION_FILE_CHANGED")
    rows = read_jsonl(target)
    ids = [row.get("id") or row["blind_id"] for row in planned]
    indexed = {row["id"]: row for row in rows}
    if ([row["id"] for row in rows] != [key for key in ids if key in indexed]
            or len(indexed) != len(rows) or receipt["missing_ids"] != [key for key in ids if key not in indexed]):
        raise Failure("SEALED_PREDICTION_ROSTER_CHANGED")
    checkpoints = Checkpoints(run / "checkpoints" / namespace, identity)
    if any(checkpoints.get(key) != row for key, row in indexed.items()):
        raise Failure("SEALED_CHECKPOINT_DIFFERS_FROM_EXPORT")
    return rows


def replay(run):
    protocol = read(run / "protocol.json")
    protocol_sha = file_hash(run / "protocol.json")
    planned = planned_inputs()
    source_checks = verify_original(planned)
    if source_checks != protocol["task21_inputs"]:
        raise Failure("REPLAY_ORIGINAL_BINDINGS_CHANGED")
    if any(file_hash(TASK / path) != expected for path, expected in protocol["t21r_code"].items()):
        raise Failure("REPLAY_CODE_HASH_CHANGED")
    if (digest(read(run / "catalog.json")) != protocol["catalog_sha256"]
            or digest(read(run / "budget_forecast.json")) != protocol["forecast_sha256"]
            or file_hash(run / "live_qualification.json") != protocol["qualification_receipt_sha256"]):
        raise Failure("REPLAY_ADMISSION_EVIDENCE_CHANGED")
    med = _predictions(run, protocol_sha, "external", planned["external"])
    koa = _predictions(run, protocol_sha, "koa", planned["koa"])
    packets, mapping = koa_score.build_packets(koa, koa_references())
    if canonical(packets) != canonical(read_jsonl(run / "koa_blinded_packets.jsonl")) or mapping != read(run / "koa_blind_mapping.json"):
        raise Failure("REPLAY_BLINDED_PACKETS_CHANGED")
    judges = _predictions(run, protocol_sha, "koa-judge", packets, digest([protocol_sha, packets, mapping]))
    checked_rows = {"external": 0, "koa": 0, "koa-judge": 0}
    failures = []
    retriever = LockedRetriever(MiniLM())
    with closing(sqlite3.connect((run / "openrouter.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        api = RecordedRouter(db)
        med_inputs = {row["id"]: row for row in planned["external"]}
        koa_inputs = {row["id"]: row for row in planned["koa"]}
        by_packet = {row["blind_id"]: row for row in packets}
        for phase, rows, apply, keys in (
            ("external", med, lambda row: external.run_case(api.for_cell("external/" + row["id"]),
                                                          med_inputs[row["id"]]), ("arms", "escalated", "escalation_reason")),
            ("koa", koa, lambda row: koa_runtime.run_case(api, retriever, koa_inputs[row["id"]]),
             ("id", "question", "outputs", "shared", "traces", "standalone_stages", "draft_identity")),
            ("koa-judge", judges, lambda row: {"rating": koa_score.judge(
                api.for_cell("koa-judge/" + row["id"]), by_packet[row["id"]])}, ("rating",)),
        ):
            for expected in rows:
                try:
                    observed = apply(expected)
                except Failure as exc:
                    if expected.get("error") == exc.code:
                        checked_rows[phase] += 1
                    else:
                        failures.append({"phase": phase, "id": expected["id"], "error": exc.code})
                    continue
                projection = {key: observed.get(key) for key in keys}
                if stable(projection) != stable({key: expected.get(key) for key in keys}):
                    failures.append({"phase": phase, "id": expected["id"], "error": "RUNTIME_REPLAY_MISMATCH"})
                else:
                    checked_rows[phase] += 1
        original_response_ids = {x.get("response_id") for x in comparison.ledger_records() if x.get("response_id")}
        paid_rows = [row for row in comparison.ledger_records(run) if not row["cell"].startswith("qualification/")]
        primary_response_ids = {row["response_id"] for row in paid_rows if row.get("response_id")}
        stage_keys = {(row["cell"], row["stage"]) for row in paid_rows}
        if api.seen != stage_keys:
            failures.append({"error": "NOT_ALL_PRIMARY_ATTEMPTS_ACCOUNTED_FOR_IN_REPLAY",
                             "unseen_request_stages": sorted(stage_keys - api.seen)})
        if original_response_ids & primary_response_ids:
            failures.append({"error": "PRIMARY_RESPONSE_IDS_OVERLAP_ORIGINAL"})
        cap = db.execute("SELECT cap FROM approval").fetchone()[0]
        charge, pending = db.execute("SELECT SUM(charged), SUM(status='reserved') FROM calls").fetchone()
        if not charge <= cap or pending:
            failures.append({"error": "LEDGER_OPEN_OR_EXCEEDS_CAP"})
        raw_checks = {
            "redecoded_successful_primary_stage_responses": api.redecoded,
            "matched_primary_request_stages": len(api.seen),
            "primary_response_ids_checked": len(primary_response_ids),
        }
    hashes = reproduce_transport()
    return {
        "status": "passed" if not failures else "failed", "paid_requests_for_reproduction": 0,
        "original_bound_files": len(source_checks), "original_aggregate_sha256s": hashes,
        "checked_rows": checked_rows, "raw_replay": raw_checks, "errors": failures,
        "limits": "The same recorded observations and frozen MiniLM are used for replay. Absolute timings are observations "
                  "in the artifact and excluded from the runtime-state equality comparison.",
    }
