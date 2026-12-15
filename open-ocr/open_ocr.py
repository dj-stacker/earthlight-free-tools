#!/usr/bin/env python3
"""
Open OCR 2.0.0

Open OCR reads the words in photos, screenshots, scans (PNG, JPG, HEIC, TIFF, BMP,
WEBP, GIF) and PDFs, many files at once, on your own computer. Before reading it
fixes the picture: it turns sideways or upside-down pages upright, straightens
tilted ones, evens out shadows, enlarges small text, cleans speckles and handles
light text on a dark background. It shows how sure it is about each page so you
know which pages to check, lets you edit the text, and saves it as a text file, a
searchable PDF, a plain PDF or spoken audio. It never overwrites a file. If you
run Ollama with a model on your own computer, it can also tidy the reading with
that local AI.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media
Productions. MIT licence: see LICENSE.

Requirements:
  * Python 3.9 or newer, with Tkinter
  * Tesseract, the reading engine (Apache-2.0)
      macOS:   brew install tesseract
      Ubuntu:  sudo apt install tesseract-ocr
      Windows: the installer at github.com/UB-Mannheim/tesseract/wiki
  * Python packages: Pillow (11.1 or newer), pytesseract, pypdfium2, reportlab,
    and pyttsx3 on Windows and Linux (installed for you on first run when you
    run the script; already included in the packaged apps)
  * Optional: pillow-heif for HEIC photos; Ollama for the local AI tidy

How to run:
  python3 open_ocr.py                    opens the window
  python3 open_ocr.py --read FILE...     prints the text of each file, no window
  python3 open_ocr.py --version          prints the version
"""
import importlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

APP = "Open OCR"
VERSION = "2.0.0"


def _bootstrap():
    if getattr(sys, "frozen", False):                        # packaged app: everything is already inside
        return
    wanted = [("PIL", "Pillow"), ("pytesseract", "pytesseract"), ("pypdfium2", "pypdfium2"), ("reportlab", "reportlab")]
    if platform.system() != "Darwin":
        wanted.append(("pyttsx3", "pyttsx3"))
    missing = []
    for mod, pkg in wanted:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(pkg)
    if missing and not os.environ.get("OPEN_OCR_BOOTSTRAPPED"):
        print("Open OCR: installing", ", ".join(missing), "...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", *missing])
        os.environ["OPEN_OCR_BOOTSTRAPPED"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])


if sys.argv[1:2] == ["--version"]:
    print(f"{APP} {VERSION}")
    sys.exit(0)

_bootstrap()

import pypdfium2 as pdfium                                   # noqa: E402
import pytesseract                                          # noqa: E402
from PIL import Image, ImageFilter, ImageGrab, ImageMath, ImageOps  # noqa: E402

try:
    from pillow_heif import register_heif_opener            # optional
    register_heif_opener()
except Exception:
    pass


# ---------------------------------------------------------------- shared EarthLight Tools settings

def tools_dir():
    """The settings folder shared by the EarthLight tools."""
    if platform.system() == "Darwin":
        d = Path.home() / "Library/Application Support/EarthLight Tools"
    elif platform.system() == "Windows":
        d = Path(os.environ.get("APPDATA", Path.home())) / "EarthLight Tools"
    else:
        d = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "earthlight-tools"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_settings():
    try:
        return json.loads((tools_dir() / "settings.json").read_text())
    except Exception:
        return {}


def save_settings(**changes):
    s = load_settings()
    s.update(changes)
    p = tools_dir() / "settings.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2))
    tmp.replace(p)


