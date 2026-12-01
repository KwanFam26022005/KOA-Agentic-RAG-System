# Reproduce the archived results

## Verify the package

Run from the repository root with Python 3.10 or later:

```sh
python src/verify_results.py
```

The standard-library verifier checks 132 files against the SHA-256 manifest and recomputes the bilingual retrieval, external verifier and end-to-end KOA evaluation tables. It reports `files_verified: 132` and `model_calls: 0`. [Verifier](../src/verify_results.py) · [Package manifest](../src/package_files.json) · [Expected results](../data/expected_results.json)

Open the [offline replay file](../src/demo/replay.html) from a local clone in a browser. It presents stored research traces in Vietnamese with embedded styles and makes 0 model calls. The research workspace recorded 110/110 offline regression checks. This repository also has a pytest suite for the public projections, figures and documentation. [Research snapshot notes](../src/README.md)

## Rebuild the showcase assets

Install Matplotlib, Pillow and pytest in your Python environment:

```sh
python -m pip install matplotlib Pillow pytest
```

From the repository root, run:

```sh
python tools/figures/results.py
python tools/figures/diagrams.py
python tools/demo/build_demo.py
python -m pytest -q
```

The results script loads the archived numerical projections through `stats.py`. The diagrams adapt the final report and poster figures in English. Both write PNG and SVG files to `assets/figures/`. The demo script builds the SVG and GIF in `assets/demo/` from the same fixed Q01 timeline. Matplotlib renders the GIF frames and Pillow encodes the 14-second loop. [Results generator](../tools/figures/results.py) · [Diagram generator](../tools/figures/diagrams.py) · [Demo generator](../tools/demo/build_demo.py)

To rebuild the 32-second product walkthrough and its README GIF, make FFmpeg with `libx264` available on your `PATH` and run `python tools/demo/build_walkthrough.py`. The walkthrough illustrates the same archived Q01 trace, with captions rendered into the video and zero model calls. [Walkthrough generator](../tools/demo/build_walkthrough.py)

The pytest run skips two archived-runtime checks in a clean clone. Those checks require the original call ledger and KOA prediction traces. Full live experiment replication also requires authorized access to the original evidence corpus, licensed source texts, frozen model artifacts and provider settings. [Data dictionary](../data/README.md) · [Data terms](../data/LICENSE-DATA.md)
