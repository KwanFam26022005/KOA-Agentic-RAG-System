"""Finite PRE/POST observations and bounded Neon escalation."""
from dataclasses import asdict, replace
from itertools import combinations

from .common import Failure, LIMITS
from .release import Observation
from .wire import INT, STR, array, ask, choice, obj, one_of

PRE_CRITERIA = {
    "full": "The whole obligation including every required premise is supported.",
    "partial": "A useful independently answerable component exists, but something essential for the full answer is absent.",
    "missing": "No sufficient guideline evidence for a useful independent component.",
    "refuted": "The claim implied by the question is contradicted in the relevant authority/population.",
    "conflict": "Applicable sources materially diverge; both positions are potentially present.",
    "uncertain": "The source, recommendation, or sufficiency remains uncertain.",
}
CONDITION_CRITERIA = {
    "clear": "No separate condition detected that would change the recommendation.",
    "essential": "An eligibility condition or premise materially changes the recommendation.",
    "exception": "An exception, negation, or restriction requires special attention.",
    "scope_ambiguous": "Population, version, or scope materially changes applicability.",
}
CHECKS = {
    "citations": {"entails": "Every cited source actually supports at least its attributed clause; collectively cites the proposition.",
                  "invalid": "An unsupported or misattributed citation is present.", "uncertain": "Entailment is ambiguous."},
    "qualifiers": {"intact": "Wording preserves negation, modality, recommendation strength, and essential qualifiers.",
                   "contextual": "The wording is supported conditionally, requiring material context separate from this snippet.",
                   "incorrect": "The snippet changes the meaning, strength or polarity, and retaining context would not fix it.",
                   "uncertain": "An important qualifier is uncertain."},
    "scope": {"valid": "Authority, version and population match the proposition and stated evidence.",
              "invalid": "Scope or attribution is materially incorrect.", "uncertain": "Scope is not resolved."},
    "structure": {"stable": "The literal text is a complete readable span without anaphora or formatting dependencies.",
                  "anchored": "It needs the immediately preceding original paragraph for a dangling language reference.",
                  "invalid": "An orphaned or ambiguous reference cannot be repaired by retaining the preceding span.",
                  "uncertain": "Standalone wording is uncertain."},
}
CHECK_SCHEMA = {key: one_of(*values) for key, values in CHECKS.items()}
MAX_EDGES = LIMITS["max_verifier_dependencies_per_unit"]
DEPENDENCY = obj(target_unit_id=STR, premise=STR, evidence_ids=array(STR, 3, 1))
CONDITION = obj(premise=STR, evidence_ids=array(STR, 3, 1))


def unique_ids(values, allowed, code):
    if len(set(values)) != len(values) or not set(values) <= set(allowed):
        raise Failure(code)
    return tuple(values)


def pre_verify(cell, stage, state):
    items = state["evidence"]
    obligations = state["plan"]["obligations"]
    if not items:
        return ({o["obligation_id"]: {"verdict": "missing", "condition": "clear", "witnesses": [],
                                      "condition_evidence_id": None} for o in obligations}, {})
    witnesses = {"none": "There is no applicable witness."} | {
        e["evidence_id"]: "This exact evidence_id in the shared bundle." for e in items
    }
    questions = {}
    for o in obligations:
        oid = o["obligation_id"]
        questions[oid + "_support"] = choice(
            f"Assess set-level sufficiency for obligation {oid} across the entire evidence bundle, including negations and exceptions.",
            **PRE_CRITERIA)
        for name, instruction in (
            ("primary", "Choose the strongest applicable evidence ID for the core proposition."),
            ("additional", "Choose a different supporting ID for a necessary premise, relevant exception or opposing stance if present."),
            ("premise", "Choose the exact evidence ID containing a material exception, prerequisite or applicability limitation."),
        ):
            questions[f"{oid}_{name}"] = choice(f"For obligation {oid}: {instruction}", **witnesses)
        questions[oid + "_condition"] = choice(
            f"For {oid}, identify material conditions the draft must retain when writing about this obligation.",
            **CONDITION_CRITERIA)
    answers = cell.decide(stage, state, questions)
    selected = {}
    for o in obligations:
        oid = o["obligation_id"]
        lookup = {name: answers[f"{oid}_{name}"]["choice"] for name in (
            "support", "primary", "additional", "premise", "condition")}
        refs = list(dict.fromkeys(i for i in (lookup["primary"], lookup["additional"]) if i != "none"))
        verdict = lookup["support"]
        if verdict in {"full", "partial", "conflict"} and not refs:
            verdict = "uncertain"
        selected[oid] = {"verdict": verdict, "condition": lookup["condition"], "witnesses": refs,
                         "condition_evidence_id": lookup["premise"] if lookup["premise"] != "none" else None}
    return selected, answers


