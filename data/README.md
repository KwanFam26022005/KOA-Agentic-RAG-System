# Archived evaluation projections

| File | Records | Contents |
|---|---|---|
| [retrieval_scores.csv](retrieval_scores.csv) | 200 query-variant and configuration rows | 20 bilingual intents and five rankers, with counts of obligations covered by the first eight results. |
| [external_relations.csv](external_relations.csv) | 240 pair and run rows | 120 MedAESQA pairs in each run, with published relation labels, three predictions and escalation status. |
| [koa_scorecard.csv](koa_scorecard.csv) | 192 intent, arm and run rows | 24 intents × 4 arms × 2 runs, with original and reassessed scores, literal-rule control, corrected-reference scores and stored outcomes. |
| [expected_results.json](expected_results.json) | Aggregate tables and provenance | Results under the recorded scoring protocols, source hashes and the corrected KOA reference (v2) hash. |

Column names and record IDs match the archived study records. The projections contain scores, labels and minimal identifiers. Access to the full guideline and evidence records is governed by the source terms. The KOA labels are AI-assisted and belong to an exposed development set. The study had no qualified clinical reviewer. The external verifier labels come from the published MedAESQA human annotations. [Study terminology](../src/docs/scientific_nomenclature.md) · [Data terms](LICENSE-DATA.md) · [MedAESQA](https://doi.org/10.17605/OSF.IO/ydbzq)
