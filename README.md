# PDF Translator

A desktop app that translates PDF files into 50+ languages while preserving the original layout — fonts, images, columns, background colours, and page structure stay intact.

## Requirements

- Python 3.10 or newer
- Windows (font detection uses `C:\Windows\Fonts`)
- Internet connection (uses Google Translate)

## Installation

```bash
pip install -r requirements.txt
```

## Running

Double-click `run.bat`, or from a terminal:

```bash
python app.py
```

## Usage

1. Click **Add Files** and select one or more PDF files
2. Set **From** (leave on Auto-detect) and **To** (pick your target language)
3. Optionally change the **Output folder** — defaults to the same folder as the source file
4. Click **Translate** and watch the progress bar and log
5. Find the translated PDF next to the original (e.g. `catalog_de.pdf`)

You can queue multiple PDFs and they are translated in sequence. Translation can be cancelled at any time.

---

## How it works

### 1. Text extraction
Each page is scanned with [PyMuPDF](https://pymupdf.readthedocs.io/) (`page.get_text("dict")`), which returns every text line with its exact bounding box, font size, bold/italic flags, and colour. Images and vector graphics are not touched.

### 2. Translation
Each line is sent to Google Translate via the [`deep-translator`](https://github.com/nidhaloff/deep-translator) library. Lines are translated one at a time to preserve layout context. Long lines are chunked at sentence boundaries to stay within the API character limit.

Pure numbers, punctuation, and single characters are skipped to reduce unnecessary API calls.

### 3. Background colour detection
Before erasing any text, the page is rendered to a pixmap at 72 DPI. For each text line, pixels are sampled from the rows immediately above and below the bounding box — areas unlikely to contain text pixels. The median RGB value across those samples becomes the fill colour used during redaction, so coloured headers, highlighted rows, and tinted sections keep their original background rather than turning white.

A contrast check (BT.601 relative luminance) then adjusts the translated text colour if needed: white text on a blue header stays white; white text that would land on a white background becomes black.

### 4. Redaction
The original text is erased using PyMuPDF's redaction API (`add_redact_annot` + `apply_redactions`). Each line is filled with its detected background colour. Images are excluded from redaction and remain untouched.

### 5. Text insertion
Translated text is written back into the same bounding box using PyMuPDF's `TextWriter` API with real Windows TTF/TTC system fonts. This is the only PyMuPDF path that correctly encodes the full Unicode range — Cyrillic, Greek, CJK, Arabic, etc. Built-in PDF fonts (Helvetica, Times, etc.) are limited to basic Latin and produce `?` for anything outside that range.

Font matching:

| Script | Fonts tried (in order) |
|---|---|
| Latin, Cyrillic, Greek, Vietnamese, … | Segoe UI → Calibri → Arial → Tahoma → Verdana |
| Chinese, Japanese, Korean | MS YaHei → SimSun → MS Gothic → Malgun Gothic → Meiryo |
| Bold | Bold variant of the matched font (e.g. `segoeuib.ttf`) |
| Italic | Italic variant (e.g. `segoeuii.ttf`) |

If translated text is longer than the original box, the font size is scaled down in steps (100% → 90% → 80% → 70%) until it fits. Text is always written exactly once to prevent overlapping.

### 6. Output
The modified document is saved with font subsetting and stream compression (`garbage=4, deflate=True`) to keep file sizes reasonable.

---

## Known limitations

| Limitation | Reason |
|---|---|
| Text inside images is not translated | OCR is required — not implemented |
| Complex RTL text (Arabic, Hebrew) may have ordering issues | PyMuPDF's `TextWriter` does not apply Unicode bidirectional (BiDi) shaping |
| Scanned PDFs (image-only) produce no output | No selectable text exists to extract |
| Very tight multi-column layouts may shift slightly | Translated text length varies; font is scaled down but box position is fixed |
| Windows only | Font discovery relies on `C:\Windows\Fonts` |

---

## Roadmap

**OCR support for scanned PDFs**
Integrate [Tesseract](https://github.com/tesseract-ocr/tesseract) via `pytesseract` to detect and translate text embedded in images, overlaid as a transparent layer.

**Better RTL language support**
Use [`python-bidi`](https://github.com/MeirKriheli/python-bidi) and [`arabic-reshaper`](https://github.com/mpcabd/python-arabic-reshaper) to correctly reshape and reorder Arabic and Hebrew text before insertion.

**Translation memory / caching**
Cache results in a local SQLite database keyed by source text + language pair. Repeated strings (headers, footers, product names) are translated once and reused across runs.

**Paid translation API option**
Add a toggle for DeepL or the Claude / OpenAI API. These produce significantly better results for technical documents and domain-specific terminology.

**Glossary / term protection**
Let the user supply a CSV of `source term → target term`. Terms are substituted after translation to protect brand names, product codes, and technical identifiers.

**Paragraph-level translation**
Group lines into full paragraphs before sending to the API. More context produces more natural output, especially for flowing prose.

**DOCX intermediate format**
Convert PDF → DOCX via [`pdf2docx`](https://github.com/dothinking/pdf2docx), translate the DOCX (better table and style support), then convert back. Would significantly improve fidelity on complex layouts.

**Web / API interface**
Wrap the engine in a FastAPI backend with a drag-and-drop frontend, enabling use from any device without a local Python install.
