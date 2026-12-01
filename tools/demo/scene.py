"""Paraphrased Q01 trace from the archived hardened run."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    detail: str
    node: str
    start: float
    dur: float


WIDTH, HEIGHT = 960, 540
LOOP_SECONDS = 14.0
QUESTION = (
    "Which imaging tests are inappropriate for diagnosing knee OA,",
    "and which is first-line when imaging is warranted?",
)
INITIAL_SOURCES = (("ACSQHC", 4), ("NICE", 3), ("VA/DoD", 1))
INITIAL_UNIT_COUNT = sum(count for _, count in INITIAL_SOURCES)
CORRECTIVE_CANDIDATES = 8
RELEASE_ANSWER = "MRI, CT and ultrasound are inappropriate for diagnosis. X-ray is first-line when indicated."
RELEASE_CITATIONS = (("ACSQHC", "794b"), ("ACSQHC", "0c21"), ("VA/DoD", "becf"))

# The second row runs right to left. Coordinates are in viewport pixels.
NODES = {
    "input": (36, 156, 198, 76),
    "plan": (266, 156, 198, 76),
    "retrieve": (496, 156, 198, 76),
    "pre1": (726, 156, 198, 76),
    "correct": (726, 267, 198, 76),
    "pre2": (496, 267, 198, 76),
    "verify": (266, 267, 198, 76),
    "release": (36, 267, 198, 76),
}

NODE_SUBTITLES = {
    "input": "Q01 · Paraphrased",
    "plan": "Two obligations",
    "retrieve": f"MiniLM · top {INITIAL_UNIT_COUNT}",
    "pre1": "O2 partial",
    "correct": f"1 pass · {CORRECTIVE_CANDIDATES} candidates",
    "pre2": "Both sufficient",
    "verify": "One claim unit (U1)",
    "release": f"FULL · {len(RELEASE_CITATIONS)} citations",
}

STEPS = [
    Step("question", "Input question",
         "One archived knee OA guideline question from the hardened run.\n"
         "The offline replay makes 0 model calls.", "input", 0.0, 1.5),
    Step("plan", "Plan obligations",
         "O1 · Identify inappropriate imaging for diagnosis.\n"
         "O2 · Identify first-line imaging when warranted.", "plan", 1.5, 1.5),
    Step("retrieve", "Retrieve evidence",
         f"MiniLM retrieves {INITIAL_UNIT_COUNT} units for the initial evidence bundle.\n"
         + " · ".join(f"{source} {count}" for source, count in INITIAL_SOURCES), "retrieve", 3.0, 1.5),
    Step("pre-one", "PRE round 1",
         "O1 sufficient · O2 partial\n"
         "The remaining evidence gap for O2 triggers a corrective pass.", "pre1", 4.5, 1.5),
    Step("corrective", "Corrective retrieval",
         f"1 pass · {CORRECTIVE_CANDIDATES} candidates\n"
         "Add new evidence while retaining units that already support obligations.", "correct", 6.0, 1.75),
    Step("pre-two", "PRE round 2",
         "O1 sufficient · O2 sufficient\n"
         "Both obligations now have evidence for grounded generation.", "pre2", 7.75, 1.5),
    Step("verify", "Generate + verify",
         "Hydrogen drafts the answer and extracts one claim unit (U1).\n"
         "POST finds support, citation entailment and no counter-evidence.", "verify", 9.25, 2.5),
    Step("release", "Selective release",
         f"U1 released · FULL · {len(RELEASE_CITATIONS)} citations\n{RELEASE_ANSWER}\n"
         + "   |   ".join(f"{source} · {ref}" for source, ref in RELEASE_CITATIONS), "release", 11.75, 2.25),
]
