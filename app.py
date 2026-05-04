#!/usr/bin/env python3
"""PDF Translator — translate PDF files while preserving layout and formatting."""

import os
import queue
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import fitz  # PyMuPDF
from deep_translator import GoogleTranslator


# =============================================================================
# Language table
# =============================================================================

LANGUAGES: dict[str, str] = {
    "Auto-detect": "auto",
    "Afrikaans": "af",
    "Albanian": "sq",
    "Arabic": "ar",
    "Azerbaijani": "az",
    "Basque": "eu",
    "Belarusian": "be",
    "Bengali": "bn",
    "Bosnian": "bs",
    "Bulgarian": "bg",
    "Catalan": "ca",
    "Chinese (Simplified)": "zh-CN",
    "Chinese (Traditional)": "zh-TW",
    "Croatian": "hr",
    "Czech": "cs",
    "Danish": "da",
    "Dutch": "nl",
    "English": "en",
    "Estonian": "et",
    "Finnish": "fi",
    "French": "fr",
    "Galician": "gl",
    "Georgian": "ka",
    "German": "de",
    "Greek": "el",
    "Gujarati": "gu",
    "Hebrew": "he",
    "Hindi": "hi",
    "Hungarian": "hu",
    "Icelandic": "is",
    "Indonesian": "id",
    "Irish": "ga",
    "Italian": "it",
    "Japanese": "ja",
    "Kannada": "kn",
    "Korean": "ko",
    "Latvian": "lv",
    "Lithuanian": "lt",
    "Macedonian": "mk",
    "Malay": "ms",
    "Maltese": "mt",
    "Norwegian": "no",
    "Persian": "fa",
    "Polish": "pl",
    "Portuguese": "pt",
    "Romanian": "ro",
    "Russian": "ru",
    "Serbian": "sr",
    "Slovak": "sk",
    "Slovenian": "sl",
    "Spanish": "es",
    "Swahili": "sw",
    "Swedish": "sv",
    "Tamil": "ta",
    "Telugu": "te",
    "Thai": "th",
    "Turkish": "tr",
    "Ukrainian": "uk",
    "Urdu": "ur",
    "Vietnamese": "vi",
    "Welsh": "cy",
}

_CJK_LANGS = {"zh-CN", "zh-TW", "ja", "ko"}
_WIN_FONTS = Path("C:/Windows/Fonts")

