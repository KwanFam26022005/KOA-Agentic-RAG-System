"""Physical dispatch bounds derived from the existing scientific workflow.

Keep historical scoped-pair protocol helpers unchanged. Staged POST adds an
optional grounded assessment after each diagnosis; it does not add a revision.
"""
from .scoped_pairs import BATCH_PAIRS, LOGICAL_PASSES, RETAINED_EVIDENCE


def request_capacity(post_contract_version, *, paired_arm=True, evidence_count=RETAINED_EVIDENCE):
    from .staged_post import VERSION as STAGED
    from .referenced_post import VERSION as REFERENCES
    from .compact_post import VERSION as COMPACT
    from .member_post import VERSION as M4
    from .answer_correctness import VERSION as CORRECTNESS
    from .scoped_pairs import VERSION as PAIRS
    if post_contract_version not in {STAGED, CORRECTNESS, PAIRS, REFERENCES,COMPACT,M4}:
        raise ValueError("unknown bounded POST contract")
    if type(evidence_count) is not int or not 0 <= evidence_count <= RETAINED_EVIDENCE:
        raise ValueError("retained evidence outside native envelope")
    pairs = evidence_count * (evidence_count - 1) // 2
    batches = (pairs + BATCH_PAIRS - 1) // BATCH_PAIRS
    assessment = int(post_contract_version in {STAGED, REFERENCES,COMPACT,M4})
    # PRE/recheck:2, generate/revise:2, decompose/redecompose:2. Planner
    # belongs to shared preparation, or to this runtime when not paired.
    other = 6 + int(not paired_arm)
    per_pass = batches + 1 + assessment
    arm = other + LOGICAL_PASSES * per_pass
    return {"retained_evidence": evidence_count, "unordered_pairs": pairs,
        "pair_batches_per_pass": batches, "diagnosis_or_primitives_per_pass": 1,
        "conditional_assessment_per_pass": assessment, "logical_post_passes": LOGICAL_PASSES,
        "other_arm_calls": other, "physical_calls_per_arm": arm,
        "max_corrections": 1, "max_grounded_revisions": 1}


def e1_capacity(post_contract_version):
    row = request_capacity(post_contract_version)
    blocks = 16 * 3
    cells = blocks * 2
    return {**row, "questions": 16, "replicates": 3, "paired_blocks": blocks,
        "cells": cells, "shared_planner_calls": blocks,
        "arm_calls": cells * row["physical_calls_per_arm"],
        "total_physical_calls": blocks + cells * row["physical_calls_per_arm"],
        "automatic_retries": 0, "metadata_probes": 0,
        "interpretation": "reachable upper bound, not expected usage or a monetary estimate"}


def plan_capacity(plan, post_contract_version, *, physical_attempt_limit=1):
    """Derive physical limits from a validated cell inventory, not a study name.

    This structural check is additional to the owner's/experiment's plan
    validation. It cannot authorize a new population, policy or provider call.
    Qualification calls belong to the campaign, outside its scientific cells.
    """
    if type(physical_attempt_limit) is not int or physical_attempt_limit not in {1,2}:
        raise ValueError('unqualified physical attempt limit')
    cells = plan.get('cells')
    if not isinstance(cells, (list, tuple)) or not cells:
        raise ValueError('nonempty execution plan required')
    seen, units, groups = set(), set(), {}
    for row in cells:
        q, r, arm, unit = (row.get(k) for k in ('question_id','replicate','arm','unit_id'))
        if (type(r) is not int or r < 1 or any(type(v) is not str or not v for v in (q,arm,unit))
                or (q,r,arm) in seen or unit in units or unit != f'{q}/{arm}/{r}'):
            raise ValueError('invalid or duplicate execution cell')
        seen.add((q,r,arm));units.add(unit)
        groups.setdefault((q,r),set()).add(arm)
    arms = next(iter(groups.values()))
    if any(value != arms for value in groups.values()):
        raise ValueError('shared preparations require matched arm sets')
    questions = {q for q,r in groups}
    reps = {r for q,r in groups}
    if 'replicates' in plan and plan['replicates']!=len(reps):
        raise ValueError('replicate denominator mismatch')
    if 'arms' in plan and (len(plan['arms'])!=len(arms) or set(plan['arms'])!=arms):
        raise ValueError('arm identity mismatch')
    if len(groups) != len(questions)*len(reps):
        raise ValueError('incomplete question replicate preparation grid')
    if plan.get('shared_preparations',len(groups)) != len(groups):
        raise ValueError('shared preparation denominator mismatch')
    if plan.get('planned_cells',len(cells)) != len(cells):
        raise ValueError('cell denominator mismatch')
    if 'questions' in plan and (len(plan['questions'])!=len(questions) or set(plan['questions'])!=questions):
        raise ValueError('question identity mismatch')
    qualification = plan.get('qualification_requests',0)
    if type(qualification) is not int or qualification < 0:
        raise ValueError('invalid qualification request bound')
    row = request_capacity(post_contract_version)
    native = len(groups)+len(cells)*row['physical_calls_per_arm']
    return {**row, 'questions':len(questions), 'replicates':len(reps),
        'arms':len(arms), 'cells':len(cells), 'shared_preparations':len(groups),
        'shared_planner_calls':len(groups), 'arm_calls':len(cells)*row['physical_calls_per_arm'],
        'pipeline_logical_requests':native,'qualification_logical_requests':qualification,
        'maximum_physical_calls_per_arm':row['physical_calls_per_arm']*physical_attempt_limit,
        'pipeline_physical_calls':native*physical_attempt_limit,
        'qualification_requests':qualification*physical_attempt_limit,
        'total_physical_calls':(native+qualification)*physical_attempt_limit,
        'physical_attempt_limit':physical_attempt_limit,
        'sdk_automatic_retries':0,'automatic_retries':physical_attempt_limit-1,
        'interpretation':'plan-derived upper bound, not expected usage or cost; limit alone does not authorize recovery'}