def _subsets(values, prefix):
    return {prefix + str(n): combo for n, combo in enumerate(
        combo for k in range(len(values) + 1) for combo in combinations(values, k)
    )}


def _subset_options(mapping, empty):
    return {key: ", ".join(combo) if combo else empty for key, combo in mapping.items()}


def post_verify(cell, state, units):
    questions, maps = {}, {}
    sources = {e["evidence_id"]: e for e in state["evidence"]}
    for u in units:
        uid = u.unit_id
        # Alternative complete witness sets, selected finitely; no new source spans.
        support = {f"s{i}": group for i, group in enumerate(u.support_sets)}
        cover = _subsets(u.obligation_ids, "c")
        deps = _subsets(tuple(row["target_unit_id"] for row in u.dependency_proposals), "d")
        maps[uid] = support, cover, deps
        questions[uid + "_support"] = choice(
            f"For {uid}, assess all clauses against the whole bundle and select a sufficient inline witness set."
            " A claim can be supported in draft context even where a separate necessary premise must be released alongside it.",
            **_subset_options(support, "No witnesses."),
            unsupported="No proposed inline citation set supports all material clauses.",
            refuted="Applicable evidence refutes the proposition.", uncertain="Support cannot be determined.")
        questions[uid + "_covers"] = choice(
            f"For {uid}, select obligations directly answered in context. A premise alone does not answer an obligation.",
            **_subset_options(cover, "None; only a premise or background."), uncertain="Coverage is unresolved.")
        questions[uid + "_dependencies"] = choice(
            f"For {uid}, compare planner and all evidence with the full draft. Select exactly those proposed units "
            "whose removal would change meaning, population, strength, negation or an exception. "
            "Use missing when a material premise is not represented by the proposed surviving targets or within this unit.",
            **_subset_options(deps, "This unit contains every material premise needed to be released independently."),
            missing="An essential condition has no verified representation in the proposed units.",
            uncertain="Cannot identify a complete necessary dependency set.")
        questions[uid + "_counter"] = choice(
            f"For {uid}, consider every evidence ID, including items outside its citations. Match population, "
            "conditions, outcome and time before declaring contradiction.",
            clear="No relevant opposing material evidence.",
            represented="This comparison span accurately presents both differing positions with their individual scopes and citations.",
            uncertain="Possible in-scope contradiction with no clear qualifying decision.",
            **{f"x{i}": f"Unresolved material counter-evidence from {eid}."
               for i, eid in enumerate(sources)})
        for field, criteria in CHECKS.items():
            questions[f"{uid}_{field}"] = choice(f"For {uid}: assess {field} of the original span.", **criteria)
    answers = cell.decide("post", state, questions)
    observations = []
    for u in units:
        uid = u.unit_id
        support, cover, deps = maps[uid]
        selected = {name: answers[f"{uid}_{name}"]["choice"] for name in (
            "support", "covers", "dependencies", "counter", *CHECKS)}
        selected_set = support.get(selected["support"], ())
        found_counter = selected["counter"]
        counter_ids = ()
        if found_counter.startswith("x"):
            counter_ids = (tuple(sources)[int(found_counter[1:])],)
            found_counter = "conflict"
        if found_counter == "represented":
            counter_ids = u.citation_ids
        dep_status = "resolved" if selected["dependencies"] in deps else selected["dependencies"]
        if u.potential_conditions and dep_status == "resolved":
            dep_status = "uncertain"
        if selected["covers"] == "uncertain" and selected_set:
            selected_set = ()
            selected["support"] = "uncertain"
        observations.append(Observation(
            unit_id=uid, support="supported" if selected_set else selected["support"],
            support_ids=selected_set, citations=selected["citations"], qualifiers=selected["qualifiers"],
            scope=selected["scope"], covered=cover.get(selected["covers"], ()),
            dependency_status=dep_status, mandatory=deps.get(selected["dependencies"], ()),
            counter=found_counter, counter_ids=counter_ids, structure=selected["structure"],
        ))
    return tuple(observations), answers


