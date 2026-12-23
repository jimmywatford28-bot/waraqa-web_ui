<div align="center">

# Waraqa

**Fast, offline Arabic OCR for modern and classical (*turath*) printed books — in 24 MB on CPU.**

[![License](https://img.shields.io/badge/License-Apache_2.0-0f766e.svg)](https://github.com/ieasybooks/waraqa/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](https://github.com/ieasybooks/waraqa/blob/main/pyproject.toml)
[![PyPI](https://img.shields.io/pypi/v/waraqa.svg)](https://pypi.org/project/waraqa/)
[![ONNX CPU](https://img.shields.io/badge/Reader-24_MB_ONNX_CPU-18181b.svg)](#models)
[![Hugging Face](https://img.shields.io/badge/Models-ieasybooks--org%2Fwaraqa-f59e0b.svg)](https://huggingface.co/ieasybooks-org/waraqa)

<br />

<img src="https://raw.githubusercontent.com/ieasybooks/waraqa/main/assets/example.png" alt="Classical Arabic book scan converted by Waraqa v1" width="100%" />

</div>

<br />

Waraqa turns scanned Arabic PDFs and text-line images into clean **EPUB**, **Word (`.docx`)**, **Markdown**, **HTML**, **per-page JSONL / TXT**, and **searchable PDF** — running locally on a normal CPU with no GPU, no PyTorch, and no API keys.

- **Tiny & CPU-only:** `24 MB` ONNX line reader (`14 MB` INT8 option; `~224 MB` total when auto-downloading the full-book layout & table models on first PDF run).
- **Fast on normal hardware:** `~80 ms/line` single-thread, or `~2–3 s/page` end-to-end PDF book conversion with `--workers 4`.
- **Faithful to the page:** Keeps printed *tashkeel*, `ي`/`ى`, `ة`/`ه`, `٠-٩`/`0-9`, and Quranic glyphs (`﴾ ﴿ ﷺ`).
- **Whole-book aware:** Understands headings, *matn*, *sharh*, *marginalia*, footnotes, poetry couplets, tables, and rotated pages.
- **No refusals:** 100% offline — no cloud `RECITATION`/`SAFETY` blocks, and a CTC line reader cannot get stuck repeating text the way a generative model can.

---

## Install

```bash
pip install waraqa
```

<details>
<summary>Install from source with <code>uv</code></summary>

```bash
git clone https://github.com/ieasybooks/waraqa.git
cd waraqa
uv venv && source .venv/bin/activate
uv pip install -e .
```

</details>

---

## Quick Start

### Command Line

```bash
# Convert a scanned PDF -> EPUB, DOCX, Markdown, HTML, JSONL, TXT, searchable PDF
waraqa book.pdf -o out/

# Use multiple CPU cores and keep strict page breaks across DOCX/MD/HTML/EPUB
waraqa book.pdf -o out/ --workers 4 --page-breaks

# Read single text-line images (or add --page for full-page images)
waraqa line.png
```

Useful flags: `--pages 1-20`, `--title "عنوان الكتاب"`, `--page-breaks`, `--page-separator "--- ص {page} ---"`, `--version v1-int8` (14 MB edge model).

### Web interface

```bash
pip install "waraqa[web]"      # from a checkout: pip install -e ".[web]"
waraqa web --open              # http://127.0.0.1:7860
```

A local page, in English and Arabic, for everything above: drop in PDFs, page images or line images, follow the run
page by page, compare each scan with its text and line roles (*matn*, *sharh*, footnotes, ...), and download any
output or a ZIP. Finished pages are saved as they are read, so a run can be paused and resumed, also after closing
the app.

- Uploads and results are kept in `~/.waraqa/web` (change with `--data`) until you delete the run.
- **Models folder** (`--model-dir DIR`): where the `.onnx` files are, in `models/` and `book/` or all in one folder.
  Missing ones are downloaded into it.
- **Output folder** (`--output-dir DIR`): finished exports are also copied there, in a folder per document.
- **Folder (batch)**: choose a folder, and every PDF in it and its subfolders is read, one by one. The results get the same
  subfolders, with a folder per PDF. The batch is kept as a project under *Runs*: open it at any time, also while it is
  still reading, to go through the books folder by folder, correct them and tick them off. The PDFs are read where they
  are and never changed. Only on the computer that runs Waraqa.
- **Open project**: the results folder is the project. Copy all of it (also the hidden `.waraqa` inside) to another
  computer, or keep it on a USB drive, and open it there to go on. The PDFs are not needed for reviewing and correcting,
  only for unfinished books and searchable PDFs; they can be copied into the folder too. One computer at a time.
- **Correct line types**: right-click a line, in the scan or the text, to make it body text, a heading, a footnote and so
  on. Shift or Ctrl selects several lines.
- **Export** tab: once a run is finished, choose what to leave out (page headers, headings, footnotes or margin notes)
  and update the files, as often as you like, without reading the pages again.
- There is no login. The app only listens on your own computer unless you change `--host`.
- The same actions are available over HTTP; see **Parse config → API** in the page.

### Desktop app

The same interface as an app for macOS, Windows and Linux, with the models included, so it needs no Python and no
connection. Installers are on the [releases page](https://github.com/jimmywatford28-bot/waraqa-web_ui/releases); to build your own, see
[desktop/README.md](desktop/README.md). They are not code-signed, so on first start:

- macOS 15 or later: open it once, then allow it in System Settings → Privacy & Security → Open Anyway.
- Windows: More info → Run anyway.
- Linux: prefer the `.deb`; for the AppImage, run `chmod +x` on it first.

### Python

```python
from waraqa import Waraqa

ocr = Waraqa.from_hub("v1")
print(ocr.read("line.png"))
```

```python
from waraqa.book import convert

result = convert("book.pdf", "out/", workers=4, page_breaks=True)
for page in result.pages:
    print(page.page_number, page.parts()["footnotes"])
```

---

## Benchmarks

Waraqa v1 (package 0.1.2, commit `03920c5`) was benchmarked on the **full** public sets — all 13 KITAB-Bench OCR sets (3,760 items), all 400
Misraj-DocOCR pages and all 62 reviewed KITAB-PDF pages — plus a 50-page classical-book case study
(Al-Ghayah-50), against Nuqta-0.8B and Nuqta-4B, Qari-0.4.0, Gemini 3.8 Flash, Tahweel and Tesseract 5, using the
unchanged upstream scorers: KITAB-Bench's official scorer and Nuqta's implementation of the Misraj-DocOCR (Baseer)
metrics, since Misraj published no scoring code. Full tables, 95% confidence intervals, long-tail diagnostics,
the speed method and every deviation from the pre-registered plan are in **[BENCHMARKS.md](BENCHMARKS.md)**;
training-data overlap screens for Waraqa, Nuqta and Qari are in **[CONTAMINATION.md](CONTAMINATION.md)** (no
screen is possible for Gemini, Tahweel or Tesseract). The competitor runners are in
[`eval/competitors/`](eval/competitors/), per-item outputs, run configs and score files are in the
[v0.1.2 release](https://github.com/ieasybooks/waraqa/releases/tag/v0.1.2), and [`eval/REPRODUCE.md`](eval/REPRODUCE.md) shows how to re-run or re-score
everything. A side-by-side viewer with real pages and verbatim outputs from six of the seven systems is [here](https://9pnhlfpc845l957oi543doi5fdb94plx.pastehtml.dev/).

> On full machine-printed Arabic benchmarks (KITAB printed 5 sets, `n = 1,750`), Waraqa (`224.1 MB` complete CPU pipeline) achieves **2.22% CER** — **0.38 pp ahead of** Nuqta-4B (`2.60%`, `9.75 GB GPU`; 95% CI [-0.67, -0.12] pp). On handwriting, medieval manuscripts, antique print, and street signs (KITAB out-of-scope 8 sets, `n = 2,010`), Nuqta-4B scores lower (Nuqta-4B `26.13%` vs Waraqa `39.93%`) but the gap is **not statistically significant**; Δ = `+13.79 pp`, 95% CI [-3.62, +25.23] pp.

The verdict compares Waraqa with Nuqta-4B only, the pair fixed before the runs (paired bootstrap p = 0.0033). Waraqa has the lowest KITAB Printed-5 error of all seven systems, but with Holm correction across the 21 row tests that lead is not significant (adjusted p = 0.056), so it is not bolded. The official KITAB macro, which rounds each set's CER to a whole percent before averaging, gives 2.40% vs 2.60%. Most of the lead comes from one set: per set, Waraqa minus Nuqta-4B is -2.01 (ArabicOCR), -0.89 (Hindawi), -0.30 (SynthesizeAr), +0.51 (PATS-OCR), +0.78 (ISI-PPT) points, and without ArabicOCR (50 items) the average is 2.77% vs 2.75%. Waraqa's development checks evaluated every item of ArabicOCR, Hindawi and PATS-OCR, plus 100 of 500 SynthesizeAr items (and 9 more with identical references) and 149 of 500 ISI-PPT items, and 50 Hindawi pages come from books sampled into its training corpus; see [CONTAMINATION.md](CONTAMINATION.md). On the items it never saw during development, it scores 3.59% vs 3.84% for Nuqta-4B on SynthesizeAr and 4.28% vs 3.56% on ISI-PPT.

Out of scope, Waraqa (39.93%) is clearly behind Nuqta-0.8B (17.77%; Δ = +22.15 pp, 95% CI [+20.36, +24.31] pp, p = 0.0001). Nuqta-4B's interval is wide because two of its 2,010 outputs (one on KHATT-Para and one on HistoryAr) repeat until its token limit; with the optional clip rule in Nuqta's scorer, its out-of-scope average is 15.73%.

| System | Model size | KITAB Printed-5 CER ↓ | KITAB All-13 CER ↓ | Misraj plain CER ↓ | KITAB-PDF plain CER ↓ | Al-Ghayah CER ↓ | Median s/page ↓ |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Waraqa v1 (CPU) | 224.1 MB | 2.22% | 25.42% | 19.68% | 19.21% | 1.07% | 1.21 s |
| Nuqta-0.8B (GPU) | 1.82 GB | 3.03% | 12.10% | 10.34% | 13.49% | 0.63% | 3.99 s |
| Nuqta-4B (GPU) | 9.75 GB | 2.60% | 17.08% | 12.18% | 11.19% | 0.49% | 8.14 s |
| Qari-0.4.0 (GPU) | 9.19 GB | 23.44% | — | 50.18% | 24.17% | 1.53% | 9.45 s |
| Gemini 3.8 Flash (cloud) | cloud | 91.87%† | — | 10.94% | 12.50% | 4.76% | — |
| Tahweel (cloud) | cloud | 2.84% | — | 20.87% | 17.64% | 3.80% | — |
| Tesseract 5 (CPU) | 12.6 MB | 16.74% | — | 25.82% | 24.61% | 6.90% | 0.40 s |

<sub>† Gemini reads most printed pages almost perfectly: its median page CER is 0.00%–5.36% on each Printed-5 set. The average comes from 42 overlong answers, many of them English reasoning about the image instead of the transcription, and 212 empty `RECITATION`/`SAFETY` refusals scored as complete misses (86 of 200 KITAB Hindawi pages; on the Hindawi pages it answered, its CER is 2.33%). With the overlong answers clipped, its Printed-5 CER is 24.00%.</sub>

<sub>CER, lower is better. **Bold** marks a statistically significant winner after Holm correction across all
seven systems; no column above has one. **Plain CER**, a metric this harness adds, flattens tables to text for every engine,
because Qari, Tahweel and Tesseract output no table markup (table-structure scores are in BENCHMARKS.md).
KITAB All-13 is shown only for systems run on all 13 sets. **Long outputs:** every output is scored in full. With
the optional clip rule in Nuqta's scorer, marked not official there (each output cut at twice the reference length + 20
characters), Nuqta-4B's All-13 falls from
17.08% to 10.68% (two
outputs repeat until its 8,192-token limit; with Salah's published preprocessing, page enlargement on KITAB Hindawi
only, it is 13.74% unclipped), Qari's Printed-5 from 23.44% to 10.67%, and Gemini's
Printed-5 from 91.87% to 24.00%. Most of Gemini's error comes from a few answers that include its
reasoning text, plus 218 empty `SAFETY`/`RECITATION` refusals out of 2,262 items; its 8,192-token limit also
counts thinking, and re-running its 33 cut-off rows with the API default of 65,536 tokens gives 59.70% unclipped. Qari's KITAB Hindawi
CER also drops from 30.80% to 13.15% when its pages are enlarged the way
Nuqta's are, and the same enlargement takes Tesseract's Printed-5 from 16.74% to 12.86%
(KITAB Hindawi 30.94% to 11.55%). Decoding Qari with its model card's sampling settings (temperature 0.7, top-p 0.8, top-k 20, one fixed
seed per page) instead of greedily changes its Printed-5 from 23.44% to 21.80%, mostly through outputs that
run to the token limit (SynthesizeAr 6 → 2 such pages; PATS-OCR and ISI-PPT one new each), and its
Misraj-DocOCR MARS from 35.66 to 36.57. **Misraj engine effect:** Salah's archived vLLM outputs for Nuqta-4B score 12.14% Baseer CER on
Misraj-DocOCR vs 14.99% in our transformers run (Baseer CER, not the plain CER
in the table); one page loops under
transformers but not in his file, and swapping in his output for that page alone gives 11.59% Baseer CER. **Speed** is the
median seconds per page on the same 100 pages, timed in one idle session: Waraqa and Tesseract on an Intel i7-14700F
(4 ONNX or Tesseract threads), Nuqta and Qari on an RTX 4070 in BF16 with transformers at batch size 1 (not batched
vLLM serving). CPU and GPU times are different hardware; cloud services are timed separately in BENCHMARKS.md.</sub>

Earlier versions of this README reported 15–30-item samples per set. Following
[issue 9](https://github.com/ieasybooks/waraqa/issues/9), they were replaced by these full-set results.

<img src="https://raw.githubusercontent.com/ieasybooks/waraqa/main/assets/benchmarks_pareto.svg" alt="KITAB CER vs model size for each system" width="100%" />

### Model files <a id="models"></a>

| Checkpoint | Size | KITAB Printed-5 CER | Al-Ghayah-50 CER | Median s/page | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `models/v1.onnx` *(FP16 weights, default)* | 24.3 MB | 2.22% | 1.07% | 1.21 s | Default reader |
| `models/v1-int8.onnx` *(per-tensor QInt8)* | 14.4 MB | 2.22% | 1.07% | 1.03 s | Smaller download |
| `pytorch/v1.safetensors` *(FP32)* | 47.1 MB | — | — | — | For fine-tuning & research (not benchmarked) |

<sub>Sizes are the line-reader files; the full-book pipeline also downloads the layout and table models on first
PDF run (~224 MB in total, the size used in the benchmark tables).</sub>

---

## Known Limitations

Waraqa v1 is specialized for **printed Arabic books**. It is currently weaker on:
- **Handwriting, manuscripts, antique print and scene text** (trained on printed typography only): 39.93% average
  CER on the 8 KITAB out-of-scope sets, vs 17.77% for Nuqta-0.8B.
- **Mixed documents and tables** (Misraj-DocOCR, KITAB-PDF): 19.68% plain CER on Misraj-DocOCR vs
  10.34% for Nuqta-0.8B, and weaker table structure.
- **Heavily watermarked bilingual forms** (e.g., Arabic + French certificates)

---

[Run the synthetic Arabic table benchmark](eval/tables/README.md) to measure table structure, line placement, reading order, recognition and export independently.

## Architecture & Reproducibility

<details>
<summary>How the pipeline works</summary>

- **Line reader (`11.78M` params, `H=64`):** Asymmetric CNN (`8×` vertical, `4×` horizontal) + depthwise Conv1d positional encoding + 6-layer Pre-Norm Transformer (`d=384`, `6` heads) + visual-order CTC (`224` classes) + UAX #9 BiDi reconstruction.
- **Whole-book ONNX models:** PaddleOCR PP-OCRv5 line detector (`lines.onnx`), 20-class Docling Heron *turath* layout detector (`layout.onnx`), SLANet+ table grid (`tables.onnx`), couplet pairing transformer (`couplets.onnx`), and confidence-gated Latin fallback (`english.onnx`).

</details>

<details>
<summary>Reproduce data preparation, training, quantization &amp; evaluation</summary>

```bash
uv pip install -e ".[dev,data,train,bench]"

# 1. Fonts & Arabic text corpus
python data/fetch_fonts.py --out data/fonts --core-only
python data/build_corpus.py --out-corpus data/corpus.txt

# 2. Real-book line alignment (forced alignment + optional PDF/EPUB consensus)
python data/build_real_lines.py seemorg --checkpoint runs/seed.safetensors --pages 1600 --out data/real_seemorg
python data/align_books.py prepare --pdf book.pdf --epub book.epub --reader runs/seed.onnx --work-dir data/work/book1

# 3. Train reader & export compact ONNX checkpoints
python train/reader.py \
  --base v9 --data data/real_seemorg --synth-corpus data/corpus.txt --fonts-dir data/fonts \
  --synth-ratio 0.35 --val-data data/val_lines --d 384 --heads 6 --line-height 64 --amp \
  --out runs/v1/waraqa-fp32.onnx --name v1

python train/quantize.py --src runs/v1/waraqa-fp32.onnx --out runs/v1/v1.onnx --mode fp16w --version v1
python train/quantize.py --src runs/v1/waraqa-fp32.onnx --out runs/v1/v1-int8.onnx --mode int8 --version v1-int8

# 4. Evaluate & test
python eval/benchmark.py lines --model runs/v1/v1.onnx --data data/test_lines
ruff check . && ruff format --check . && pytest -q
```

</details>

---

## Credits & License

Apache-2.0 — see [LICENSE](https://github.com/ieasybooks/waraqa/blob/main/LICENSE) and [NOTICE](https://github.com/ieasybooks/waraqa/blob/main/NOTICE).

Built on the architecture and book pipeline of [Ketab OCR](https://github.com/iw4p/ketab-ocr) (Apache-2.0), with [Docling Heron](https://huggingface.co/ds4sd/docling-layout-heron) (Apache-2.0), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) (Apache-2.0), and [seemorg/books-ocr](https://huggingface.co/datasets/seemorg/books-ocr) (MIT).
