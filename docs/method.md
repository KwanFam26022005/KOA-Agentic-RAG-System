# EV-ARAG method

EV-ARAG stands for Evidence-Verified Agentic Retrieval-Augmented Generation. The prototype separates evidence sufficiency before generation from claim verification after generation. The controller preserves the issuing body, edition and applicability conditions when it selects and packages evidence.

## Runtime stages

1. **Plan and retrieve.** Hydrogen breaks a question into obligations and produces queries. The controller resolves the source scope. Multilingual MiniLM ranks evidence locally and supplies an initial bundle of up to eight units, including parent context where needed.
2. **Check sufficiency (PRE).** Decision-1 labels evidence sufficiency per obligation and identifies supporting IDs and relevant conditions. A gap can trigger one targeted retrieval pass. The controller retains pinned support, admits new IDs into the bundle and reruns PRE if the bundle changes. An empty set of allowed citation IDs leads to abstention.
3. **Draft, verify and release (POST).** Hydrogen drafts from the final bundle and decomposes the draft into verbatim verification units with validated segment boundaries. Decision-1 checks support, citation entailment, conditions and counter-evidence. Flagged units can receive a Neon review. Deterministic aggregation preserves hard negative verdicts. The release policy keeps eligible segments and their citations in draft order. It can return a full or partial answer, present conflicting positions with their sources, or abstain. Technical failures have a separate outcome.

[Architecture diagram (SVG)](../assets/figures/architecture.svg) · [Method implementation](../src/ev_arag/method.py) · [Release policy](../src/ev_arag/release.py)

## Comparison arms

| Arm | What changes |
| --- | --- |
| RAG | Uses the shared planner and initial retrieval. It applies structural checks to the draft. |
| RAG+POST | Uses the same draft as RAG, then applies decomposition, POST, conditional Neon verification and selective release. |
| EV-ARAG | Adds PRE and bounded corrective retrieval. The resulting evidence bundle and allowed citation IDs can differ from the baseline inputs. |
| EV-ARAG+DC | Replays an alternative dependency-closure release policy on stored EV-ARAG verification states. The replay makes 0 additional model calls. |

The RAG and RAG+POST comparison measures the effect of their downstream verification and release path on a shared draft. The EV-ARAG and RAG+POST comparison combines changes to the evidence bundle, citation permissions and verification context. The dependency-closure replay changes only the release policy. [Evaluation results](results.md)

## Q01 walkthrough

The archived hardened run asked which imaging tests were inappropriate for diagnosing knee osteoarthritis and which test was first-line when imaging was warranted. The animation paraphrases the archived question and answer.

1. The planner set O1 for inappropriate imaging and O2 for first-line imaging when indicated.
2. MiniLM returned eight units. Four came from ACSQHC, three from NICE and one from VA/DoD.
3. The first PRE check marked O1 sufficient and O2 partial.
4. One corrective retrieval pass returned eight ranked candidates. The controller repacked the bundle while retaining pinned evidence.
5. The second PRE check marked both obligations sufficient.
6. Hydrogen drafted and decomposed the answer into one unit, U1. POST marked it supported, with citation entailment and no counter-evidence. The Neon review was skipped for this unit.
7. The policy released U1 as `FULL` with three citation IDs, ACSQHC `794b`, ACSQHC `0c21` and VA/DoD `becf`.

[Walkthrough video (MP4)](../assets/demo/ev-arag-walkthrough.mp4) · [Animated flow diagram](../assets/demo/ev-arag-flow.svg) · [Offline replay file](../src/demo/replay.html)
