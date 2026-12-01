from contextlib import closing
from email.message import Message
from io import BytesIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from ev_arag.common import Failure, canonical, read_jsonl
from ev_arag.method import DRAFT
from ev_arag.wire import obj, STR, choice, provider_schema
from evaluation import external, koa_score
from evaluation.infra import Checkpoints
from evaluation.koa import replay_dependency

from . import koa_runtime, qualification, runner, transport


class Exchange:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.bodies = []

    def open(self, request, *, timeout):
        assert timeout == transport.TIMEOUT
        self.bodies.append(json.loads(request.data))
        response = next(self.replies)
        if isinstance(response, BaseException):
            raise response
        buf = BytesIO(response if isinstance(response, bytes) else canonical(response).encode())
        buf.code, buf.headers = 200, Message()
        return buf


class NoWait:
    def __init__(self):
        self.delays = []

    def acquire(self, _):
        pass

    def release(self, _, delay):
        self.delays.append(delay)


def chat(content='{"result":"valid"}', reason="stop", tokens=12, bill=.001):
    return {
        "id": "gen-fixture", "provider": "Google AI Studio", "model": "google/gemini-4-hydrogen",
        "choices": [{"finish_reason": reason, "native_finish_reason": reason, "message": {"content": content}}],
        "usage": {"prompt_tokens": 18, "completion_tokens": tokens,
                  "completion_tokens_details": {"reasoning_tokens": min(7, tokens)}, "cost": bill},
    }


def native(answers):
    return {"id": "dec-fixture", "provider": "Google AI Studio", "model": "google/gemini-decision-1",
            "answers": answers, "usage": {"input_tokens": 5, "output_tokens": 0, "cost": .0000005}}


def http(status, message, *, retry_after=None, code=None):
    headers = Message()
    headers["X-Request-ID"] = "fixture-request"
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return HTTPError(transport.ORIGIN, status, message, headers,
                     BytesIO(canonical({"error": {"code": code or status, "message": message}}).encode()))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test-secret-private")
    monkeypatch.setattr(transport.time, "sleep", lambda _: None)
    with closing(transport.EvidenceJournal(tmp_path / "ledger.sqlite", 1)) as journal:
        def make(*replies):
            exchange, pacing = Exchange(replies), NoWait()
            cell = transport.HardenedRouter(journal, pacing, opener=exchange).for_cell("sample")
            return cell, exchange, pacing

        yield journal, make


def call(cell, *, stage="synthetic", schema=None):
    return cell.chat(stage, "hydrogen", "Inspect the fixture.", {"question": "a focused simulation"},
                     schema or obj(result=STR), max_tokens=384)


def test_http400_preserves_evidence_and_never_resubmits(setup):
    journal, make = setup
    cell, exchange, _ = make(http(400, "Schema is too complex. Bearer sk-or-v1-test-secret-private"))
    with pytest.raises(Failure, match="HTTP_400"):
        call(cell)
    [entry] = journal.telemetry()
    assert len(exchange.bodies) == 1
    assert entry["provider_hint"] == "STRUCTURED_SCHEMA_TOO_COMPLEX"
    assert entry["provider_error_code"] == "400"
    assert entry["response_headers"]["x-request-id"] == "fixture-request"
    assert "sk-or-v1-" not in canonical(entry)
    assert entry["accounted_usd"] == entry["reserved_usd"]


@pytest.mark.parametrize("response,code", [
    (http(429, "daily quota exhausted"), "PROVIDER_QUOTA_EXHAUSTED"),
    (http(429, "Too many requests", retry_after=121), "HTTP_429"),
    (http(403, "Missing access"), "HTTP_403"),
])
def test_permanent_or_out_of_window_errors_are_terminal(setup, response, code):
    journal, make = setup
    cell, exchange, _ = make(response)
    with pytest.raises(Failure, match=code):
        call(cell)
    assert len(exchange.bodies) == len(journal.rows()) == 1


@pytest.mark.parametrize("response,code", [
    (http(429, "Too many requests", retry_after=70), "HTTP_429"),
    (http(503, "Unavailable"), "HTTP_503"),
    (URLError(TimeoutError()), "CONNECTION_TIMEOUT"),
    ({"error": {"code": 502, "message": "upstream unavailable"}}, "HTTP_502"),
])
def test_transient_error_recovers_identical_request(setup, response, code):
    journal, make = setup
    cell, exchange, pacing = make(response, chat())
    assert call(cell) == {"result": "valid"}
    before, after = journal.telemetry()
    assert before["error"] == code and before["status"] == "retryable"
    assert after["status"] == "ok" and after["attempt"] == 1
    assert exchange.bodies[0] == exchange.bodies[1]
    if code == "HTTP_429":
        assert pacing.delays[0] == before["retry_delay_seconds"] == 70
    assert call(cell) == {"result": "valid"}
    assert len(exchange.bodies) == 2