# Font stacks: (regular, bold, italic, bold-italic)
# Always use TTF/TTC system fonts — built-in PDF fonts only cover basic Latin
# and produce "???" for Cyrillic, Greek, accented chars, CJK, Arabic, etc.
_UNICODE_STACK = [
    ("segoeui.ttf",  "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    ("calibri.ttf",  "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    ("arial.ttf",    "arialbd.ttf",  "ariali.ttf",   "arialbi.ttf"),
    ("tahoma.ttf",   "tahomabd.ttf", "tahoma.ttf",   "tahomabd.ttf"),
    ("verdana.ttf",  "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
    ("arialuni.ttf", "arialuni.ttf", "arialuni.ttf", "arialuni.ttf"),
]
_CJK_STACK = [
    ("msyh.ttc",     "msyhbd.ttc",   "msyh.ttc",    "msyhbd.ttc"),
    ("simsun.ttc",   "simsun.ttc",   "simsun.ttc",  "simsun.ttc"),
    ("msgothic.ttc", "msgothic.ttc", "msgothic.ttc","msgothic.ttc"),
    ("malgun.ttf",   "malgunbd.ttf", "malgun.ttf",  "malgunbd.ttf"),
    ("meiryo.ttc",   "meiryo.ttc",   "meiryo.ttc",  "meiryo.ttc"),
]


# =============================================================================
# Font helpers
# =============================================================================

def _pick_font(stack: list, is_bold: bool, is_italic: bool) -> str | None:
    """Return path to first available font in stack matching bold/italic."""
    variant = (1 if is_bold else 0) + (2 if is_italic else 0)
    for family in stack:
        candidate = _WIN_FONTS / family[variant]
        if candidate.exists():
            return str(candidate)
        fallback = _WIN_FONTS / family[0]
        if fallback.exists():
            return str(fallback)
    return None


def _resolve_fonts(lang: str, is_bold: bool, is_italic: bool) -> str | None:
    """Return path to a system TTF/TTC that can render this language."""
    stack = _CJK_STACK if lang in _CJK_LANGS else _UNICODE_STACK
    return _pick_font(stack, is_bold, is_italic)


def _span_flags(flags: int) -> tuple[bool, bool]:
    return bool(flags & (1 << 4)), bool(flags & (1 << 1))


# =============================================================================
# Color helpers
# =============================================================================

def _to_rgb(color) -> tuple[float, float, float]:
    if isinstance(color, int):
        r = ((color >> 16) & 0xFF) / 255
        g = ((color >> 8) & 0xFF) / 255
        b = (color & 0xFF) / 255
    elif isinstance(color, (list, tuple)) and len(color) >= 3:
        r, g, b = (c / 255 if c > 1 else float(c) for c in color[:3])
    else:
        return (0.0, 0.0, 0.0)
    return (r, g, b)


def _sample_bg(pix: fitz.Pixmap, rect: fitz.Rect) -> tuple[float, float, float]:
    """
    Detect background colour behind a text line by sampling pixels just
    above and below the bounding box from a pre-rendered page pixmap.
    Using neighbours rather than the rect itself avoids sampling text pixels.
    """
    pw, ph = pix.width, pix.height
    margin = 5  # px rows to sample above/below

    x0 = max(0, int(rect.x0))
    x1 = min(pw - 1, int(rect.x1))
    step = max(1, (x1 - x0) // 10)   # ~10 sample columns across width

    rows_above = range(max(0, int(rect.y0) - margin), max(0, int(rect.y0)))
    rows_below = range(min(ph, int(rect.y1) + 1), min(ph, int(rect.y1) + margin + 1))

    samples: list[tuple[float, float, float]] = []
    for y in list(rows_above) + list(rows_below):
        for x in range(x0, x1 + 1, step):
            try:
                px = pix.pixel(x, y)
                samples.append((px[0] / 255, px[1] / 255, px[2] / 255))
            except Exception:
                pass

    # Fallback: corners of the rect itself (less reliable but better than nothing)
    if not samples:
        for x in [x0, x1]:
            for y in [max(0, int(rect.y0)), min(ph - 1, int(rect.y1))]:
                try:
                    px = pix.pixel(x, y)
                    samples.append((px[0] / 255, px[1] / 255, px[2] / 255))
                except Exception:
                    pass

    if not samples:
        return (1.0, 1.0, 1.0)

    # Median per channel — robust against stray text-coloured pixels
    mid = len(samples) // 2
    r = sorted(s[0] for s in samples)[mid]
    g = sorted(s[1] for s in samples)[mid]
    b = sorted(s[2] for s in samples)[mid]
    return (r, g, b)


def _lum(c: tuple[float, float, float]) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def _readable_color(
    text_rgb: tuple[float, float, float],
    bg_rgb: tuple[float, float, float],
) -> tuple[float, float, float]:
    """
    Ensure the text colour contrasts with the detected background.
    Dark background → force light text; light background → force dark text,
    but only when the original colour would be unreadable (same luminance zone).
    """
    bg_l = _lum(bg_rgb)
    tx_l = _lum(text_rgb)

    if bg_l >= 0.5 and tx_l >= 0.65:   # light bg, light text → use black
        return (0.0, 0.0, 0.0)
    if bg_l < 0.5 and tx_l <= 0.35:    # dark bg, dark text → use white
        return (1.0, 1.0, 1.0)
    return text_rgb


# =============================================================================
# Text chunking
# =============================================================================

_MAX_CHUNK = 4500


def _chunk(text: str) -> list[str]:
    if len(text) <= _MAX_CHUNK:
        return [text]
    chunks, rem = [], text
    while rem:
        if len(rem) <= _MAX_CHUNK:
            chunks.append(rem)
            break
        cut = -1
        for sep in (". ", ".\n", "! ", "? ", "\n\n", "\n"):
            i = rem[:_MAX_CHUNK].rfind(sep)
            if i > _MAX_CHUNK // 2:
                cut = i + len(sep)
                break
        if cut == -1:
            cut = rem[:_MAX_CHUNK].rfind(" ")
            cut = cut + 1 if cut > 0 else _MAX_CHUNK
        chunks.append(rem[:cut])
        rem = rem[cut:]
    return chunks


def _skip_translation(text: str) -> bool:
    """Return True if the text doesn't need translating (numbers, symbols, etc.)."""
    s = text.strip()
    if len(s) < 2:
        return True
    if all(c.isdigit() or c in " .,;:!?-+=%$€£@#&*()[]{}|/<>\\'" for c in s):
        return True
    return False


def _translate(text: str, translator: GoogleTranslator, delay: float = 0.04) -> str:
    if _skip_translation(text):
        return text
    parts = []
    for i, chunk in enumerate(_chunk(text)):
        if not chunk.strip():
            parts.append(chunk)
            continue
        for attempt in range(3):
            try:
                result = translator.translate(chunk)
                parts.append(result or chunk)
                break
            except Exception:
                if attempt == 2:
                    parts.append(chunk)
                else:
                    time.sleep(1.0)
        if i < len(_chunk(text)) - 1:
            time.sleep(delay)
    return " ".join(parts)


# =============================================================================
# PDF translation engine
# =============================================================================

def translate_pdf(
    input_path: str,
    output_path: str,
    target_lang: str,
    source_lang: str = "auto",
    progress_callback=None,
    log_callback=None,
    stop_event: threading.Event | None = None,
) -> bool:
    """
    Translate all text in a PDF while preserving its visual layout.
    Images, graphics, and vector art are untouched.
    Returns True on success, False on cancel/error.
    """

    def log(msg: str):
        if log_callback:
            log_callback(msg)

    def stopped() -> bool:
        return stop_event is not None and stop_event.is_set()

    translator = GoogleTranslator(
        source="auto" if source_lang == "auto" else source_lang,
        target=target_lang,
    )

    try:
        doc = fitz.open(input_path)
    except Exception as exc:
        log(f"Cannot open PDF: {exc}")
        return False

    total = len(doc)
    log(f"Pages: {total}")

    # Font objects are reusable across pages; build lazily per unique file path
    font_cache: dict[str | None, fitz.Font] = {}

    for page_idx in range(total):
        if stopped():
            doc.close()
            log("Cancelled.")
            return False

        page = doc[page_idx]
        if progress_callback:
            progress_callback(page_idx + 1, total)
        log(f"Page {page_idx + 1}/{total}")

        # Render page to pixmap once — used for background colour sampling.
        # 72 DPI (Matrix 1,1) gives 1 px per PDF point, which is fast and
        # precise enough for colour detection.
        page_pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csRGB, alpha=False)

        text_dict = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        blocks = text_dict.get("blocks", [])

        # Gather redaction targets and their replacement text
        redact_items: list[dict] = []

        for block in blocks:
            if block.get("type") != 0:
                continue  # image block — skip

            for line in block.get("lines", []):
                spans = line.get("spans", [])
                if not spans:
                    continue

                # Merge all span text in the line
                line_text = "".join(s.get("text", "") for s in spans)
                if not line_text.strip():
                    continue

                # Style from the first non-empty span
                ref = next((s for s in spans if s.get("text", "").strip()), spans[0])
                size: float = ref.get("size", 11)
                color = _to_rgb(ref.get("color", 0))
                is_bold, is_italic = _span_flags(ref.get("flags", 0))
                fontfile = _resolve_fonts(target_lang, is_bold, is_italic)
                if fontfile not in font_cache:
                    try:
                        font_cache[fontfile] = fitz.Font(fontfile=fontfile) if fontfile else fitz.Font("helv")
                    except Exception:
                        font_cache[fontfile] = fitz.Font("helv")

                try:
                    translated = _translate(line_text, translator)
                    time.sleep(0.03)
                except Exception as exc:
                    log(f"  Translation error: {exc}")
                    translated = line_text

                line_rect = fitz.Rect(line["bbox"])
                bg = _sample_bg(page_pix, line_rect)

                redact_items.append({
                    "rect": line_rect,
                    "text": translated,
                    "size": size,
                    "color": _readable_color(color, bg),
                    "fontfile": fontfile,
                    "bg": bg,
                })

        # --- Pass 1: redact (erase) all original text ---
        # Fill each line with its detected background colour so coloured
        # section headers and highlighted areas stay visually correct.
        for item in redact_items:
            page.add_redact_annot(item["rect"], fill=item["bg"])
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

        # --- Pass 2: insert translated text via TextWriter (full Unicode) ---
        # TextWriter + fitz.Font is the only PyMuPDF path that correctly
        # encodes characters outside basic Latin (Cyrillic, Greek, CJK, etc.)
        for item in redact_items:
            rect = item["rect"] + (-0.5, -1.0, 0.5, 2.0)
            text = item["text"]
            color = item["color"]
            font = font_cache.get(item["fontfile"])

            # Try decreasing font sizes; keep the last successful writer and
            # write it ONCE after the loop — avoids double-rendering.
            best_tw = None
            for scale in (1.0, 0.90, 0.80, 0.70):
                tw = fitz.TextWriter(page.rect)
                try:
                    overflow = tw.fill_textbox(
                        rect, text,
                        font=font,
                        fontsize=item["size"] * scale,
                        align=fitz.TEXT_ALIGN_LEFT,
                    )
                    best_tw = tw
                    if not overflow:
                        break  # perfect fit — stop trying smaller sizes
                except Exception:
                    break

            if best_tw:
                best_tw.write_text(page, color=color)

    try:
        doc.save(output_path, garbage=4, deflate=True)
        doc.close()
        log(f"Saved → {Path(output_path).name}")
        return True
    except Exception as exc:
        log(f"Save error: {exc}")
        try:
            doc.close()
        except Exception:
            pass
        return False


# =============================================================================
# GUI
# =============================================================================

_BG = "#F3F4F6"
_CARD = "#FFFFFF"
_FG = "#111827"
_MUTED = "#6B7280"
_ACCENT = "#2563EB"
_SUCCESS = "#059669"
_ERROR = "#DC2626"
_BORDER = "#E5E7EB"


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PDF Translator")
        self.root.geometry("800x660")
        self.root.minsize(720, 560)
        self.root.configure(bg=_BG)

        self._files: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._q: queue.Queue = queue.Queue()

        self._build_styles()
        self._build_ui()
        self._poll()

    # ------------------------------------------------------------------
    def _build_styles(self) -> None:
        s = ttk.Style(self.root)
        s.theme_use("clam")

        s.configure("TFrame", background=_BG)
        s.configure("TLabel", background=_BG, foreground=_FG, font=("Segoe UI", 10))
        s.configure("Muted.TLabel", background=_BG, foreground=_MUTED, font=("Segoe UI", 10))
        s.configure("H2.TLabel", background=_BG, foreground=_FG, font=("Segoe UI", 11, "bold"))
        s.configure("Title.TLabel", background=_BG, foreground=_FG, font=("Segoe UI", 15, "bold"))
        s.configure("TButton", font=("Segoe UI", 10), padding=(10, 6))
        s.configure(
            "Primary.TButton",
            background=_ACCENT, foreground="white",
            font=("Segoe UI", 10, "bold"), padding=(18, 8),
        )
        s.map("Primary.TButton",
              background=[("active", "#1D4ED8"), ("disabled", "#93C5FD")])
        s.configure(
            "Treeview",
            background=_CARD, foreground=_FG,
            rowheight=26, font=("Segoe UI", 10),
            fieldbackground=_CARD,
        )
        s.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"), background=_BG)
        s.configure("TProgressbar", troughcolor=_BORDER, background=_ACCENT, thickness=10)
        s.configure("TCombobox", font=("Segoe UI", 10))
        s.configure("TEntry", font=("Segoe UI", 10))
        s.configure("TCheckbutton", background=_BG, font=("Segoe UI", 10))

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True, padx=20, pady=16)
        outer.columnconfigure(0, weight=1)

        # Title row
        title_row = ttk.Frame(outer)
        title_row.grid(row=0, column=0, sticky="ew")
        ttk.Label(title_row, text="PDF Translator", style="Title.TLabel").pack(side="left")
        ttk.Label(
            title_row,
            text="  ·  Translate PDFs while preserving layout",
            style="Muted.TLabel",
        ).pack(side="left", pady=(4, 0))

        ttk.Separator(outer, orient="horizontal").grid(row=1, column=0, sticky="ew", pady=(10, 12))

        # File list section
        ttk.Label(outer, text="PDF Files", style="H2.TLabel").grid(
            row=2, column=0, sticky="w", pady=(0, 4)
        )

        tree_frame = ttk.Frame(outer)
        tree_frame.grid(row=3, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        self._tree = ttk.Treeview(
            tree_frame, columns=("name", "status"),
            show="headings", selectmode="extended", height=7,
        )
        self._tree.heading("name", text="Filename")
        self._tree.heading("status", text="Status")
        self._tree.column("name", width=560, stretch=True)
        self._tree.column("status", width=130, stretch=False)
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        # File buttons
        fbtn = ttk.Frame(outer)
        fbtn.grid(row=4, column=0, sticky="w", pady=(6, 0))
        ttk.Button(fbtn, text="Add Files", command=self._add_files).pack(side="left", padx=(0, 6))
        ttk.Button(fbtn, text="Remove Selected", command=self._remove_selected).pack(side="left", padx=(0, 6))
        ttk.Button(fbtn, text="Clear All", command=self._clear_files).pack(side="left")

        ttk.Separator(outer, orient="horizontal").grid(row=5, column=0, sticky="ew", pady=(14, 10))

        # Settings
        ttk.Label(outer, text="Translation Settings", style="H2.TLabel").grid(
            row=6, column=0, sticky="w", pady=(0, 8)
        )

        settings = ttk.Frame(outer)
        settings.grid(row=7, column=0, sticky="ew")
        settings.columnconfigure(1, weight=0)
        settings.columnconfigure(3, weight=0)
        settings.columnconfigure(5, weight=1)

        ttk.Label(settings, text="From:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._src_var = tk.StringVar(value="Auto-detect")
        ttk.Combobox(
            settings, textvariable=self._src_var,
            values=list(LANGUAGES.keys()), state="readonly", width=22,
        ).grid(row=0, column=1, sticky="w", padx=(0, 20))

        ttk.Label(settings, text="To:").grid(row=0, column=2, sticky="w", padx=(0, 8))
        self._tgt_var = tk.StringVar(value="German")
        ttk.Combobox(
            settings, textvariable=self._tgt_var,
            values=[k for k in LANGUAGES if k != "Auto-detect"],
            state="readonly", width=22,
        ).grid(row=0, column=3, sticky="w", padx=(0, 20))

        ttk.Label(settings, text="Output folder:").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(10, 0)
        )
        self._out_var = tk.StringVar()
        ttk.Entry(settings, textvariable=self._out_var, width=38).grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=(0, 8), pady=(10, 0)
        )
        ttk.Button(settings, text="Browse…", command=self._browse_output).grid(
            row=1, column=4, sticky="w", pady=(10, 0)
        )

        self._suffix_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            settings,
            text="Add language code to output filename  (e.g. manual_de.pdf)",
            variable=self._suffix_var,
        ).grid(row=2, column=0, columnspan=5, sticky="w", pady=(8, 0))

        ttk.Separator(outer, orient="horizontal").grid(row=8, column=0, sticky="ew", pady=(14, 10))

        # Progress
        prog_frame = ttk.Frame(outer)
        prog_frame.grid(row=9, column=0, sticky="ew")
        prog_frame.columnconfigure(0, weight=1)

        self._prog_var = tk.DoubleVar(value=0)
        ttk.Progressbar(prog_frame, variable=self._prog_var, maximum=100).grid(
            row=0, column=0, sticky="ew"
        )
        self._status_lbl = ttk.Label(prog_frame, text="Ready", style="Muted.TLabel")
        self._status_lbl.grid(row=1, column=0, sticky="w", pady=(3, 0))

        # Log
        self._log = tk.Text(
            outer, height=5, state="disabled",
            font=("Consolas", 9), bg="#1A1A2E", fg="#A0AEC0",
            relief="flat", padx=8, pady=6,
        )
        self._log.grid(row=10, column=0, sticky="ew", pady=(8, 0))

        # Action buttons
        actions = ttk.Frame(outer)
        actions.grid(row=11, column=0, sticky="e", pady=(12, 0))

        self._cancel_btn = ttk.Button(actions, text="Cancel", command=self._cancel, state="disabled")
        self._cancel_btn.pack(side="right", padx=(8, 0))

        self._translate_btn = ttk.Button(
            actions, text="   Translate   ",
            style="Primary.TButton", command=self._start,
        )
        self._translate_btn.pack(side="right")

    # ------------------------------------------------------------------
    # File management
    # ------------------------------------------------------------------
    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Select PDF files",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        for p in paths:
            if p not in self._files:
                self._files.append(p)
                self._tree.insert("", "end", iid=p, values=(Path(p).name, "Pending"))

    def _remove_selected(self) -> None:
        for iid in self._tree.selection():
            self._tree.delete(iid)
            if iid in self._files:
                self._files.remove(iid)

    def _clear_files(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._files.clear()

    def _browse_output(self) -> None:
        d = filedialog.askdirectory(title="Select output folder")
        if d:
            self._out_var.set(d)

    # ------------------------------------------------------------------
    # Translation control
    # ------------------------------------------------------------------
    def _start(self) -> None:
        if not self._files:
            messagebox.showwarning("No files", "Add at least one PDF file.")
            return

        tgt_name = self._tgt_var.get()
        if not tgt_name or tgt_name not in LANGUAGES:
            messagebox.showwarning("Language", "Select a target language.")
            return

        out_dir = self._out_var.get().strip()
        if not out_dir:
            out_dir = str(Path(self._files[0]).parent)
            self._out_var.set(out_dir)

        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as exc:
            messagebox.showerror("Output folder", f"Cannot use output folder:\n{exc}")
            return

        for p in self._files:
            self._set_row_status(p, "Pending")

        self._stop.clear()
        self._translate_btn.config(state="disabled")
        self._cancel_btn.config(state="normal")
        self._prog_var.set(0)
        self._log_clear()
        self._set_status("Starting…")

        self._thread = threading.Thread(
            target=self._worker,
            args=(
                list(self._files),
                LANGUAGES[tgt_name],
                LANGUAGES.get(self._src_var.get(), "auto"),
                out_dir,
                self._suffix_var.get(),
                tgt_name,
            ),
            daemon=True,
        )
        self._thread.start()

    def _cancel(self) -> None:
        self._stop.set()
        self._cancel_btn.config(state="disabled")
        self._set_status("Cancelling…")

    # ------------------------------------------------------------------
    # Worker thread
    # ------------------------------------------------------------------
    def _worker(
        self,
        files: list[str],
        target_lang: str,
        source_lang: str,
        out_dir: str,
        add_suffix: bool,
        target_name: str,
    ) -> None:
        n = len(files)
        safe_lang = target_lang.replace("-", "_")

        for i, path in enumerate(files):
            if self._stop.is_set():
                break

            stem = Path(path).stem
            out_name = f"{stem}_{safe_lang}.pdf" if add_suffix else f"{stem}_translated.pdf"
            out_path = str(Path(out_dir) / out_name)

            self._put(lambda p=path: self._set_row_status(p, "Translating…"))
            self._put(lambda nm=Path(path).name: self._set_status(f"Translating: {nm}"))
            self._put(lambda nm=Path(path).name: self._append_log(f"\n[{nm}]"))

            def on_progress(pg: int, total: int, fi: int = i, fn: int = n) -> None:
                pct = ((fi + pg / total) / fn) * 100
                self._put(lambda p=pct: self._prog_var.set(p))
                self._put(
                    lambda pg=pg, t=total, p=int(pct): self._set_status(
                        f"Page {pg}/{t}  —  {p}%"
                    )
                )

            ok = translate_pdf(
                input_path=path,
                output_path=out_path,
                target_lang=target_lang,
                source_lang=source_lang,
                progress_callback=on_progress,
                log_callback=lambda m: self._put(lambda msg=m: self._append_log(f"  {msg}")),
                stop_event=self._stop,
            )

            if self._stop.is_set():
                self._put(lambda p=path: self._set_row_status(p, "Cancelled"))
            elif ok:
                self._put(lambda p=path: self._set_row_status(p, "Done ✓"))
            else:
                self._put(lambda p=path: self._set_row_status(p, "Error ✗"))

        if not self._stop.is_set():
            self._put(lambda: self._prog_var.set(100))
            self._put(lambda: self._set_status("All done!"))
            self._put(lambda: self._append_log("\nAll files translated."))
        else:
            self._put(lambda: self._set_status("Cancelled."))

        self._put(lambda: self._translate_btn.config(state="normal"))
        self._put(lambda: self._cancel_btn.config(state="disabled"))

    # ------------------------------------------------------------------
    # Thread-safe GUI updates
    # ------------------------------------------------------------------
    def _put(self, fn) -> None:
        self._q.put(fn)

    def _poll(self) -> None:
        try:
            while True:
                self._q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(40, self._poll)

    def _set_row_status(self, iid: str, text: str) -> None:
        try:
            self._tree.set(iid, "status", text)
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        self._status_lbl.config(text=text)

    def _append_log(self, msg: str) -> None:
        self._log.config(state="normal")
        self._log.insert("end", msg + "\n")
        self._log.see("end")
        self._log.config(state="disabled")

    def _log_clear(self) -> None:
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")


# =============================================================================
# Entry point
# =============================================================================

def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
