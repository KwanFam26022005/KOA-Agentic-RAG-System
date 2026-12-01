"""C3/C4 retrieval helpers: guidance-root map, root-grouped selection, prior-ID exclusion.

The root map is a separately versioned artifact derived read-only from the rc0.2.0 knowledge
release (parent_id of each EvidenceUnit; root = parent or self). The frozen index, its vectors
and the corpus are not modified: grouping is applied to the complete ranked candidate list that
the frozen search already computes before its top-8 cut.
"""
import hashlib
import json
from pathlib import Path

ROOT_MAP_VERSION = "koa-rc0.2.0-root-map.v1"
ROOT_MAP_PATH = Path(__file__).with_name("koa_root_map.v1.json")
CORPUS_SHA256 = "f9cdcccd5a0e97784ee59ceeb43292a6a8419c61ed6825180e37256e66e1de52"
TOP_K = 8


def unit_text(u):
    if u.get("native_quotation") is not None:
        return u["native_quotation"]
    return "\n".join(q["text"] for q in u["native_quotations"])


def build_root_map(corpus_jsonl: Path):
    raw = Path(corpus_jsonl).read_bytes()
    if hashlib.sha256(raw).hexdigest() != CORPUS_SHA256:
        raise ValueError("corpus identity mismatch")
    units = {json.loads(x)["evidence_id"]: json.loads(x) for x in raw.splitlines() if x.strip()}
    root, parent_text = {}, {}
    for eid, u in units.items():
        p = u.get("parent_id")
        if p is not None and p not in units:
            raise ValueError(f"dangling parent {eid}")
        root[eid] = p or eid
        if p:
            parent_text[eid] = unit_text(units[p])
    # roots must be fixed points (no multi-level chains in rc0.2.0)
    if any(root[r] != r for r in set(root.values())):
        raise ValueError("multi-level parent chain")
    members = {}
    for eid, r in root.items():
        members.setdefault(r, []).append(eid)
    return dict(version=ROOT_MAP_VERSION, corpus_sha256=CORPUS_SHA256, units=len(units),
                roots=len(members), root_of=dict(sorted(root.items())),
                parent_text=dict(sorted(parent_text.items())))


_CACHE = None


def load_root_map():
    global _CACHE
    if _CACHE is None:
        data = json.loads(ROOT_MAP_PATH.read_text(encoding="utf-8"))
        if data["version"] != ROOT_MAP_VERSION or data["corpus_sha256"] != CORPUS_SHA256:
            raise ValueError("root map version mismatch")
        _CACHE = data
    return _CACHE


def select(ranked_hits, *, exclude_ids=frozenset(), group_roots=False, k=TOP_K, root_of=None):
    """ranked_hits: [(record, score)] in frozen ranking order (all eligible candidates).

    Returns (selected [(record, score)], log). Exclusion is applied before the top-k cut (C3).
    With group_roots (C4) each selected slot is a distinct guidance root; the best-ranked member
    represents the root and the other ranked members are logged. An excluded unit's root is NOT
    excluded unless the root ID itself is excluded (exception E-2: parent re-entry is allowed).
    Never refills with excluded IDs (exception E-1: exhaustion returns fewer than k).
    """
    if group_roots and root_of is None:
        root_of = load_root_map()["root_of"]
    exclude_ids = frozenset(exclude_ids)
    selected, seen_roots, members, excluded = [], {}, {}, 0
    for record, score in ranked_hits:
        eid = record.evidence_unit_id
        if eid in exclude_ids:
            excluded += 1
            continue
        if group_roots:
            r = root_of.get(eid, eid)
            if r in seen_roots:
                members[r].append(eid)
                continue
            seen_roots[r] = eid
            members[r] = [eid]
        if len(selected) < k:
            selected.append((record, score))
        elif not group_roots:
            break
    if group_roots:
        selected_roots = {root_of.get(rec.evidence_unit_id, rec.evidence_unit_id) for rec, _ in selected}
        members = {r: m for r, m in members.items() if r in selected_roots}
    log = dict(excluded_candidates=excluded, selected=len(selected),
               candidates_exhausted=len(selected) < k, group_roots=bool(group_roots),
               root_members={k_: v for k_, v in members.items()} if group_roots else {})
    return selected, log
