# PDF Translator

A desktop app that translates PDF files into 50+ languages while preserving the original layout — fonts, images, columns, and page structure stay intact.

---

## Requirements

- Python 3.10 or newer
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

---

## How it works

### 1. Text extraction
Each page is scanned with [PyMuPDF](https://pymupdf.readthedocs.io/) (`page.get_text("dict")`), which returns every text line with its exact bounding box, font size, bold/italic flags, and color. Images and vector graphics are not touched.

### 2. Translation
Each line is sent to Google Translate via the [`deep-translator`](https://github.com/nidhaloff/deep-translator) library. Lines are translated one at a time to preserve layout context. Long lines are chunked at sentence boundaries to stay within the API's character limit.

Short strings that don't need translation (pure numbers, punctuation, single characters) are skipped to reduce API calls.

### 3. Redaction
The original text is erased using PyMuPDF's redaction API (`add_redact_annot` + `apply_redactions`). A white rectangle is drawn over each line's bounding box. Images are excluded from redaction so they remain untouched.

### 4. Text insertion
Translated text is written back into the same bounding box using PyMuPDF's `TextWriter` API with real Windows TTF/TTC system fonts. This is the only path in PyMuPDF that correctly encodes the full Unicode range — Cyrillic, Greek, CJK, Arabic, etc. Built-in PDF fonts (Helvetica, Times, etc.) are limited to basic Latin and produce `?` for anything outside that range.

Font matching:
| Script | Fonts tried (in order) |
|---|---|
| Latin, Cyrillic, Greek, Vietnamese, … | Segoe UI → Calibri → Arial → Tahoma → Verdana |
| Chinese, Japanese, Korean | MS YaHei → SimSun → MS Gothic → Malgun Gothic → Meiryo |
| Bold | Bold variant of the matched font (e.g. `segoeuib.ttf`) |
| Italic | Italic variant (e.g. `segoeuii.ttf`) |

If translated text is longer than the original box, the font size is scaled down in steps (100% → 90% → 80% → 70%) until it fits. The last successful size is used; the text is always written exactly once to prevent overlapping.

### 5. Output
The modified document is saved with font subsetting and stream compression (`garbage=4, deflate=True`) to keep file sizes reasonable.

---

## Known limitations

| Limitation | Reason |
|---|---|
| Text inside images is not translated | OCR is required; not implemented |
| Colored section backgrounds turn white under replaced text | Redaction always fills with a solid color; background detection is not implemented |
| Complex RTL text (Arabic, Hebrew) may have ordering issues | PyMuPDF's TextWriter does not apply full Unicode bidirectional (BiDi) shaping |
| Scanned PDFs (image-only) produce no output | No selectable text exists to extract |
| Very tight multi-column layouts may shift slightly | Translated text length differs from original; font is scaled down but box position is fixed |

---

## Suggestions for moving forward

### Short term

**1. Background color detection**
Before redacting a text block, sample the pixel color behind it using `page.get_pixmap()`. Use that color as the redaction fill instead of always white. This would fix the white-box problem in colored catalogs and brochures.

**2. OCR support for scanned PDFs**
Integrate [Tesseract](https://github.com/tesseract-ocr/tesseract) via `pytesseract` to detect and translate text embedded in images. The translated text would then be overlaid as a transparent layer on top.

**3. Better RTL language support**
Use the [`python-bidi`](https://github.com/MeirKriheli/python-bidi) and [`arabic-reshaper`](https://github.com/mpcabd/python-arabic-reshaper) libraries to correctly reshape and reorder Arabic and Hebrew text before inserting it into the PDF.

**4. Translation memory / caching**
Cache translation results locally (e.g. in a SQLite database keyed by source text + language pair). Repeated strings (headers, footers, product names) are translated once and reused, which makes re-runs and large batch jobs much faster.

### Medium term

**5. Paid translation API option**
Add a toggle to use DeepL or the OpenAI / Claude API instead of Google Translate. These produce significantly better results for technical documents, catalogs, and user guides with domain-specific terminology.

**6. Glossary / term protection**
Allow the user to define a glossary (e.g. a CSV of `source term → translated term`). Terms in the glossary are substituted after translation, ensuring brand names, product codes, and technical terms are never mistranslated.

**7. Font matching from the original PDF**
Extract the embedded fonts from the source PDF and attempt to match them (by family name) to a system font. This preserves the visual style of the document more closely than always defaulting to Segoe UI.

**8. Paragraph-level translation**
Currently each line is translated independently. Grouping lines into full paragraphs before sending to the translation API would give the model more context and produce more natural, coherent output — especially for flowing prose.

### Longer term

**9. DOCX intermediate format**
Convert PDF → DOCX using [`pdf2docx`](https://github.com/dothinking/pdf2docx), translate the DOCX (which preserves tables, styles, and complex layouts far better), then convert back to PDF. This would dramatically improve formatting fidelity for complex documents.

**10. Layout-aware translation**
Use a document AI model (e.g. [LayoutLMv3](https://huggingface.co/microsoft/layoutlmv3-base) or Adobe PDF Extract API) to understand the document structure — headings, body text, tables, captions — and translate each region with appropriate context and style.

**11. Web / API interface**
Wrap the translation engine in a FastAPI backend with a drag-and-drop web frontend. This would allow use from any device on the network without installing Python, and enable scheduled or automated batch jobs.