def ollama_models():
    """Local models Ollama has, or [] if Ollama isn't running."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return []


def ollama_ask(model, prompt, timeout=600):
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r).get("response", "")


def pick_model(models):
    """The model chosen in the shared settings, else the largest that suits this computer."""
    chosen = load_settings().get("model")
    if chosen in models:
        return chosen
    for want in ("qwen2.5:3b", "llama3.2:3b", "qwen3.5:4b"):     # light models: a 7B is too heavy on an 8 GB Mac
        if want in models:
            return want
    return models[0] if models else None


# ---------------------------------------------------------------- finding Tesseract and languages

LANGUAGES = {
    "eng": "English", "fra": "French", "spa": "Spanish", "deu": "German", "ita": "Italian", "por": "Portuguese",
    "nld": "Dutch", "swe": "Swedish", "nor": "Norwegian", "dan": "Danish", "fin": "Finnish", "pol": "Polish",
    "ces": "Czech", "hun": "Hungarian", "ron": "Romanian", "ell": "Greek", "tur": "Turkish", "rus": "Russian",
    "ukr": "Ukrainian", "ara": "Arabic", "heb": "Hebrew", "fas": "Persian", "hin": "Hindi", "ben": "Bengali",
    "urd": "Urdu", "pan": "Punjabi", "tam": "Tamil", "tha": "Thai", "vie": "Vietnamese", "ind": "Indonesian",
    "tgl": "Tagalog", "chi_sim": "Chinese (simplified)", "chi_tra": "Chinese (traditional)", "jpn": "Japanese",
    "kor": "Korean", "iku": "Inuktitut", "lat": "Latin",
}
USER_TESSDATA = tools_dir() / "Open OCR" / "tessdata"


def find_tesseract():
    found = shutil.which("tesseract")
    for p in ([found] if found else []) + ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract",
                                           r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                                           r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]:
        if p and os.path.isfile(p):
            pytesseract.pytesseract.tesseract_cmd = p
            return p
    return None


def system_tessdata():
    try:
        out = subprocess.run([pytesseract.pytesseract.tesseract_cmd, "--list-langs"], capture_output=True, text=True).stdout
        m = re.search(r'"(.+?)"', out)
        return Path(m.group(1)) if m else None
    except Exception:
        return None


def tess_cfg():
    """Point Tesseract at our own language folder once a language has been added there."""
    if (USER_TESSDATA / "eng.traineddata").exists():
        return f'--tessdata-dir "{USER_TESSDATA}" '
    return ""


def installed_languages():
    try:
        langs = pytesseract.get_languages(config=tess_cfg())
    except Exception:
        langs = ["eng"]
    return [l for l in langs if l != "osd"] or ["eng"]


def download_language(code, progress=lambda s: None):
    """Fetch one language from Tesseract's official model collection into our own folder."""
    USER_TESSDATA.mkdir(parents=True, exist_ok=True)
    sysdir = system_tessdata()
    for base in ("eng", "osd"):                              # our folder must also hold these two
        dest = USER_TESSDATA / f"{base}.traineddata"
        if not dest.exists():
            src = sysdir / f"{base}.traineddata" if sysdir else None
            if src and src.exists():
                shutil.copy2(src, dest)
            else:
                _fetch(base, dest, progress)
    _fetch(code, USER_TESSDATA / f"{code}.traineddata", progress)


def _fetch(code, dest, progress):
    url = f"https://github.com/tesseract-ocr/tessdata_fast/raw/main/{code}.traineddata"
    progress(f"Downloading {LANGUAGES.get(code, code)}...")
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if tmp.stat().st_size < 100_000:
        tmp.unlink()
        raise RuntimeError(f"The download of {code} looks incomplete.")
    tmp.replace(dest)


# ---------------------------------------------------------------- the reading engine

MAX_SIDE = 4200


def _otsu(gray):
    """The threshold that best splits dark text from light paper (Otsu's method)."""
    hist = gray.histogram()
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    w_b = sum_b = 0
    best, best_t = 0.0, 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > best:
            best, best_t = between, t
    return best_t


def _flatten(gray):
    """Even out shadows and uneven light: divide the page by its own blurred background."""
    small = gray.copy()
    small.thumbnail((600, 600))
    bg = small.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(8)).resize(gray.size, Image.BILINEAR)
    out = ImageMath.lambda_eval(lambda a: a["convert"](a["min"](a["g"] * 256 / (a["b"] + 1), 255), "L"), g=gray, b=bg)
    return ImageOps.autocontrast(out, cutoff=1)


def _upright(gray):
    """Which way up the page is, from Tesseract's own orientation check: degrees to turn, or 0."""
    try:
        osd = pytesseract.image_to_osd(gray, config=tess_cfg() + "--psm 0 -c min_characters_to_try=5")
        rot = int(re.search(r"Rotate: (\d+)", osd).group(1))
        conf = float(re.search(r"Orientation confidence: ([\d.]+)", osd).group(1))
        if rot and conf >= 1.0:
            return rot
    except Exception:
        pass
    return 0


def _deskew_angle(bw):
    """The small tilt at which the text lines line up best."""
    small = bw.copy()
    small.thumbnail((1000, 1000))
    inv = ImageOps.invert(small)

    def score(a):
        r = inv.rotate(a, expand=False, fillcolor=0)
        w = r.width
        data = r.tobytes()
        rows = [sum(data[y * w:(y + 1) * w]) for y in range(r.height)]
        mean = sum(rows) / len(rows)
        return sum((v - mean) ** 2 for v in rows)

    best = max((a / 2 for a in range(-14, 15)), key=score)
    return max((best + a / 10 for a in range(-5, 6)), key=score)


