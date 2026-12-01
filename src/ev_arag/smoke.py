"""Targeted nonclinical OpenRouter smoke, enabled by the recorded dev cap."""
import argparse
import json
import re

from .common import TASK, Failure, write_json
from .costs import fetch_catalog
from .openrouter import Journal, OpenRouter, active_key
from .wire import ask, choice, obj, one_of

SMOKE = "smoke/native-v2"
RUN = TASK / "runs"
APPROVAL = TASK / "authorization.dev.json"


def dev_journal():
    active_key()
    approval = json.loads(APPROVAL.read_text(encoding="utf-8"))
    RUN.mkdir(exist_ok=True)
    return Journal(RUN / "openrouter_dev.sqlite", approval["cap_usd"], approval["authorization_id"])


def run_smoke(journal, attempt_id=SMOKE):
    api = OpenRouter(journal)
    result = {"run_id": attempt_id, "execution_mode": "real_openrouter", "status": "blocked"}
    try:
        result["auth"] = api.auth_smoke()
        if result["auth"]["is_management_key"] or result["auth"]["is_provisioning_key"]:
            raise Failure("INFERENCE_KEY_REQUIRED_MANAGEMENT_KEY_DETECTED")
        if result["auth"]["limit_exhausted"]:
            raise Failure("OPENROUTER_KEY_CAP_EXHAUSTED")
        result["catalog_roles"] = sorted(fetch_catalog())
        cell = api.for_cell(attempt_id)
        state = {"fixture": "Inventory: the blue box contains two bolts and no washers."}
        schema = obj(container=one_of("blue", "red"))
        def decisions():
            raw = cell.decide("native_decisions", state, {
                "container": choice("Choose the colour explicitly named in the inventory.", blue="blue", red="red"),
                "washers": choice("Are washers present in this same state?", absent="not present", present="present"),
                "bolt_count": {"type": "score", "instructions": "Rate how many bolts are listed.",
                               "criteria": ["no bolts", "one bolt", "two bolts"]},
            })
            if raw["container"]["choice"] != "blue" or raw["washers"]["choice"] != "absent":
                raise Failure("SMOKE_SEMANTIC_CHECK_FAILED")
            result["decision_fields"] = raw

        def chat(profile):
            raw = ask(cell, profile, profile, "Read the fixture and select the container colour.", state, schema,
                      max_tokens=650)
            if raw["container"] != "blue":
                raise Failure("SMOKE_SEMANTIC_CHECK_FAILED")

        profiles = {"decision": decisions, "hydrogen": lambda: chat("hydrogen"), "neon": lambda: chat("neon")}
        result["profiles"] = {}
        for profile, run in profiles.items():
            try:
                run()
                result["profiles"][profile] = "passed"
            except Failure as exc:
                result["profiles"][profile] = exc.code
        if set(result["profiles"].values()) == {"passed"}:
            result["status"] = "passed"
        else:
            result["blocker"] = "OPENROUTER_SMOKE_NOT_PASSED"
        result["open_items"] = ["confidence_semantics_not_calibrated", "observational_rate_limits_only"]
    except Failure as exc:
        result["blocker"] = exc.code
    except (OSError, ValueError, KeyError):
        result["blocker"] = "PUBLIC_CATALOG_OR_AUTH_CONTRACT_FAILURE"
    result["calls"] = [row for row in journal.telemetry() if row["cell"].startswith("smoke/")]
    write_json(RUN / "smoke.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt-id", default=SMOKE.split("/")[-1])
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.attempt_id):
        raise Failure("INVALID_SMOKE_ATTEMPT_ID")
    attempt = "smoke/" + args.attempt_id
    try:
        journal = dev_journal()
    except Failure as exc:
        record = {"run_id": attempt, "status": "blocked", "blocker": exc.code, "calls": [],
                  "actual_inference_usd": 0, "execution_mode": "no_dispatch"}
        if not (RUN / "smoke.json").exists():
            write_json(RUN / "smoke.json", record)
        print(json.dumps(record))
        return 2
    try:
        record = run_smoke(journal, attempt)
    finally:
        journal.close()
    print(json.dumps(record))
    return 0 if record["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