def test_single_budgeted_retry_applies_across_matched_stages(setup):
    journal, make = setup
    cell, exchange, _ = make(http(503, "Temporary"), chat(), http(503, "Temporary"))
    call(cell)
    with pytest.raises(Failure, match="HTTP_503"):
        call(cell, stage="other")
    assert len(exchange.bodies) == 3
    assert journal.telemetry()[-1]["status"] == "error"


@pytest.mark.parametrize("reply,code", [
    (b"malformed", "INVALID_PROVIDER_JSON"),
    (chat('{"result":"a","result":"b"}'), "DUPLICATE_JSON_KEY"),
    (chat('{"paragraphs":[false]}'), "STRUCTURED_OUTPUT_TYPE_OR_VALUE_MISMATCH"),
    (chat("", "length", 384), "CHAT_OUTPUT_TRUNCATED"),
])
def test_invalid_structured_output_is_not_a_prediction(setup, reply, code):
    journal, make = setup
    cell, exchange, _ = make(reply)
    with pytest.raises(Failure, match=code):
        call(cell, stage="draft01_draft", schema=provider_schema(DRAFT)) if code.startswith("STRUCTURED") else call(cell)
    assert len(exchange.bodies) == 1
    assert journal.rows()[0]["result"] is None
    if code == "CHAT_OUTPUT_TRUNCATED":
        assert journal.telemetry()[0]["finish_reason"] == "length"


def test_schema_unsupported_is_rejected_before_dispatch(setup):
    journal, make = setup
    cell, exchange, _ = make()
    with pytest.raises(Failure, match="REQUEST_SCHEMA_UNSUPPORTED"):
        call(cell, schema={"type": "array", "items": STR, "maxItems": 8})
    assert not exchange.bodies and not journal.rows()


def test_judge_tokens_only_change_the_wire_budget(setup):
    _, make = setup
    cell, exchange, _ = make(chat())
    packet = koa_score.synthetic_packet()
    with pytest.raises(Failure, match="STRUCTURED_OUTPUT_FIELDS_MISMATCH"):
        koa_score.judge(cell, packet)
    [payload] = exchange.bodies
    assert payload["max_tokens"] == transport.judge_output_cap(2600 + 1300 * len(packet["answers"])
                                                               + 325 * len(packet["bundles"]))
    assert payload["messages"][0]["content"] == koa_score.JUDGE


@pytest.mark.parametrize("answers,code", [
    ({}, "DECISION_ANSWER_KEYS_MISMATCH"),
    ({"wrong": {"type": "choice", "choice": "x"}}, "DECISION_ANSWER_KEYS_MISMATCH"),
    ({"rel": {"type": "choice", "choice": "z"}}, "DECISION_CHOICE_NOT_ALLOWED"),
    ({"rel": {"type": "choice", "choice": "x", "confidence": 15}}, "DECISION_CONFIDENCE_INVALID"),
])
def test_missing_or_invalid_native_decision_does_not_default(setup, answers, code):
    _, make = setup
    cell, exchange, _ = make(native(answers))
    with pytest.raises(Failure, match=code):
        cell.decide("native", {"data": "example"}, {"rel": choice("Judge evidence.", x="one", y="two")})
    assert len(exchange.bodies) == 1


def test_native_bad_question_and_duplicate_response_ids(setup):
    _, make = setup
    duplicate = b'{"answers":{"rel":{},"rel":{}}}'
    cell, exchange, _ = make(duplicate)
    q = choice("Judge evidence.", x="one", y="two")
    with pytest.raises(Failure, match="DECISION_QUESTION_SCHEMA_INVALID"):
        cell.decide("native", {"data": "example"}, {"bad name": q})
    assert not exchange.bodies
    with pytest.raises(Failure, match="DUPLICATE_JSON_KEY"):
        cell.decide("native", {"data": "example"}, {"rel": q})


def test_missing_cost_and_interrupted_request_keep_reservation(setup):
    journal, make = setup
    assert journal.reserve("sample", "interrupt", "id", "hydrogen", .005) == 0
    assert journal.reconcile_interrupted() == 1
    assert journal.telemetry()[0]["accounted_usd"] == .005
    assert journal.settled_stage("sample", "interrupt", "id") is None
    cell, _, _ = make(chat(bill=None))
    assert call(cell) == {"result": "valid"}
    item = journal.telemetry()[-1]
    assert item["cost_metadata"] == "unresolved" and item["locally_estimated_usd"] > 0
    assert item["accounted_usd"] == item["reserved_usd"]


def test_budget_guard_and_request_identity(setup, tmp_path):
    journal, make = setup
    cell, exchange, _ = make(chat())
    call(cell)
    with pytest.raises(Failure, match="OBSERVATION_INPUT_CHANGED"):
        cell.chat("synthetic", "hydrogen", "Different request.", {}, obj(result=STR))
    assert len(exchange.bodies) == 1
    with closing(transport.EvidenceJournal(tmp_path / "small.sqlite", .000001)) as small:
        exchange = Exchange([])
        cell = transport.HardenedRouter(small, NoWait(), opener=exchange).for_cell("sample")
        with pytest.raises(Failure, match="BUDGET_EXHAUSTED"):
            call(cell)
        assert not exchange.bodies