def _scale_factor(gray):
    """How much to enlarge so letters are about 30 pixels tall, the size Tesseract reads best."""
    try:
        d = pytesseract.image_to_data(gray, config=tess_cfg() + "--psm 3", output_type=pytesseract.Output.DICT)
        hs = sorted(h for h, c, t in zip(d["height"], d["conf"], d["text"]) if t.strip() and float(c) > 30 and h > 3)
        h = hs[len(hs) // 2] if hs else 0
    except Exception:
        h = 0
    if h and max(gray.size) < 1000:
        h = min(h, 12)                                       # small pictures fool the size guess
    factor = 30 / h if h else (2.0 if max(gray.size) < 1400 else 1.0)
    return max(1.0, min(factor, 4.0, MAX_SIDE / max(gray.size)))


def _read(img, lang, psm):
    cfg = tess_cfg() + f"--oem 1 --psm {psm}"
    d = pytesseract.image_to_data(img, lang=lang, config=cfg, output_type=pytesseract.Output.DICT)
    confs = [float(c) for c, t in zip(d["conf"], d["text"]) if t.strip() and float(c) >= 0]
    mean = sum(confs) / len(confs) if confs else 0.0
    return pytesseract.image_to_string(img, lang=lang, config=cfg), mean, len(confs)


def ocr_image(im, lang="eng"):
    """Read one picture. Returns (text, confidence 0-100, notes, prepared picture, layout number)."""
    notes = []
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    gray = im.convert("L")
    if max(gray.size) > MAX_SIDE:
        gray.thumbnail((MAX_SIDE, MAX_SIDE))
    if sum(gray.resize((64, 64)).getdata()) / 4096 < 110:
        gray = ImageOps.invert(gray)
        notes.append("light text on dark")
    gray = _flatten(ImageOps.autocontrast(gray, cutoff=1))
    rot = _upright(gray)
    if rot:
        gray = gray.rotate(-rot, expand=True, fillcolor=255)
        notes.append(f"turned {rot}\u00b0")
    factor = _scale_factor(gray)
    if factor > 1.15:
        gray = gray.resize((int(gray.width * factor), int(gray.height * factor)), Image.LANCZOS)
        notes.append(f"enlarged {factor:.1f}x")
    clean = gray.filter(ImageFilter.MedianFilter(3))
    t = _otsu(clean)
    bw = clean.point(lambda v: 255 if v > t else 0)
    angle = _deskew_angle(bw)
    if abs(angle) >= 0.2:
        bw = bw.rotate(angle, expand=True, fillcolor=255)
        gray = gray.rotate(angle, expand=True, fillcolor=255)
        notes.append(f"straightened {angle:+.1f}\u00b0")
    best = None
    for name, img in (("cleaned", bw), ("plain", gray)):
        for psm in (3, 6):
            text, conf, words = _read(img, lang, psm)
            key = conf * min(1.0, words / 8)
            if best is None or key > best[0]:
                best = (key, text, conf, img, psm)
    return best[1].strip(), round(best[2], 1), notes, best[3], best[4]


def pdf_pages(path):
    """Each page of a PDF: ("text", words) when it already holds text, else ("image", picture)."""
    pdf = pdfium.PdfDocument(str(path))
    try:
        for page in pdf:
            text = page.get_textpage().get_text_range().strip()
            if len(text) > 40:
                yield "text", text
            else:
                yield "image", page.render(scale=300 / 72).to_pil()
    finally:
        pdf.close()


IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif", ".heic", ".heif")


def read_file(path, lang, keep_dir=None, progress=lambda s: None):
    """Read every page of one file. Yields one dict per page."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        pages = pdf_pages(path)
    else:
        with Image.open(path) as im:
            frames = []
            for i in range(getattr(im, "n_frames", 1)):      # multi-page TIFFs
                im.seek(i)
                frames.append(im.copy())
        pages = (("image", f) for f in frames)
    for n, (kind, item) in enumerate(pages, 1):
        progress(n)
        if kind == "text":
            yield {"page": n, "text": item, "conf": 100.0, "notes": ["the PDF already held this text"], "scan": None}
            continue
        text, conf, notes, prepared, psm = ocr_image(item, lang)
        scan = None
        if keep_dir:
            scan = Path(keep_dir) / f"{len(os.listdir(keep_dir)):05d}.png"
            prepared.save(scan)
            scan = (scan, psm)
        yield {"page": n, "text": text, "conf": conf, "notes": notes, "scan": scan}


# ---------------------------------------------------------------- saving

def free_name(folder, stem, ext):
    p = Path(folder) / f"{stem}{ext}"
    n = 2
    while p.exists():
        p = Path(folder) / f"{stem} ({n}){ext}"
        n += 1
    return p


def save_searchable_pdf(scans, lang, dest):
    """The prepared pages with an invisible text layer, so the PDF can be searched and copied from."""
    out = pdfium.PdfDocument.new()
    for png, psm in scans:
        with Image.open(png) as im:
            dpi = max(150, round(im.width / 8.5))
            cfg = tess_cfg() + f"--oem 1 --psm {psm} -c user_defined_dpi={dpi}"
            data = pytesseract.image_to_pdf_or_hocr(im, lang=lang, extension="pdf", config=cfg)
        one = pdfium.PdfDocument(data)
        out.import_pages(one)
        one.close()
    out.save(str(dest))
    out.close()


def unicode_font():
    for p in ["/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf", "C:/Windows/Fonts/arial.ttf"]:
        if os.path.isfile(p):
            return p
    return None


def save_text_pdf(text, dest):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    font = "Helvetica"
    fp = unicode_font()
    if fp:
        try:
            pdfmetrics.registerFont(TTFont("OCRUnicode", fp))
            font = "OCRUnicode"
        except Exception:
            pass
    doc = SimpleDocTemplate(str(dest), pagesize=letter, leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54)
    body = ParagraphStyle("b", parent=getSampleStyleSheet()["BodyText"], fontName=font, fontSize=10.5, leading=15)
    story = []
    for line in text.splitlines():
        if line.strip():
            story.append(Paragraph(line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), body))
        else:
            story.append(Spacer(1, 6))
    doc.build(story)


def mac_voices():
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    voices = []
    for line in out.splitlines():
        m = re.match(r"(.+?)\s{2,}(\w\w[_-]\w+)\s", line)
        if m:
            voices.append((m.group(1).strip(), m.group(2)))
    voices.sort(key=lambda v: (not v[1].startswith("en"), v[1], v[0]))
    return [f"{n}  ({loc})" for n, loc in voices]


def save_audio(text, voice, dest_stem_folder, stem):
    """Spoken audio: macOS voices to .m4a, elsewhere the system voice to .wav."""
    if platform.system() == "Darwin":
        dest = free_name(dest_stem_folder, stem, ".m4a")
        with tempfile.TemporaryDirectory() as td:
            src, aiff = Path(td) / "t.txt", Path(td) / "t.aiff"
            src.write_text(text, encoding="utf-8")
            cmd = ["say", "-f", str(src), "-o", str(aiff)]
            if voice:
                cmd[1:1] = ["-v", voice.split("  (")[0]]
            subprocess.run(cmd, check=True, capture_output=True)
            subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", str(aiff), str(dest)], check=True, capture_output=True)
        return dest
    import pyttsx3
    dest = free_name(dest_stem_folder, stem, ".wav")
    engine = pyttsx3.init()
    engine.save_to_file(text, str(dest))
    engine.runAndWait()
    if not dest.exists() or dest.stat().st_size == 0:
        raise RuntimeError("The speech engine did not make an audio file.")
    return dest


def join_lines(text):
    """Join lines broken by the page width back into paragraphs; keep blank lines and headers."""
    out = []
    for block in re.split(r"\n\s*\n", text):
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        if lines[0].startswith("--- ") and lines[0].endswith(" ---"):
            out.append(lines[0])
            lines = lines[1:]
        para = ""
        for l in lines:
            if para.endswith("-") and l[:1].islower():
                para = para[:-1] + l                         # word split across lines
            else:
                para = (para + " " + l).strip()
        if para:
            out.append(para)
    return "\n\n".join(out)


# ---------------------------------------------------------------- the window

def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class App:
        def __init__(self, root):
            self.root = root
            root.title(f"{APP} {VERSION}")
            root.geometry("980x760")
            root.minsize(760, 600)
            self.files = []
            self.scans = []
            self.workdir = Path(tempfile.mkdtemp(prefix="open_ocr_"))
            self.busy = False
            s = load_settings().get("open_ocr", {})
            self.status = tk.StringVar(value="Add pictures or PDFs to begin.")
            self.lang = tk.StringVar()
            self.headers = tk.BooleanVar(value=s.get("headers", True))
            self.want_txt = tk.BooleanVar(value=s.get("txt", True))
            self.want_spdf = tk.BooleanVar(value=s.get("spdf", False))
            self.want_pdf = tk.BooleanVar(value=s.get("pdf", False))
            self.want_audio = tk.BooleanVar(value=s.get("audio", False))
            self.voice = tk.StringVar(value=s.get("voice", ""))
            self.out_dir = tk.StringVar(value=s.get("folder", str(Path.home() / "Documents")))
            self._ui()
            root.protocol("WM_DELETE_WINDOW", self.quit)
            root.after(100, self.startup_checks)

        # ---- layout
        def _ui(self):
            m = ttk.Frame(self.root, padding=14)
            m.pack(fill="both", expand=True)
            top = ttk.Frame(m)
            top.pack(fill="x")
            ttk.Label(top, text=APP, font=("TkDefaultFont", 18, "bold")).pack(side="left")
            ttk.Label(top, text="  Reads the words in pictures and scanned PDFs, here on your computer.").pack(side="left")

            f = ttk.LabelFrame(m, text="1.  Pictures and PDFs", padding=10)
            f.pack(fill="x", pady=(10, 0))
            self.listbox = tk.Listbox(f, height=5, selectmode=tk.EXTENDED)
            self.listbox.pack(side="left", fill="both", expand=True)
            b = ttk.Frame(f)
            b.pack(side="right", padx=(10, 0), fill="y")
            ttk.Button(b, text="Add files...", command=self.add_files).pack(fill="x", pady=2)
            ttk.Button(b, text="Paste picture", command=self.paste_picture).pack(fill="x", pady=2)
            ttk.Button(b, text="Remove", command=self.remove_selected).pack(fill="x", pady=2)
            ttk.Button(b, text="Clear list", command=self.clear_files).pack(fill="x", pady=2)

            c = ttk.Frame(m)
            c.pack(fill="x", pady=8)
            ttk.Label(c, text="Language:").pack(side="left")
            self.lang_box = ttk.Combobox(c, textvariable=self.lang, state="readonly", width=24)
            self.lang_box.pack(side="left", padx=6)
            ttk.Button(c, text="More languages...", command=self.more_languages).pack(side="left")
            self.read_btn = ttk.Button(c, text="Read text", command=self.start_reading)
            self.read_btn.pack(side="left", padx=(14, 0))
            ttk.Checkbutton(c, text="File names between pages", variable=self.headers).pack(side="left", padx=10)

            t = ttk.LabelFrame(m, text="2.  Check and edit the text", padding=8)
            t.pack(fill="both", expand=True)
            tools = ttk.Frame(t)
            tools.pack(fill="x", pady=(0, 6))
            ttk.Button(tools, text="Join broken lines", command=self.join).pack(side="left")
            self.ai_btn = ttk.Button(tools, text="Tidy with local AI", command=self.ai_tidy, state="disabled")
            self.ai_btn.pack(side="left", padx=6)
            ttk.Button(tools, text="Copy all", command=self.copy_all).pack(side="left")
            ttk.Button(tools, text="Clear", command=lambda: self.editor.delete("1.0", "end")).pack(side="left", padx=6)
            self.ai_note = ttk.Label(tools, text="", foreground="#777")
            self.ai_note.pack(side="left", padx=6)
            self.editor = tk.Text(t, wrap="word", undo=True, font=("TkTextFont", 13), padx=8, pady=6)
            sb = ttk.Scrollbar(t, orient="vertical", command=self.editor.yview)
            self.editor.configure(yscrollcommand=sb.set)
            self.editor.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            self.editor.tag_configure("low", background="#fff2c2")

            o = ttk.LabelFrame(m, text="3.  Save", padding=10)
            o.pack(fill="x", pady=(10, 0))
            ttk.Checkbutton(o, text="Text file", variable=self.want_txt).grid(row=0, column=0, sticky="w", padx=(0, 14))
            ttk.Checkbutton(o, text="Searchable PDF (the scanned pages)", variable=self.want_spdf).grid(row=0, column=1, sticky="w", padx=(0, 14))
            ttk.Checkbutton(o, text="Plain PDF (your edited text)", variable=self.want_pdf).grid(row=0, column=2, sticky="w", padx=(0, 14))
            ttk.Checkbutton(o, text="Spoken audio", variable=self.want_audio).grid(row=0, column=3, sticky="w")
            ttk.Label(o, text="Voice:").grid(row=1, column=0, sticky="w", pady=(8, 0))
            self.voice_box = ttk.Combobox(o, textvariable=self.voice, state="readonly", width=40)
            self.voice_box.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 0))
            ttk.Label(o, text="Folder:").grid(row=2, column=0, sticky="w", pady=(8, 0))
            ttk.Entry(o, textvariable=self.out_dir).grid(row=2, column=1, columnspan=2, sticky="ew", pady=(8, 0))
            ttk.Button(o, text="Choose...", command=self.choose_dir).grid(row=2, column=3, sticky="w", padx=6, pady=(8, 0))
            o.columnconfigure(2, weight=1)
            self.save_btn = ttk.Button(o, text="Save", command=self.save)
            self.save_btn.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(10, 0))

            ttk.Label(m, textvariable=self.status, anchor="w", relief="sunken", padding=(6, 3)).pack(fill="x", pady=(10, 0))

        # ---- startup
        def startup_checks(self):
            if not find_tesseract():
                self.tesseract_help()
            self.refresh_languages()
            if platform.system() == "Darwin":
                voices = mac_voices()
                self.voice_box["values"] = voices
                if voices and self.voice.get() not in voices:
                    self.voice.set(next((v for v in voices if v.startswith("Samantha")), voices[0]))
            else:
                self.voice_box.configure(state="disabled")
                self.voice.set("the system voice")
            threading.Thread(target=self._check_ai, daemon=True).start()

        def _check_ai(self):
            models = ollama_models()
            model = pick_model(models)
            self.root.after(0, lambda: self._ai_ready(model))

        def _ai_ready(self, model):
            self.model = model
            if model:
                self.ai_btn.configure(state="normal")
                self.ai_note.configure(text=f"local AI: {model}")
            else:
                self.ai_note.configure(text="(local AI tidy needs Ollama with a model; everything else works without it)")

        def tesseract_help(self):
            cmd = {"Darwin": "brew install tesseract", "Linux": "sudo apt install tesseract-ocr"}.get(platform.system())
            msg = "Open OCR needs Tesseract, the free reading engine, and it isn't installed yet.\n\n"
            if cmd:
                msg += f"Open Terminal and run:\n\n    {cmd}\n\n(The command has been copied for you.) Then start Open OCR again."
                self.root.clipboard_clear()
                self.root.clipboard_append(cmd)
            else:
                msg += "Get the Windows installer at github.com/UB-Mannheim/tesseract/wiki, then start Open OCR again."
            if platform.system() == "Darwin" and not shutil.which("brew"):
                msg += "\n\nNo Homebrew yet? Get it first from brew.sh."
            messagebox.showwarning("Tesseract needed", msg)

        def refresh_languages(self):
            langs = installed_languages()
            names = [f"{LANGUAGES.get(l, l)}  [{l}]" for l in langs]
            if len(langs) > 1 and "eng" in langs:
                names += [f"English + {LANGUAGES.get(l, l)}  [eng+{l}]" for l in langs if l != "eng"]
            self.lang_box["values"] = names
            want = load_settings().get("open_ocr", {}).get("lang", "eng")
            self.lang.set(next((n for n in names if n.endswith(f"[{want}]")), names[0]))

        def lang_code(self):
            m = re.search(r"\[(.+)\]$", self.lang.get())
            return m.group(1) if m else "eng"

        # ---- files
        def add_paths(self, paths):
            for p in paths:
                if p not in self.files:
                    self.files.append(p)
                    self.listbox.insert("end", Path(p).name)
            self.status.set(f"{len(self.files)} file(s) ready. Click Read text.")

        def add_files(self):
            kinds = " ".join("*" + e for e in IMAGE_TYPES + (".pdf",))
            self.add_paths(filedialog.askopenfilenames(title="Choose pictures or PDFs",
                                                       filetypes=[("Pictures and PDFs", kinds), ("All files", "*.*")]))

        def paste_picture(self):
            try:
                im = ImageGrab.grabclipboard()
            except Exception:
                im = None
            if isinstance(im, list):
                self.add_paths([p for p in im if p.lower().endswith(IMAGE_TYPES + (".pdf",))])
                return
            if im is None:
                messagebox.showinfo("Nothing to paste", "Copy a picture or a screenshot first.\n\n"
                                    "On a Mac, Control+Shift+Command+4 copies part of the screen.")
                return
            p = self.workdir / f"pasted_{len(self.files) + 1}.png"
            im.save(p)
            self.add_paths([str(p)])

        def remove_selected(self):
            for i in reversed(self.listbox.curselection()):
                self.listbox.delete(i)
                del self.files[i]

        def clear_files(self):
            self.files.clear()
            self.listbox.delete(0, "end")

        def choose_dir(self):
            p = filedialog.askdirectory(initialdir=self.out_dir.get())
            if p:
                self.out_dir.set(p)

        # ---- reading
        def set_busy(self, on):
            self.busy = on
            for b in (self.read_btn, self.save_btn):
                b.configure(state="disabled" if on else "normal")
            self.root.configure(cursor="watch" if on else "")

        def start_reading(self):
            if self.busy:
                return
            if not self.files:
                messagebox.showinfo("No files", "Add pictures or PDFs first.")
                return
            if not find_tesseract():
                self.tesseract_help()
                return
            self.set_busy(True)
            self.editor.delete("1.0", "end")
            self.scans = []
            for old in self.workdir.glob("0*.png"):
                old.unlink()
            threading.Thread(target=self._reader, args=(list(self.files), self.lang_code(), self.headers.get()),
                             daemon=True).start()

        def _reader(self, files, lang, headers):
            low, pages = [], 0
            try:
                for i, path in enumerate(files, 1):
                    name = Path(path).name
                    for pg in read_file(path, lang, self.workdir,
                                        lambda n: self.ui(self.status.set, f"Reading {i} of {len(files)}: {name}, page {n}")):
                        pages += 1
                        label = name if pg["page"] == 1 else f"{name}, page {pg['page']}"
                        if pg["scan"]:
                            self.scans.append(pg["scan"])
                        if pg["conf"] < 75 and pg["text"]:
                            low.append(f"{label} ({pg['conf']:.0f}%)")
                        self.ui(self._add_page, label, pg, headers)
                summary = f"Read {pages} page(s)."
                if low:
                    summary += " Please check, read with less certainty (shaded): " + ", ".join(low[:4]) + ("..." if len(low) > 4 else "")
                self.ui(self.status.set, summary)
            except Exception as e:
                self.ui(messagebox.showerror, "Could not read",
                        f"{e}\n\nIf this is a language problem, choose English or add the language with More languages.")
                self.ui(self.status.set, "Reading stopped.")
            finally:
                self.ui(self.set_busy, False)

        def _add_page(self, label, pg, headers):
            e = self.editor
            if e.get("1.0", "end-1c"):
                e.insert("end", "\n\n")
            if headers:
                e.insert("end", f"--- {label} ---\n")
            start = e.index("end-1c")
            e.insert("end", pg["text"] or "(no words found on this page)")
            if pg["conf"] < 75:
                e.tag_add("low", start, "end-1c")
            e.see("end")

        def ui(self, fn, *args):
            self.root.after(0, lambda: fn(*args))

        # ---- text tools
        def join(self):
            text = self.editor.get("1.0", "end-1c")
            if text.strip():
                self.editor.edit_separator()
                self.editor.delete("1.0", "end")
                self.editor.insert("1.0", join_lines(text))
                self.editor.edit_separator()

        def copy_all(self):
            self.root.clipboard_clear()
            self.root.clipboard_append(self.editor.get("1.0", "end-1c"))
            self.status.set("Copied.")

        def ai_tidy(self):
            if self.busy or not getattr(self, "model", None):
                return
            try:
                start, end = self.editor.index("sel.first"), self.editor.index("sel.last")
            except tk.TclError:
                start, end = "1.0", "end-1c"
            text = self.editor.get(start, end)
            if not text.strip():
                return
            self.set_busy(True)
            self.status.set(f"Tidying with {self.model}... (Edit > Undo puts it back)")
            threading.Thread(target=self._tidy, args=(text, start, end), daemon=True).start()

        def _tidy(self, text, start, end):
            prompt = ("The text below was read from a scanned page by OCR software. Correct only the reading mistakes: "
                      "misread letters, broken words, stray symbols, and lines broken in the middle of a sentence. "
                      "Do not change the wording, do not summarize, do not add anything. Keep any line that starts "
                      "with '---'. Reply with the corrected text only.\n\nTEXT:\n")
            out, blocks = [], re.split(r"(\n\s*\n)", text)
            try:
                chunk = ""
                for b in blocks + [""]:
                    if len(chunk) + len(b) > 2500 or b == "":
                        if chunk.strip():
                            fixed = ollama_ask(self.model, prompt + chunk).strip()
                            # A reply far shorter or longer than the input means the model rewrote it: keep the original.
                            ok = 0.7 < len(fixed) / max(1, len(chunk.strip())) < 1.3
                            out.append(fixed if ok else chunk.strip())
                        chunk = ""
                    chunk += b
                result = "\n\n".join(out)
                self.ui(self._replace, start, end, result)
                self.ui(self.status.set, "Tidied. Edit > Undo (Command/Ctrl+Z) puts the original back.")
            except Exception as e:
                self.ui(self.status.set, f"Local AI did not answer: {e}")
            finally:
                self.ui(self.set_busy, False)

        def _replace(self, start, end, text):
            self.editor.edit_separator()
            self.editor.delete(start, end)
            self.editor.insert(start, text)
            self.editor.edit_separator()

        def more_languages(self):
            if not find_tesseract():
                self.tesseract_help()
                return
            have = set(installed_languages())
            choices = [f"{n}  [{c}]" for c, n in sorted(LANGUAGES.items(), key=lambda x: x[1]) if c not in have]
            win = tk.Toplevel(self.root)
            win.title("More languages")
            win.transient(self.root)
            ttk.Label(win, padding=12, wraplength=380, text="Choose a language to add. It downloads once (2 to 10 MB) "
                      "from Tesseract's official collection on GitHub, then works offline.").pack()
            var = tk.StringVar(value=choices[0] if choices else "")
            ttk.Combobox(win, textvariable=var, values=choices, state="readonly", width=34).pack(padx=12)
            msg = ttk.Label(win, text="", padding=8)
            msg.pack()

            def go():
                m = re.search(r"\[(.+)\]$", var.get())
                if not m:
                    return
                code = m.group(1)

                def work():
                    try:
                        download_language(code, lambda s: self.ui(msg.configure, text=s))
                        self.ui(msg.configure, text=f"{LANGUAGES[code]} added.")
                        self.ui(self.refresh_languages)
                    except Exception as e:
                        self.ui(msg.configure, text=f"Could not download: {e}")
                threading.Thread(target=work, daemon=True).start()
            ttk.Button(win, text="Add language", command=go).pack(pady=(0, 12))

        # ---- saving
        def save(self):
            if self.busy:
                return
            text = self.editor.get("1.0", "end-1c").strip()
            wants = (self.want_txt.get(), self.want_spdf.get(), self.want_pdf.get(), self.want_audio.get())
            if not any(wants):
                messagebox.showinfo("Choose what to save", "Tick at least one kind of file.")
                return
            if not text and not (self.want_spdf.get() and self.scans):
                messagebox.showinfo("No text", "Read some files (or type text) first.")
                return
            if self.want_spdf.get() and not self.scans:
                messagebox.showinfo("No scanned pages", "A searchable PDF is made from scanned pages: read some files first.")
                return
            folder = Path(self.out_dir.get()).expanduser()
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                messagebox.showerror("Folder problem", str(e))
                return
            stem = (Path(self.files[0]).stem if self.files else "text") + "_ocr"
            self.remember()
            self.set_busy(True)
            threading.Thread(target=self._saver, args=(text, folder, stem, wants, self.lang_code(), self.voice.get()),
                             daemon=True).start()

        def _saver(self, text, folder, stem, wants, lang, voice):
            saved = []
            try:
                if wants[0]:
                    p = free_name(folder, stem, ".txt")
                    p.write_text(text + "\n", encoding="utf-8")
                    saved.append(p)
                if wants[1]:
                    self.ui(self.status.set, "Making the searchable PDF...")
                    p = free_name(folder, stem + "_searchable", ".pdf")
                    save_searchable_pdf(self.scans, lang, p)
                    saved.append(p)
                if wants[2]:
                    p = free_name(folder, stem, ".pdf")
                    save_text_pdf(text, p)
                    saved.append(p)
                if wants[3]:
                    self.ui(self.status.set, "Making the audio (long texts take a while)...")
                    saved.append(save_audio(text, voice, folder, stem))
                self.ui(self.status.set, "Saved: " + ", ".join(p.name for p in saved))
                self.ui(self._saved, saved, folder)
            except Exception as e:
                self.ui(messagebox.showerror, "Save failed", str(e))
                self.ui(self.status.set, "Save failed." + (" Saved before that: " + ", ".join(p.name for p in saved) if saved else ""))
            finally:
                self.ui(self.set_busy, False)

        def _saved(self, saved, folder):
            if messagebox.askyesno("Saved", "Saved:\n\n" + "\n".join(p.name for p in saved) + f"\n\nin {folder}\n\nShow the folder?"):
                opener = {"Darwin": ["open"], "Windows": ["explorer"]}.get(platform.system(), ["xdg-open"])
                subprocess.Popen(opener + [str(folder)])

        def remember(self):
            save_settings(open_ocr={"lang": self.lang_code(), "headers": self.headers.get(), "txt": self.want_txt.get(),
                                    "spdf": self.want_spdf.get(), "pdf": self.want_pdf.get(), "audio": self.want_audio.get(),
                                    "voice": self.voice.get(), "folder": self.out_dir.get()})

        def quit(self):
            try:
                self.remember()
            except Exception:
                pass
            shutil.rmtree(self.workdir, ignore_errors=True)
            self.root.destroy()

    root = tk.Tk()
    App(root)
    root.mainloop()


def run_cli(paths):
    if not find_tesseract():
        sys.exit("Tesseract is not installed. macOS: brew install tesseract   Ubuntu: sudo apt install tesseract-ocr")
    for path in paths:
        for pg in read_file(path, "eng"):
            print(f"--- {Path(path).name}, page {pg['page']} ({pg['conf']:.0f}%; {', '.join(pg['notes']) or 'as it was'}) ---")
            print(pg["text"])
            print()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--read":
        run_cli(sys.argv[2:])
    else:
        run_gui()