def escalation_targets(state, units, observations):
    statuses = {row.unit_id: row for row in observations}
    by_id = {u.unit_id: u for u in units}
    targets = {}
    for u, ob in zip(units, observations):
        reasons = []
        for name in ("support", "citations", "qualifiers", "scope", "dependency_status", "counter", "structure"):
            if getattr(ob, name) in ("uncertain", "missing", "conflict"):
                reasons.append(name + ":" + getattr(ob, name))
        if ((ob.support == "refuted" and ob.counter == "clear")
                or (ob.qualifiers == "contextual" and not ob.mandatory)
                or (u.potential_conditions and ob.dependency_status == "resolved")):
            reasons.append("verification_disagreement")
        if any(row not in statuses or statuses[row].support != "supported"
               or statuses[row].citations != "entails" or statuses[row].scope != "valid"
               or statuses[row].qualifiers == "incorrect" or statuses[row].counter not in ("clear", "represented")
               or not set(by_id[row].source_ids) <= set(u.source_ids) for row in ob.mandatory):
            reasons.append("mandatory_dependency_unresolved")
        if any(state["pre"][oid]["condition"] in ("exception", "scope_ambiguous") for oid in u.obligation_ids):
            reasons.append("material_exception_or_scope")
        if reasons:
            targets[u.unit_id] = list(dict.fromkeys(reasons))
    return targets


DEEP_ROW = obj(unit_id=STR, support=one_of("supported", "unsupported", "refuted", "uncertain"),
               support_ids=array(STR, 8), counter=one_of("clear", "conflict", "represented", "uncertain"),
               counter_ids=array(STR, 8), covered=array(STR, 4), mandatory=array(DEPENDENCY, MAX_EDGES),
               issues=array(CONDITION, 3), dependency_status=one_of("resolved", "missing", "uncertain"),
               proposed_condition_assessments=array(obj(
                   ordinal=INT, result=one_of("in_original_span", "not_essential", "linked_to_unit", "still_missing"),
                   evidence_ids=array(STR, 3, 1)
               ), 3 + MAX_EDGES),
               **CHECK_SCHEMA)


