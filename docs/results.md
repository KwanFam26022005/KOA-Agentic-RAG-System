# Results and interpretation

The initial run and hardened replication reused the same evaluation sets. The end-to-end results show **no established advantage** for EV-ARAG over the baselines on this exposed development cohort. [Archived scores and labels](../data/README.md)

## Bilingual retrieval

Coverage@8 is the fraction of obligations with an accepted evidence ID among the first eight retrieved units. The reported mean gives equal weight to the English and Vietnamese queries for each of the 20 intents, then averages across intents.

| Retriever | English | Vietnamese | Mean Coverage@8 |
| --- | ---: | ---: | ---: |
| MedCPT | 72.5% | 17.5% | 45.00% |
| BM25 with headings | 80.0% | 25.0% | 52.50% |
| Reciprocal rank fusion (RRF), text only | 75.0% | 30.0% | 52.50% |
| RRF with headings | 75.0% | 30.0% | 52.50% |
| Multilingual MiniLM | 82.5% | 70.0% | 76.25% |

The secondary MiniLM versus heading-aware RRF comparison was +23.75 percentage points (95% stratified paired bootstrap interval 12.50–36.25). MiniLM had 10 wins, 9 ties and 1 loss over 20 paired intents. The Holm-adjusted sign-permutation *p* value was 0.032. This comparison concerns retrieval coverage on the evaluated intents. [Retrieval figure](../assets/figures/results-retrieval.svg) · [Scores](../data/retrieval_scores.csv)

## External verifier accuracy

| Verifier | Initial correct | Hardened correct |
| --- | ---: | ---: |
| Hydrogen | 66/120 | 70/120 |
| Decision-1 | 65/120 | 66/120 |
| Decision-1 + Neon | 61/120 | 63/120 |
| Always neutral | 60/120 | 60/120 |

Accuracy uses the 120 planned MedAESQA pairs as the denominator. The confusion matrices show completed classifications. The hardened Decision-1 + Neon arm had one technical failure that contributes to the accuracy denominator. [Confusion matrices](../assets/figures/results-verifier.svg) · [Pair-level results](../data/external_relations.csv)

## Correct-answer coverage

Correct-answer coverage (CAC) counts correct substantive answers on the 20 at least partially addressable KOA intents using corrected reference v2. Correct conditional answers to partially addressable questions can earn credit. Abstentions, technical failures and answers that only state a limitation earn zero.

| Arm | Initial CAC (95% Wilson CI) | Hardened CAC (95% Wilson CI) |
| --- | ---: | ---: |
| RAG | 10/20 (29.9–70.1%) | 13/20 (43.3–81.9%) |
| RAG+POST | 10/20 (29.9–70.1%) | 13/20 (43.3–81.9%) |
| EV-ARAG | 12/20 (38.7–78.1%) | 12/20 (38.7–78.1%) |
| EV-ARAG+DC | 12/20 (38.7–78.1%) | 12/20 (38.7–78.1%) |

The Wilson intervals describe each arm's CAC. The observations are paired across arms and runs, with dependence among some intents. Three intents changed correctness across runs in each baseline arm, and two changed in EV-ARAG. The corrected reference scores the archived outputs under clarified source requirements. [CAC figure](../assets/figures/results-cac.svg) · [Scorecard](../data/koa_scorecard.csv)

## Release outcomes and resource use

| Arm | Correct | Released but wrong | Abstained | Technical failure |
| --- | ---: | ---: | ---: | ---: |
| RAG | 23 | 6 | 9 | 2 |
| RAG+POST | 23 | 6 | 9 | 2 |
| EV-ARAG | 24 | 5 | 10 | 1 |

Each row pools 40 attempts from two runs on the same 20 intents. Abstention indicates an intentional release decision. Technical failure indicates an execution problem. [Outcomes figure](../assets/figures/results-outcomes.svg)

In the hardened run, the conservative standalone cost estimate was USD 0.038 per correct answer for RAG, USD 0.073 for RAG+POST and USD 0.063 for EV-ARAG. Cost per correct answer divides archived conservative campaign cost by the corresponding number of correct answers under reference v2. Projected standalone P95 API service time for EV-ARAG was 31.4 s across 24 intents. [Archived cost and latency aggregates](../data/expected_results.json)
