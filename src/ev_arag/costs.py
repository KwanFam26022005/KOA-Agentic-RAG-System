"""Re-price the historical workload and the Task 20 model stack."""
import argparse
import json
from datetime import datetime, timezone
from urllib.request import urlopen

from .common import CONFIG, TASK, Failure, write_json

BASE = "https://openrouter.ai/api/v1"
ROUTES = CONFIG["router"]
HISTORICAL_B2 = {"calls": 469, "billed_input": 5554788, "billed_output": 501459,
                 "reasoning_subset": 285096, "executions": 72}


def fetch_catalog():
    prices = {}
    for role, spec in ROUTES.items():
        url = f"{BASE}/models/{spec['model']}/endpoints"
        with urlopen(url, timeout=20) as response:
            model = json.load(response)["data"]
        match = [ep for ep in model["endpoints"] if ep.get("tag") == spec["provider"]]
        if len(match) != 1:
            raise Failure("CATALOG_ROUTE_UNAVAILABLE")
        ep = match[0]
        price = ep["pricing"]
        prices[role] = {
            "url": url, "model": spec["model"], "tag": ep["tag"], "name": ep["name"],
            "context_length": ep["context_length"], "pricing_per_token": price,
            "supported_parameters": ep["supported_parameters"],
        }
        for field, bound in (("prompt", "input_per_million"), ("completion", "output_per_million"),
                             ("internal_reasoning", "output_per_million")):
            if float(price.get(field, "0")) * 1e6 > float(spec[bound]) + 1e-10:
                raise Failure("CATALOG_PRICE_ABOVE_RUNTIME_CAP")
        if ep["name"].split(" | ")[-1] != spec["canonical_slug"]:
            raise Failure("CATALOG_MODEL_REVISION_CHANGED")
        if any(float(price.get(field, "0")) > 0 for field in ("request", "per_request")):
            raise Failure("CATALOG_FIXED_FEE_UNSUPPORTED")
        if role != "decision" and not {"structured_outputs", "reasoning", "max_tokens"} <= set(ep["supported_parameters"]):
            raise Failure("CATALOG_STRUCTURED_ROUTE_UNAVAILABLE")
    return prices


def cost(role, tokens_in, tokens_out):
    spec = ROUTES[role]
    return (float(spec["input_per_million"]) * tokens_in
            + float(spec["output_per_million"]) * tokens_out) / 1e6


def worksheet(catalog):
    # I/O estimates are charged input and total completion including reasoning.
    stage_io = {
        "planner": ("hydrogen", 900, 420),
        "pre": ("decision", 4800, 0),
        "draft": ("hydrogen", 4200, 500),
        "decomposition_and_dependency_proposals": ("hydrogen", 4500, 950),
        "post": ("decision", 7200, 0),
        "deep": ("neon", 7400, 820),
        "generative_flat_verifier": ("hydrogen", 6700, 650),
        "evaluator": ("hydrogen", 4400, 800),
    }
    histories = HISTORICAL_B2
    b2 = cost("hydrogen", histories["billed_input"], histories["billed_output"]) / histories["executions"]
    unit = {stage: cost(*assumptions) for stage, assumptions in stage_io.items()}
    fixed = unit["planner"] + unit["pre"]
    generation = unit["draft"] + unit["decomposition_and_dependency_proposals"] + unit["post"]
    scenarios = {}
    for name, size, corrective, deep, generate, judges, overhead in (
        ("expected", 1, .25, .15, .8, 1, 1.03),
        ("high", 1.6, .5, .35, .95, 2, 1.1),
    ):
        scale = size * overhead
        shared = fixed + corrective * unit["pre"] + deep * unit["deep"]
        runtime = scale * (shared + generate * generation)
        replay = scale * (shared + generation + unit["generative_flat_verifier"] + 4 * judges * unit["evaluator"])
        # Shared source resolution, conservative planner allowance for Vanilla.
        e0 = scale * (unit["planner"] + unit["draft"])
        e2e = e0 + scale * b2 + runtime + scale * 3 * judges * unit["evaluator"]
        smoke = scale * (cost("hydrogen", 500, 150) + cost("neon", 500, 150) + cost("decision", 600, 0))
        scenarios[name] = {
            "assumptions": {"token_multiplier": size, "corrective": corrective, "deep": deep,
                            "generate_e2_runtime": generate, "judge_calls_per_output": judges,
                            "retry_charge_multiplier": overhead},
            "smoke_usd": smoke, "E0_runtime_usd": e0, "E1_runtime_usd": scale * b2,
            "E2_runtime_usd": runtime, "replay_including_evaluator_usd": replay,
            "e2e_three_arms_including_evaluator_usd": e2e,
            "dev_24": smoke + 24 * replay,
            "recommended_144_replay": smoke + 144 * replay,
            "extended_168_replay_plus_144_e2e_triplets": smoke + 168 * replay + 144 * e2e,
        }
    approval_file = TASK / "authorization.dev.json"
    approval = json.loads(approval_file.read_text(encoding="utf-8")) if approval_file.exists() else None
    return {
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "catalog_source": "unauthenticated_live_openrouter_endpoints", "catalog": catalog,
        "stage_token_assumptions": stage_io, "b2_historical_task19": histories,
        "b2_repriced_usd_before_retry_per_execution": b2, "scenarios": scenarios,
        "historical_suggested_caps_usd": {"dev": 3, "recommended": 18, "extended": 40},
        "authorized_caps_usd": {"dev": approval["cap_usd"]} if approval else {},
        "actual_usage_artifact": "runs/smoke.json",
        "interpretation": "Forecast, not measured usage. Assumes no judge output deduplication; average retry load, not the per-call safety reserve. Extended requires new confirmation and measured dev repricing.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-refresh", action="store_true", required=True)
    parser.parse_args()
    result = worksheet(fetch_catalog())
    write_json(TASK / "cost_worksheet.json", result)
    print(json.dumps(result["scenarios"], indent=2))


if __name__ == "__main__":
    main()