def test_checkpoints_seal_and_verify(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-secret-value")
    checkpoint = Checkpoints(tmp_path, "protocol")
    checkpoint.put("x", {"status": "OK"})
    assert checkpoint.get("x") == {"status": "OK"}
    with pytest.raises(Failure, match="TASK21_CHECKPOINT_IDENTITY_MISMATCH"):
        Checkpoints(tmp_path, "new-protocol").get("x")


def test_public_runtime_rejects_reference_data_before_requests():
    with pytest.raises(Failure, match="EXTERNAL_INPUT_FIELDS_MISMATCH"):
        external.payload({"id": "x", "claim": "text", "evidence": "evidence", "gold_label": "SUPPORT"})
    with pytest.raises(Failure, match="KOA_RUNTIME_REQUIRES_PUBLIC_INPUT_ONLY"):
        koa_runtime.run_case(None, None, {"id": "x", "question": "text", "answerability": "ANSWERABLE"})


def test_shared_draft_failure_does_not_poison_eligible_e2(monkeypatch):
    # Reuse validated real replay coverage separately. Inject only the isolation failure.
    monkeypatch.setattr(koa_runtime, "asdict", lambda scope: {"ids": scope.ids, "status": scope.status})
    monkeypatch.setattr(koa_runtime, "_state", lambda *_: {"evidence": [{}]})
    item = SimpleNamespace(evidence_id="unit", wire=lambda: {"evidence_id": "unit"})
    monkeypatch.setattr(koa_runtime, "initial_context", lambda *_: (
        {"language": "en"}, SimpleNamespace(ids=("source",), status="explicit"), (item,), []))
    calls = []

    def draft(_group, _state, *, allowed=None):
        calls.append(allowed)
        if allowed is None:
            raise Failure("HTTP_400")
        return ("fixture",)

    monkeypatch.setattr(koa_runtime, "draft_answer", draft)
    monkeypatch.setattr(koa_runtime, "_pre_with_correction", lambda _, __, state, *args: (
        state, {"O1": {"verdict": "full", "witnesses": ["unit"], "condition_evidence_id": None}}))
    monkeypatch.setattr(koa_runtime, "_verified", lambda *_: SimpleNamespace(wire=lambda: {"validated": True}))
    monkeypatch.setattr(koa_runtime, "release", lambda *_: {"disposition": "FULL"})
    monkeypatch.setattr(koa_runtime, "replay_dependency", lambda *_: (_ for _ in ()).throw(Failure("REPLAY_TEST_FAILED")))
    result = koa_runtime.run_case(SimpleNamespace(for_cell=lambda _: None), None, {"id": "x", "question": "fixture"})
    assert len(calls) == 2
    assert result["failure_source_by_arm"] == {"E0": "draft01", "E1": "draft01", "E2-D": "E2-D"}
    assert result["outputs"]["E2"]["disposition"] == "FULL"
    assert result["shared"]["E2"] == {"validated": True}


def test_historical_failure_request_reconstruction_and_dependency_replay():
    predictions = runner.ORIGINAL / "koa_predictions.jsonl"
    if not runner.HISTORICAL_DB.is_file() or not predictions.is_file():
        pytest.skip("Requires the historical call ledger and KOA predictions from the research workspace")
    historical = {(r["cell"], r["stage"]): r for r in runner.historical_calls()}
    for _, _, old, stage, operation in qualification.cases():
        if old is None:
            continue
        cell = qualification.RequestEvidence()
        with pytest.raises(Failure, match="OFFLINE_REQUEST_CAPTURE"):
            operation(qualification.NamedStage(cell, stage))
        assert cell.identity == historical[(old, stage)]["identity"]
    recorded = read_jsonl(predictions)
    assert len(recorded) == 24
    for row in recorded:
        assert replay_dependency(row["outputs"]["E2"], row["shared"].get("E2")) == row["outputs"]["E2-D"]


def test_archived_pre_neon_observations_preserve_wire_and_restore_tuple_types():
    predictions = runner.ORIGINAL / "koa_predictions.jsonl"
    if not predictions.is_file():
        pytest.skip("Requires archived KOA predictions from the research workspace")
    row = next(row for row in read_jsonl(predictions) if row["id"] == "D1C-0ac8f2deeb")
    wire = row["traces"]["E1"]["decision_post"]["observations"]
    (observation,) = qualification._recorded_observations(wire)
    assert isinstance(observation.counter_ids, tuple)
    assert isinstance(observation.support_ids, tuple)
    assert canonical(vars(observation)) == canonical(wire[0])
