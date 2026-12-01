"""Engineering-only controls and replays of the five affected Task 21 inputs."""
from dataclasses import asdict
import json

from ev_arag.common import Failure, digest, read_jsonl
from ev_arag import method, verification
from ev_arag.release import Observation, from_wire
from ev_arag.openrouter import CHAT, DECISIONS, DECISION_CONTEXT, ROUTES, Cell
from ev_arag.wire import ask, choice
from evaluation import external, koa_score
from evaluation.external_data import load_split
from evaluation.koa_data import load_questions
from evaluation.recovery import DIRECTORY as ORIGINAL


class RequestEvidence(Cell):
    """Recompute the v1 identity from archived inputs without a network client."""

    def __init__(self):
        super().__init__(None, "offline-identity")
        self.identity = None

    def _perform(self, stage, profile, endpoint, payload, decode, max_tokens, input_limit, *,
                 input_token_limit=None):
        spec = ROUTES[profile]
        payload["model"] = spec["model"]
        payload["provider"] = {"only": [spec["provider"]], "allow_fallbacks": False,
                               "max_price": {"prompt": spec["input_per_million"],
                                             "completion": spec["output_per_million"], "request": "0"}}
        if endpoint == CHAT:
            payload["provider"]["require_parameters"] = True
        from ev_arag.common import canonical
        ceiling = DECISION_CONTEXT if endpoint == DECISIONS else len(canonical(payload).encode("utf-8")) + 1024
        self.identity = digest({"endpoint": endpoint, "payload": payload, "canonical_slug": spec["canonical_slug"],
                                "input_ceiling": ceiling, "input_token_limit": input_token_limit})
        self.stage = stage
        raise Failure("OFFLINE_REQUEST_CAPTURE")


def _index(name):
    return {row["id"]: row for row in read_jsonl(ORIGINAL / name)}


def _state(row, *, corrected=False):
    traces = row["traces"]
    initial = traces["initial"]
    return {
        "question": row["question"], "plan": initial["plan"], "scope_ids": initial["scope"]["ids"],
        "scope_status": initial["scope"]["status"],
        "evidence": traces["E2"]["evidence"] if corrected else initial["evidence"],
    }


def _external_chat(cell, case, profile, stage, cap):
    return ask(cell, stage, profile, external.GEN_INSTRUCTIONS, external.payload(case), external.OUTPUT,
               max_tokens=cap, effort="low", input_limit=external.INPUT_MAX_BYTES)


def _recorded_observations(rows):
    tuple_fields = ("support_ids", "covered", "mandatory", "counter_ids")
    return tuple(Observation(**{**row, **{key: tuple(row[key]) for key in tuple_fields}}) for row in rows)


