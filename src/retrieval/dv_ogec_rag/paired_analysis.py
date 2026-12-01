"""Post-inference question-level analysis of externally scored DEV endpoints.

No runtime/evaluator import and no gold-file loader. A missing score is not an
ABSTAIN. Repeated draws are averaged within question, never pseudo-replicated.
"""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean

from .paired_campaign import ARM_A, ARM_B, REPLICATES


@dataclass(frozen=True)
class EndpointRecord:
    question_id: str
    replicate: int
    arm: str
    score: float | None

    def __post_init__(self):
        if (type(self.question_id) is not str or not self.question_id
                or type(self.replicate) is not int or not 1 <= self.replicate <= REPLICATES
                or self.arm not in (ARM_A, ARM_B)
                or (self.score is not None and
                    (type(self.score) not in (int, float) or not math.isfinite(self.score)
                     or not 0 <= self.score <= 1))):
            raise ValueError("invalid externally scored endpoint record")


def analyze_paired(records, question_ids, *, resamples=20000, seed=401):
    """Low-level synthetic/validated-data helper; use analyze_phase4_run for runs.

    A-B signed effect; primary false-abstention endpoint benefits when negative.

    All planned question×replicate×arm cells are required, including explicit
    None for execution/missing prediction failures. No successful-pairs subset.
    """
    ids = tuple(sorted(question_ids))
    if not ids or len(ids) != len(set(ids)) or type(resamples) is not int or resamples < 100:
        raise ValueError("planned question inventory and valid CI resamples required")
    cells = {}
    for row in records:
        if type(row) is not EndpointRecord:
            raise ValueError("typed scored rows required")
        key = (row.question_id, row.replicate, row.arm)
        if key in cells:
            raise ValueError("duplicate endpoint cell")
        cells[key] = row.score
    expected = {(q, r, arm) for q in ids for r in range(1, REPLICATES + 1) for arm in (ARM_A, ARM_B)}
    if set(cells) != expected:
        raise ValueError("all planned cells required; no dropped failure/pseudo-replicate")
    per_question = {}
    for q in ids:
        row = {}
        for arm in (ARM_A, ARM_B):
            values = [cells[(q, r, arm)] for r in range(1, REPLICATES + 1)]
            row[arm] = {"lower": mean(0 if x is None else x for x in values),
                        "upper": mean(1 if x is None else x for x in values),
                        "missing": sum(x is None for x in values)}
        per_question[q] = row
    missing = sum(x is None for x in cells.values())
    lower = mean(per_question[q][ARM_A]["lower"] - per_question[q][ARM_B]["upper"] for q in ids)
    upper = mean(per_question[q][ARM_A]["upper"] - per_question[q][ARM_B]["lower"] for q in ids)
    result = {"unit": "QUESTION", "question_count": len(ids), "replicates_per_question": REPLICATES,
              "planned_arm_cells": len(expected), "missing_cells": missing,
              "effect_identification_bounds": [lower, upper], "point_effect_A_minus_B": None,
              "ci95": None, "per_question": per_question}
    if missing:
        result["status"] = "INCOMPLETE_NO_SUPERIORITY_OR_EQUIVALENCE_CLAIM"
        return result
    differences = [per_question[q][ARM_A]["lower"] - per_question[q][ARM_B]["lower"] for q in ids]
    generator = random.Random(seed)
    draws = sorted(mean(generator.choice(differences) for _ in differences) for _ in range(resamples))
    result.update(status="COMPLETE_DEVELOPMENT_ONLY", point_effect_A_minus_B=mean(differences),
                  ci95=[draws[int(0.025 * (resamples - 1))], draws[int(0.975 * (resamples - 1))]])
    return result


def validate_external_dev_evaluation(receipt, *, task, prediction_count,
                                     contract=None, arm=None, replicate=None):
    """Validate the explicit owner reconciliation extension, never headers only.

    The expected contract is independently frozen. Missing per-question owner
    indicators cannot be replaced by local terminal actions or a success flag.
    """
    from .evaluator_boundary import TASK, ValidatedDevEvaluation
    if task != TASK or type(prediction_count) is not int or prediction_count != 16:
        raise ValueError("external DEV evaluator receipt mismatch")
    return ValidatedDevEvaluation.validate(receipt, contract, arm=arm, replicate=replicate)