def deep_verify(cell, state, units, observations, targets):
    raw = ask(cell, "deep", "neon",
              "Independently inspect the original draft, the scoped bundle and the flagged units. Verify every clause. "
              "Return only assessments of the exact existing target spans. Do not propose new answer wording or claims. "
              "Check whether discrepancies reflect different populations or genuine conflicts. Counter IDs can be outside "
              "the draft citations. Each mandatory edge or unresolved condition must bind an exact evidence ID. "
              "Supported requires an adequate set of inline citation IDs. Empty issues means no unresolved issue. "
              "Address each original potential_conditions entry by its 1-based ordinal. Return linked_to_unit only "
              "with a matching existing mandatory edge in this observation, or still_missing if no unit carries it.",
              {**state, "targets": targets, "decision_observations": [asdict(o) for o in observations]},
              obj(observations=array(DEEP_ROW, 8, 1)), max_tokens=3600, effort="low",
              input_limit=82_000)["observations"]
    unique_ids([r["unit_id"] for r in raw], targets, "DEEP_TARGET_IDS_INVALID")
    if {r["unit_id"] for r in raw} != targets.keys():
        raise Failure("DEEP_TARGET_IDS_MISSING")
    registry = {e["evidence_id"]: e for e in state["evidence"]}
    all_ids = {u.unit_id: u for u in units}
    deep = {}
    for row in raw:
        uid = row["unit_id"]
        u = all_ids[uid]
        support = unique_ids(row["support_ids"], u.citation_ids, "DEEP_SUPPORT_ID_INVALID")
        counter = unique_ids(row["counter_ids"], registry, "DEEP_COUNTER_ID_INVALID")
        covered = unique_ids(row["covered"], u.obligation_ids, "DEEP_OBLIGATION_ID_INVALID")
        for item in row["mandatory"] + row["issues"]:
            unique_ids(item["evidence_ids"], registry, "DEEP_PREMISE_ID_INVALID")
        assessments = {a["ordinal"]: a for a in row["proposed_condition_assessments"]}
        if (len(assessments) != len(row["proposed_condition_assessments"])
                or set(assessments) != set(range(1, len(u.potential_conditions) + 1))):
            raise Failure("DEEP_CONDITION_COVERAGE_MISSING")
        for assessment in assessments.values():
            unique_ids(assessment["evidence_ids"], registry, "DEEP_CONDITION_WITNESS_INVALID")
        missing = any(
            item["result"] == "still_missing" or (item["result"] == "linked_to_unit" and not any(
                set(edge["evidence_ids"]) & set(item["evidence_ids"]) for edge in row["mandatory"]
            )) for item in assessments.values()
        )
        mandatory = unique_ids([r["target_unit_id"] for r in row["mandatory"]], all_ids, "DEEP_EDGE_ID_INVALID")
        if (uid in mandatory or row["support"] == "supported" and not support
                or row["counter"] in {"conflict", "represented"} and not counter):
            raise Failure("DEEP_RELATION_INVALID")
        deep[uid] = Observation(uid, row["support"], support, row["citations"], row["qualifiers"],
                                row["scope"], covered,
                                "missing" if missing or row["issues"] else row["dependency_status"],
                                mandatory, row["counter"], counter, row["structure"])
    result = tuple(_merge_deep(o, deep[o.unit_id]) if o.unit_id in deep else o for o in observations)
    return result, raw


def _merge_deep(initial, deep):
    # Agreement can certify an unresolved relation. Either model's hard negative
    # survives. A negative about draft wording cannot be repaired by this call.
    merged = {}
    for name, hard_negative in (
        ("support", {"refuted", "unsupported"}), ("citations", {"invalid"}),
        ("qualifiers", {"incorrect"}), ("scope", {"invalid"}),
        ("counter", {"conflict"}), ("structure", {"invalid"}),
    ):
        old, new = getattr(initial, name), getattr(deep, name)
        if old in hard_negative:
            merged[name] = old
        elif new == "uncertain":
            merged[name] = new  # disagreement about a targeted item remains unresolved
        elif old in {"uncertain", new} or new in hard_negative:
            merged[name] = new
        else:
            merged[name] = "uncertain"
    return replace(initial, **merged,
                   support_ids=deep.support_ids if merged["support"] == "supported" else (),
                   counter_ids=tuple(dict.fromkeys(initial.counter_ids + deep.counter_ids)),
                   covered=deep.covered if initial.support == "uncertain" else tuple(
                       oid for oid in initial.covered if oid in deep.covered),
                   mandatory=tuple(dict.fromkeys(initial.mandatory + deep.mandatory)),
                   dependency_status=deep.dependency_status)