def cases():
    med = {row["id"]: row for row in load_split("evaluation")}
    koa = {row["id"]: row for row in load_questions()}
    traces = _index("koa_predictions.jsonl")
    packets = {p["blind_id"]: p for p in read_jsonl(ORIGINAL / "koa_blinded_packets.jsonl")}
    links = json.loads((ORIGINAL / "koa_blind_mapping.json").read_text(encoding="utf-8"))

    planner = "D1C-469bf209c9"
    draft = "D1C-af5b3ac022"
    hydrogen = "MX-323df1dbfa8cf5480a5b"
    decision = "MX-93b5e18abd5d5a359482"
    q23 = "D1C-f307a7b7a6"
    # Bound by the actual failed request ID rather than the historical label.
    judge_id = "cd093ff76c8d2a655018c19429c6f3f017babbf0798e291d08381d82caf9273b"
    judge_qid = next(q for q, row in links.items() if row["blind_id"] == judge_id)
    control_id = "D1C-0ac8f2deeb"
    row = traces[control_id]
    trace = row["traces"]["E1"]
    shared = from_wire(row["shared"]["E1"])
    initial = _state(row)
    post = {**initial, "pre": {}, "draft": trace["draft"], "units": [asdict(u) for u in shared.units]}
    observations = _recorded_observations(trace["decision_post"]["observations"])
    return [
        ("historical_hydrogen_400", hydrogen, "external/" + hydrogen, "external_v0",
         lambda c: _external_chat(c, med[hydrogen], "hydrogen", "external_v0", external.HYDROGEN_MAX_TOKENS)),
        ("historical_native_400", decision, "transport_external/external/" + decision, "external_v1",
         lambda c: c.decide("external_v1", external.payload(med[decision]),
                            {"relation": choice(external.TASK, **external.CRITERIA)})),
        ("historical_planner_400", planner, "koa/" + planner + "/matched", "initial_planner",
         lambda c: method.plan_question(c, koa[planner]["question"])),
        ("historical_draft_400", draft, "transport_koa/koa/" + draft + "/matched", "draft01_draft",
         lambda c: method.draft_answer(c, _state(traces[draft]), stage="draft01_draft")),
        ("historical_judge_truncation", judge_qid, "transport_koa/koa-judge/" + judge_id, koa_score.JUDGE_STAGE,
         lambda c: koa_score.judge(c, packets[judge_id])),
        ("control_decomposition", q23, None, "e1_decompose",
         lambda c: method.decompose(c, {**_state(traces[q23]), "pre": {}},
                                    tuple(traces[q23]["traces"]["draft01"]["draft"].split("\n")))),
        ("control_native_pre", control_id, None, "e2_pre",
         lambda c: verification.pre_verify(c, "e2_pre", initial)),
        ("control_native_post", control_id, None, "e1_post",
         lambda c: verification.post_verify(c, post, shared.units)),
        ("control_neon_deep", control_id, None, "e1_deep",
         lambda c: verification.deep_verify(c, post, shared.units, observations, trace["deep_targets"])),
    ]


class NamedStage:
    """Keep the original endpoint schema name in matched-phase replays."""

    def __init__(self, cell, stage):
        self.cell, self.stage = cell, stage

    def chat(self, _stage, *args, **kwargs):
        return self.cell.chat(self.stage, *args, **kwargs)

    def decide(self, _stage, *args, **kwargs):
        return self.cell.decide(self.stage, *args, **kwargs)


def qualify(api, historical):
    rows = []
    for name, sample, cell, stage, operation in cases():
        capture = RequestEvidence()
        try:
            operation(NamedStage(capture, stage))
        except Failure as exc:
            if exc.code != "OFFLINE_REQUEST_CAPTURE":
                raise
        original = historical.get((cell, stage)) if cell else None
        identity_match = original["identity"] == capture.identity if original else None
        if cell and not identity_match:
            raise Failure("HISTORICAL_REQUEST_RECONSTRUCTION_MISMATCH")
        outcome, error = "passed", None
        try:
            result = operation(NamedStage(api.for_cell("qualification/" + name), stage))
            if stage == koa_score.JUDGE_STAGE:
                if (result["unassigned_response_issues"]
                        or any(a["issues"] for a in result["answers"].values())
                        or any(b.get("rationale") == "Missing or invalid exact bundle judgment"
                               for b in result["bundles"].values())):
                    raise Failure("QUALIFICATION_JUDGE_BINDING_INVALID")
        except Failure as exc:
            outcome, error = "failed", exc.code
        row = {"case": name, "sample_id": sample, "stage": stage, "status": outcome, "error": error,
               "engineering_only": True, "matches_historical_request_identity_before_hardening": identity_match,
               "attempts": api.journal.telemetry("qualification/" + name)}
        rows.append(row)
        print(f"qualification {name}: {outcome}" + (f" ({error})" if error else ""), flush=True)
        yield row
        if error in {"BUDGET_EXHAUSTED", "HTTP_401", "HTTP_402", "HTTP_403", "PROVIDER_QUOTA_EXHAUSTED"}:
            break
