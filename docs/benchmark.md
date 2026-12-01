# Evidence corpus and evaluation sets

## Bilingual KOA evidence corpus

The frozen evidence corpus has 276 units from five guideline sources. The 90 parent guidance units preserve the source and clinical conditions. The 186 atomic units provide narrower retrieval targets and retain links to their parents, so conditions can travel with the retrieved evidence.

| Source edition | Language | Units |
| --- | --- | ---: |
| NICE NG226 (2022) | English | 84 |
| ACSQHC Osteoarthritis of the Knee Clinical Care Standard (2024) | English | 32 |
| EULAR non-pharmacological management recommendations (2023 update, published 2024) | English | 24 |
| VA/DoD non-surgical management guideline (2026) | English | 97 |
| Vietnam Ministry of Health Decision 361/QĐ-BYT (2014) | Vietnamese | 39 |
| **Total** | **237 English · 39 Vietnamese** | **276** |

The construction record lists 245 accepted units and 31 Vietnamese units pending review. The ACSQHC example in the figure is paraphrased from quality statement 2 on page 22. The data release provides scores, labels, outcomes and source identifiers for academic verification. [Corpus construction figure](../assets/figures/data-construction.svg) · [Data terms](../data/LICENSE-DATA.md)

## KOA question intents

An LLM drafted 87 corpus-grounded questions. Filtering removed 10 duplicates or broad questions. The remaining 77 questions formed 55 dependency clusters, from which 24 intents were selected for the exposed development cohort. The corpus fully addresses 16 intents and partially addresses 4. Four intents fall outside the corpus. The 20 at least partially addressable intents form the primary CAC denominator.

The project owner reviewed the AI-assisted answer references, keeping 12 and correcting 12. A source audit checked 46 obligations and corrected six in reference v2. The scoring package retains both the original and corrected judgments. The study used the same KOA development cohort in both runs and had no qualified clinical reviewer. [Archived KOA scorecard](../data/koa_scorecard.csv)

The retrieval evaluation used English and Vietnamese query variants for 20 intents. Its unit of comparison was the intent, averaging the two variants before averaging across intents. [Archived retrieval scores](../data/retrieval_scores.csv)

## External verifier sample

The external evaluation reused 120 claim–source pairs selected from MedAESQA and grouped into 39 related sets. The three-way evaluation has 30 support, 30 contradiction and 60 neutral pairs. The neutral class combines the original neutral and not-relevant labels. These relation labels come from the published human annotations. [MedAESQA](https://doi.org/10.17605/OSF.IO/ydbzq) · [Archived relation labels and predictions](../data/external_relations.csv)
