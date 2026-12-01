"""Correction profile.

KOA_T16_CORRECTIONS is a comma-separated list of correction flags. Empty (default) means
frozen V6 behavior. Flags:

  C1  citation presence/provenance contract (segment-cited generation + acceptance check)
  C2  claim decomposer receives cited EvidenceMemory text; span exhaustiveness check
  C3  corrective retrieval excludes IDs already in EvidenceMemory before top-k
  C4  root-aware (parent-child) retrieval grouping with parent context
  C6  forward population/qualifier/temporal constraints to downstream roles; qualifier fidelity
  C6P planner schema requests question-grounded constraint fields (changes planner/PRE input)

  C5R POST pair inventory omits same-guidance-root pairs (unit vs its own parent/sibling)
  C7  canonical authority resolution for full organization names, guideline titles and IDs
      with strict edition-year and unknown/multi-source fail-closed guards

The remaining C5 scope change (uncited-evidence pairs) is DEFERRED: it depends on reference
judgments of whether the blocked drafts should have been released (TASK 15 gate).
"""
from contextlib import contextmanager
import os

ENV = "KOA_T16_CORRECTIONS"
KNOWN = frozenset({"C1", "C2", "C3", "C4", "C5R", "C6", "C6P", "C7"})
PROFILE_VERSION = "t16.corrections.v1"
FULL = ("C1", "C2", "C3", "C4", "C5R", "C6", "C6P", "C7")


def active():
    raw = os.environ.get(ENV, "")
    flags = frozenset(x.strip() for x in raw.split(",") if x.strip())
    unknown = flags - KNOWN
    if unknown:
        raise ValueError(f"unknown T16 correction flags: {sorted(unknown)}")
    return flags


def enabled(flag):
    if flag not in KNOWN:
        raise ValueError(flag)
    return flag in active()


def describe():
    flags = sorted(active())
    return {"profile_version": PROFILE_VERSION, "flags": flags, "frozen_behavior": not flags}


@contextmanager
def corrections(*flags):
    """Temporarily set the profile (tests and single-process runners)."""
    bad = set(flags) - KNOWN
    if bad:
        raise ValueError(sorted(bad))
    old = os.environ.get(ENV)
    os.environ[ENV] = ",".join(flags)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = old
