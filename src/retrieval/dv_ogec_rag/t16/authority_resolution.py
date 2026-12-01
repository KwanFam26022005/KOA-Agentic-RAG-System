"""TASK 16 B1 (flag C7): canonical source-authority resolution for frozen KOA sources.

Recognizes legitimate guideline identifiers, organization abbreviations, full organization
names, and official guideline titles for the five sources in KOA-GuidelineBench rc0.2.0 while:
  * preserving exact source provenance (returns canonical source_id only)
  * preserving guideline-version distinctions (e.g. EULAR 2013 != eular_koa_2023 -> UNRESOLVED)
  * never conflating distinct organizations or multi-guideline phrases (-> AMBIGUOUS)
  * retaining strict fail-closed behavior for unknown/external guidelines (ACR, OARSI, AAOS, RACGP, etc.)
"""
import re
from typing import Iterable

from ..contracts import AuthorityBinding, AuthorityBindingStatus

YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

# Canonical descriptors for the five frozen corpus sources.
CANONICAL_SOURCES = {
    "acsqhc_koa_2024": {
        "years": frozenset({"2024"}),
        "markers": (
            "acsqhc",
            "australian commission on safety and quality in health care",
            "osteoarthritis of the knee clinical care standard",
        ),
    },
    "byt_cxuongkhop_2014": {
        "years": frozenset({"2014"}),
        "markers": (
            "byt",
            "bo y te",
            "bộ y tế",
            "vietnam ministry of health",
            "ministry of health vietnam",
            "huong dan chan doan va dieu tri cac benh co xuong khop",
            "hướng dẫn chẩn đoán và điều trị các bệnh cơ xương khớp",
        ),
    },
    "eular_koa_2023": {
        "years": frozenset({"2023"}),
        "markers": (
            "eular",
            "european alliance of associations for rheumatology",
            "european league against rheumatism",
        ),
    },
    "nice_ng226_2022": {
        "years": frozenset({"2022"}),
        "markers": (
            "nice",
            "ng226",
            "national institute for health and care excellence",
            "osteoarthritis in over 16s diagnosis and management",
        ),
    },
    "va_dod_oa_2026": {
        "years": frozenset({"2026"}),
        "markers": (
            "va dod",
            "department of veterans affairs",
            "veterans affairs and department of defense",
        ),
    },
}

# Known external/absent OA guideline authorities that must never silently resolve to a corpus source.
EXTERNAL_AUTHORITY_MARKERS = (
    "acr",
    "american college of rheumatology",
    "arthritis foundation",
    "oarsi",
    "osteoarthritis research society international",
    "aaos",
    "american academy of orthopaedic surgeons",
    "american academy of orthopedic surgeons",
    "racgp",
    "royal australian college of general practitioners",
    "esceo",
    "panlar",
    "world health organization",
)


def _norm_words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold(), flags=re.UNICODE))


def _contains_phrase(padded_haystack: str, marker: str) -> bool:
    m = _norm_words(marker)
    return bool(m) and f" {m} " in padded_haystack


def resolve_canonical_authority(phrase: str, source_ids: Iterable[str]) -> AuthorityBinding:
    """Deterministic canonical resolution under C7; fail-closed on version mismatch or ambiguity."""
    registry = frozenset(source_ids)
    norm = _norm_words(phrase)
    if not norm:
        return AuthorityBinding(phrase, AuthorityBindingStatus.UNRESOLVED)
    padded = f" {norm} "

    # Detect any known external/absent organization in the phrase.
    has_external = any(_contains_phrase(padded, m) for m in EXTERNAL_AUTHORITY_MARKERS)

    # Detect all candidate corpus sources whose canonical markers appear in the phrase.
    matched_sources = []
    for source_id in sorted(registry):
        spec = CANONICAL_SOURCES.get(source_id)
        if spec is None:
            continue
        if _contains_phrase(padded, source_id) or any(_contains_phrase(padded, m) for m in spec["markers"]):
            matched_sources.append(source_id)

    if len(matched_sources) > 1:
        return AuthorityBinding(phrase, AuthorityBindingStatus.AMBIGUOUS)
    if len(matched_sources) == 1 and has_external:
        # Mixed corpus + absent authority (e.g., "NICE 2022 and ACR 2019") cannot silently drop the absent source.
        return AuthorityBinding(phrase, AuthorityBindingStatus.AMBIGUOUS)
    if not matched_sources:
        return AuthorityBinding(phrase, AuthorityBindingStatus.UNRESOLVED)

    target = matched_sources[0]
    years = set(YEAR_RE.findall(norm))
    allowed_years = CANONICAL_SOURCES[target]["years"]
    if years and not (years <= allowed_years):
        # Explicit edition year contradicts the corpus guideline version (e.g., 2013 EULAR vs 2023 EULAR).
        return AuthorityBinding(phrase, AuthorityBindingStatus.UNRESOLVED)

    return AuthorityBinding(phrase, AuthorityBindingStatus.RESOLVED, target)
