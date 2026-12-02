# EV-ARAG for Knee Osteoarthritis Guideline QA

An evidence-verified agentic RAG prototype that checks guideline evidence before drafting and verifies claims and citations before release.

[![Animated preview of Q01 splitting into two obligations](assets/demo/ev-arag-flight-preview.webp)](https://cdn.jsdelivr.net/gh/KwanFam26022005/KOA-Agentic-RAG-System@main/assets/demo/ev-arag-flight.mp4)

[Play the full Q01 video (1 min 39 s)](https://cdn.jsdelivr.net/gh/KwanFam26022005/KOA-Agentic-RAG-System@main/assets/demo/ev-arag-flight.mp4) · [Download the MP4](https://raw.githubusercontent.com/KwanFam26022005/KOA-Agentic-RAG-System/main/assets/demo/ev-arag-flight.mp4) · [Vietnamese subtitles (SRT)](assets/demo/ev-arag-flight.vi.srt) · [Evidence workspace replay (MP4)](assets/demo/ev-arag-walkthrough.mp4) · [Animated flow diagram](assets/demo/ev-arag-flow.svg) · [Read the Q01 walkthrough](docs/method.md)

## What it does

- Plans the obligations an answer must satisfy and retrieves up to eight evidence units with multilingual MiniLM.
- Checks evidence sufficiency before generation (PRE). A gap can trigger one corrective retrieval pass.
- Verifies draft segments and citations after generation (POST). A deterministic policy can release all eligible segments, release a partial answer, surface a source conflict, or abstain.

## Architecture

![Three stages of EV-ARAG showing obligation planning and retrieval, the PRE gate and corrective retrieval, and POST verification and selective release](assets/figures/architecture.png)

Hydrogen plans, drafts and decomposes the answer. Decision-1 performs PRE and POST, with a conditional Neon check after POST. The controller preserves negative verdicts when it applies the release policy. [Method and comparison arms](docs/method.md)

## Benchmark and data

The bilingual corpus contains **276 evidence units** from five guideline sources, with 90 parent guidance units and 186 atomic units. There are 237 English and 39 Vietnamese units.

The exposed KOA development set has **24 intents** selected from 55 clusters of LLM-authored questions. The corpus fully addresses 16 intents and partially addresses 4. These 20 intents form the correct-answer coverage (CAC) denominator. The remaining 4 are out of corpus.

The external verifier evaluation uses **120 MedAESQA claim–source pairs** across 39 related groups, with 30 support, 30 contradiction and 60 neutral labels.

![Construction of the evidence corpus and question set, from five sources and 87 draft questions to 24 intents and a 20-intent CAC denominator](assets/figures/data-construction.png)

[Benchmark construction and sources](docs/benchmark.md) · [Archived evaluation tables](data/README.md)

## Results

The end-to-end evaluation shows **no established advantage** for EV-ARAG over the baselines. EV-ARAG scored **12/20** in both runs. RAG and RAG+POST moved from **10 → 13** correct on the same 20 intents. The 95% Wilson intervals show the uncertainty in each arm's CAC.

### Bilingual retrieval

MiniLM reached **76.25% Coverage@8** across 20 bilingual intents (82.5% English, 70.0% Vietnamese). MedCPT reached 45.00%. BM25 with headings, text-only RRF and heading-aware RRF each reached 52.50%. The secondary comparison of MiniLM with heading-aware RRF was +23.75 percentage points (10 wins, 9 ties, 1 loss, Holm-adjusted *p* = 0.032).

![Grouped bars showing Coverage@8 by retriever and query language, with MiniLM at 82.5% in English and 70.0% in Vietnamese](assets/figures/results-retrieval.png)

### External verifier evaluation

| Verifier | Initial | Hardened |
| --- | ---: | ---: |
| Hydrogen | 66/120 | 70/120 |
| Decision-1 | 65/120 | 66/120 |
| Decision-1 + Neon | 61/120 | 63/120 |
| Always neutral | 60/120 | 60/120 |

![Confusion matrices for the three verifiers on the hardened MedAESQA run](assets/figures/results-verifier.png)

One hardened Decision-1 + Neon pair ended in a technical failure. It counts in the accuracy denominator.

### End-to-end QA

| Arm | Correct out of 20, initial → hardened | Hardened CAC (95% Wilson CI) |
| --- | ---: | ---: |
| RAG | 10 → 13 | 65% (43.3–81.9%) |
| RAG+POST | 10 → 13 | 65% (43.3–81.9%) |
| EV-ARAG | 12 → 12 | 60% (38.7–78.1%) |
| EV-ARAG+DC | 12 → 12 | 60% (38.7–78.1%) |

![Correct-answer coverage for four systems in two runs, with 95% Wilson intervals](assets/figures/results-cac.png)

### Release outcomes and cost

| Arm | Correct | Released but wrong | Abstained | Technical failure |
| --- | ---: | ---: | ---: | ---: |
| RAG | 23 | 6 | 9 | 2 |
| EV-ARAG | 24 | 5 | 10 | 1 |

The outcome counts pool two runs of the same 20 intents per arm. In the hardened run, the conservative standalone cost per correct answer was **USD 0.063** for EV-ARAG, USD 0.038 for RAG and USD 0.073 for RAG+POST. EV-ARAG had a projected P95 API service time of **31.4 s**.

![Stacked bars showing correct, released-wrong, abstained and technical-failure counts across the two archived runs](assets/figures/results-outcomes.png)

[Results, scoring definitions and cost accounting](docs/results.md)

## Run it in 1 minute

With Python 3.10+ from the repository root:

```sh
python src/verify_results.py
```

The verifier checks 132 files and recomputes the main evaluation tables from the archived data. Open the [offline replay](src/demo/replay.html) from the local clone in a browser to inspect the stored query traces. Both entry points make **0 model calls**. The original study recorded **110/110** passing offline regression checks.

[Reproduction and asset rebuild instructions](docs/reproducibility.md)

## Repository layout

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Research code, offline result verifier and replay |
| [`data/`](data/) | Archived numerical projections and data terms |
| [`tools/`](tools/) | Figure and animation generators |
| [`assets/`](assets/) | English figures and the Q01 animation |
| [`docs/`](docs/) | Method, benchmark, results and reproduction notes |
| [`tests/`](tests/) | Data, documentation and asset checks |
| [`poster/`](poster/) | Academic poster |

## Limitations

The same small, previously exposed KOA development cohort was used in both runs. The KOA references and semantic judgments were AI-assisted. Hydrogen was used in both generation and offline scoring. The prototype is **not clinically validated**. The corpus covers specific guideline editions, and the results apply to the questions and sources evaluated here.

## Authors and citation

**Phạm Hồng Đăng Khoa** and **Nguyễn Hoàng Khang**. [Research poster (PDF)](poster/poster.pdf) · [Citation metadata](CITATION.cff)

The code in `src/` and `tools/` is available under the MIT License. The data projections carry separate academic-use terms. [MIT License](LICENSE) · [Data terms](data/LICENSE-DATA.md)