def validated_run_snapshot(run_dir, freeze_receipt_path, *, freeze_receipt_sha256):
    """Validate externally pinned freeze evidence before parsing any outcomes.

    Return exactly the checked bytes so analysis cannot reopen mutated artifacts.
    Historical schemas are read without migration. No bypass switch is provided.
    """
    from .experiment import ExperimentRunManifest, RunArtifactStore
    root = Path(run_dir).resolve(strict=True)
    receipt_raw = Path(freeze_receipt_path).read_bytes()
    if hashlib.sha256(receipt_raw).hexdigest() != freeze_receipt_sha256:
        raise ValueError("raw freeze receipt hash mismatch")
    receipt = json.loads(receipt_raw)
    manifest_raw = (root / "run_manifest.json").read_bytes()
    if hashlib.sha256(manifest_raw).hexdigest() != receipt.get("raw_run_manifest_sha256"):
        raise ValueError("raw run manifest hash mismatch")
    manifest = ExperimentRunManifest.from_dict(json.loads(manifest_raw))
    if manifest.status.value not in {"FAILED", "COMPLETED"}:
        raise ValueError("analysis requires finalized raw run")
    artifacts = receipt.get("artifacts")
    if (receipt.get("artifact_hash_validation") != "PASS" or type(artifacts) is not list
            or receipt.get("artifact_count") != len(artifacts)
            or artifacts != [entry.to_dict() for entry in manifest.artifacts]
            or receipt.get("source_hash") != manifest.source_identity.source_hash):
        raise ValueError("raw freeze receipt/manifest inventory mismatch")
    snapshot = {}
    for entry in artifacts:
        if type(entry) is not dict or set(entry) != {"path", "schema_version", "sha256", "size_bytes"}:
            raise ValueError("invalid raw artifact receipt")
        relative = RunArtifactStore._safe_artifact_path(entry["path"])
        if relative != entry["path"] or relative in snapshot:
            raise ValueError("noncanonical or duplicate raw artifact path")
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or path.is_symlink():
            raise ValueError("raw artifact escapes run directory")
        raw = path.read_bytes()
        if len(raw) != entry["size_bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("raw artifact hash/size mismatch: " + relative)
        snapshot[relative] = raw
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != set(snapshot) | {"run_manifest.json"}:
        raise ValueError("unexpected or missing raw artifact")
    return snapshot


def analyze_phase4_run(run_dir, freeze_receipt_path, *, freeze_receipt_sha256,
                      records=None, reconciled_evaluation=None, resamples=20000, seed=401):
    """Scientific entrypoint: immutable raw preflight followed by DEV analysis.

    Scores must come from external DEV evaluation. This function never scores
    predictions, reads gold, or invents outcomes for failed/unattempted cells.
    """
    snapshot = validated_run_snapshot(run_dir, freeze_receipt_path,
        freeze_receipt_sha256=freeze_receipt_sha256)
    return _analyze_snapshot(snapshot,records=records,reconciled_evaluation=reconciled_evaluation,
                             resamples=resamples,seed=seed)


def _analyze_snapshot(snapshot, *, records=None,reconciled_evaluation=None,resamples=20000,seed=401):
    """Shared arithmetic after the caller has verified immutable raw evidence."""
    planned = json.loads(snapshot["planned_blocks.json"])["blocks"]
    ids = sorted({block[0] for block in planned})
    expected_blocks = {(q, r) for q in ids for r in range(1, REPLICATES + 1)}
    if (len(planned) != len(expected_blocks)
            or {(block[0], block[1]) for block in planned} != expected_blocks
            or any(set(block[2]) != {ARM_A, ARM_B} for block in planned)):
        raise ValueError("invalid frozen planned blocks")
    raw_cells = {}
    for line in snapshot["paired_results.jsonl"].splitlines():
        row = json.loads(line)
        key = (row["question_id"], row["replicate"], row["arm"])
        if key in raw_cells:
            raise ValueError("duplicate raw execution cell")
        raw_cells[key] = row["status"]
    from .evaluator_boundary import ReconciledE1Evaluation
    rows = tuple(records) if records is not None else ()
    for row in rows:
        if type(row) is not EndpointRecord:
            raise ValueError("typed scored rows required")
        status = raw_cells.get((row.question_id, row.replicate, row.arm))
        if row.score is not None and status not in {"COMPLETED_ANSWER", "COMPLETED_ABSTAIN"}:
            raise ValueError("failed/unattempted raw cell cannot have a score")
    if reconciled_evaluation is None:
        if any(row.score is not None for row in rows):
            raise ValueError("SCIENTIFIC_ENDPOINT_RECONCILIATION_REQUIRED")
        # Explicit all-missing records retain historical identification bounds;
        # they never produce point estimates, CI or C1.
        return analyze_paired(rows, ids, resamples=resamples, seed=seed)
    if type(reconciled_evaluation) is not ReconciledE1Evaluation:
        raise ValueError("SCIENTIFIC_ENDPOINT_RECONCILIATION_REQUIRED")
    if (tuple(ids) != reconciled_evaluation.contract.question_ids
            or set(raw_cells) != {(q, r, a) for q in ids for r in range(1, 4)
                                  for a in (ARM_A, ARM_B)}
            or any(status not in {"COMPLETED_ANSWER", "COMPLETED_ABSTAIN"}
                   for status in raw_cells.values())
            or resamples != 20000 or seed != 401):
        raise ValueError("RECONCILED_E1_REQUIRES_COMPLETE_FROZEN_RAW_AND_FROZEN_STATISTICS")
    owner_rows = reconciled_evaluation.endpoint_records()
    if any(row.score != (1 if raw_cells[(row.question_id, row.replicate, row.arm)]
                          == "COMPLETED_ABSTAIN" else 0) for row in owner_rows):
        raise ValueError("OWNER_INDICATORS_DO_NOT_MATCH_FROZEN_EVIDENCE_FOUND_ACTIONS")
    if rows and (len(rows) != len(owner_rows) or set(rows) != set(owner_rows)):
        raise ValueError("LOCAL_ENDPOINTS_DO_NOT_MATCH_RECONCILED_OWNER_INDICATORS")
    result = analyze_paired(owner_rows, reconciled_evaluation.contract.eligible_ids,
                            resamples=resamples, seed=seed)
    point, interval = result["point_effect_A_minus_B"], result["ci95"]
    if point is None or interval is None:
        raise ValueError("C1_REQUIRES_COMPLETE_RECONCILED_EVALUATION")
    c1 = ("SUPPORTED" if point <= -0.125 and interval[1] <= -0.125 else
          "WEAKENED" if interval[0] > -0.125 else "INCONCLUSIVE")
    result.update(C1=c1, evaluator_reconciliation="PASS",
                  evaluator_receipt_sha256=list(reconciled_evaluation.receipt_hashes()))
    return result
