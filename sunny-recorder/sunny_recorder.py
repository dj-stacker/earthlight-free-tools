#!/usr/bin/env python3
"""
Sunny Recorder 1.0.0  -  pure, unprocessed microphone capture with lossless export.

Sunny Recorder records your microphone exactly as the sound card delivers it, with no
gain, EQ, noise gate or resampling, into a crash-safe 24-bit WAV master. It can then
make FLAC, Apple Lossless (macOS only) and MP3 copies, and it checks that the lossless
copies are sample-for-sample identical to the master. A see-through animated window
with a sun that reacts to your voice keeps it friendly.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media Productions.
MIT licence: see LICENSE.

Requirements: Python 3.9 or newer; packages PySide6, sounddevice, soundfile, numpy.
              Apple Lossless export uses afconvert, which is built into macOS.

Run it:      python3 sunny_recorder.py
             --framed   use the normal title bar (see-through may not work with it)
             --solid    opaque window, no see-through at all
             --version  print the version and quit
Needs only:  pip install PySide6 sounddevice soundfile numpy
             (when run as a script, it will try to run that pip command itself the
             first time; the packaged app already contains everything)

What it does
  1. Captures your microphone at the device's NATIVE sample rate, straight from
     CoreAudio as 32-bit float, with no gain, EQ, noise-gate or resampling.
  2. Writes it incrementally to a 24-bit WAV "master" (crash-safe: flushed every 2 s).
  3. Converts the master to FLAC / Apple Lossless (M4A) / MP3 and, for the lossless
     formats, PROVES the result is sample-for-sample identical to the master.
"""
import html
import importlib
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

if "--version" in sys.argv:
    print(f"Sunny Recorder {VERSION}")
    sys.exit(0)


# --------------------------------------------------------------------------- #
#  First-run convenience: install missing packages automatically (once).
# --------------------------------------------------------------------------- #
def _bootstrap():
    if getattr(sys, "frozen", False):
        return                        # packaged app: everything is already bundled
    wanted = (("numpy", "numpy"), ("soundfile", "soundfile"),
              ("sounddevice", "sounddevice"), ("PySide6", "PySide6"))
    missing = []
    for mod, pkg in wanted:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(pkg)
        except Exception:
            pass                      # installed but e.g. PortAudio absent: handled later
    if missing and not os.environ.get("SUNNY_BOOTSTRAPPED"):
        print("Sunny Recorder: installing", ", ".join(missing), "...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", *missing])
        os.environ["SUNNY_BOOTSTRAPPED"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])


_bootstrap()

import numpy as np                      # noqa: E402
import soundfile as sf                  # noqa: E402

try:
    import sounddevice as sd            # noqa: E402
    SD_ERROR = None
except Exception as exc:                # PortAudio missing, etc.
    sd = None
    SD_ERROR = str(exc)

from PySide6.QtCore import (QObject, QPoint, QPointF, QRectF, QSettings, Qt, QTimer,   # noqa: E402
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QGuiApplication, QLinearGradient,   # noqa: E402
                           QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtCore import QUrl         # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QGraphicsEffect,  # noqa: E402
                               QFrame, QHBoxLayout, QLabel, QPlainTextEdit,
                               QLineEdit, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
                               QSlider, QVBoxLayout, QWidget)

APP_NAME = "Sunny Recorder"
NAVY = "#0B3C5D"
IS_MAC = sys.platform == "darwin"
DEFAULT_DIR = Path.home() / "Music" / "Sunny Recorder"


# --------------------------------------------------------------------------- #
#  Small helpers
# --------------------------------------------------------------------------- #
def to_db(x):
    return 20.0 * math.log10(max(float(x), 1e-6))


def tilde(path):
    """<home folder>/Music/x  ->  ~/Music/x  (friendlier to read)."""
    p, home = str(path), str(Path.home())
    return "~" + p[len(home):] if p == home or p.startswith(home + os.sep) else p


def safe_name(text):
    """Make a user-typed name safe to use as part of a file name."""
    cleaned = "".join(c if (c.isalnum() or c in " -_()") else "_" for c in text.strip())
    return " ".join(cleaned.split())[:60].strip(" _")


TAKE_EXTS = (".wav", ".flac", ".m4a", ".mp3")


def free_stems(folder, base, tag):
    """(master stem, copies stem) that collide with nothing already in the folder."""
    n = 1
    while True:
        stem = base if n == 1 else f"{base} ({n})"
        copies = f"{stem}_{tag}" if tag else stem
        taken = any((folder / (name + ext)).exists() for name in {stem, copies} for ext in TAKE_EXTS)
        if not taken:
            return stem, copies
        n += 1


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


# --------------------------------------------------------------------------- #
#  Recording engine
# --------------------------------------------------------------------------- #
class Engine:
    """One always-cheap input stream (for the level meter) that can also write a WAV."""

    def __init__(self):
        self.stream = None
        self.device = None
        self.sr = 48000
        self.ch = 1
        self.lock = threading.Lock()
        self.recording = False
        self.q = None
        self.wav = None
        self.thread = None
        self.error = None
        self._peak = 0.0
        self.rms = 0.0
        self.clips = 0
        self.overruns = 0
        self.frames = 0
        self.heard_signal = False
        self.zero_frames = 0

    # ---- device handling ------------------------------------------------- #
    @staticmethod
    def list_inputs():
        out = []
        if sd is None:
            return out
        for idx, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                out.append((idx, d["name"]))
        return out

    def open(self, device):
        self.close()
        info = sd.query_devices(device)
        self.device = device
        self.sr = int(round(info["default_samplerate"]))
        self.ch = max(1, min(2, int(info["max_input_channels"])))
        self.zero_frames = 0
        self.stream = sd.InputStream(device=device, channels=self.ch, samplerate=self.sr,
                                     dtype="float32", latency="high", callback=self._callback)
        self.stream.start()

    def close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    @property
    def alive(self):
        return self.stream is not None and self.stream.active

    # ---- audio callback (runs on the real-time audio thread) --------------- #
    def _callback(self, indata, frames, time_info, status):
        if status.input_overflow:
            self.overruns += 1
        mag = np.abs(indata)
        peak = float(mag.max()) if frames else 0.0
        self._peak = max(self._peak, peak)
        self.rms = float(np.sqrt(np.mean(np.square(indata)))) if frames else 0.0
        self.zero_frames = self.zero_frames + frames if peak == 0.0 else 0
        with self.lock:
            if self.recording:
                self.clips += int((mag >= 0.999).sum())
                self.frames += frames
                if peak > 1e-7:
                    self.heard_signal = True
                self.q.put(np.clip(indata, -1.0, 1.0).copy())

    def take_peak(self):
        p, self._peak = self._peak, 0.0
        return p

    # ---- recording control ------------------------------------------------ #
    def start_recording(self, path):
        self.error = None
        self.clips = self.overruns = self.frames = 0
        self.heard_signal = False
        self.q = queue.Queue()
        self.wav = sf.SoundFile(str(path), "w", samplerate=self.sr, channels=self.ch,
                                format="WAV", subtype="PCM_24")
        self.thread = threading.Thread(target=self._writer, daemon=True)
        self.thread.start()
        with self.lock:
            self.recording = True

    def _writer(self):
        last_flush = time.time()
        while True:
            block = self.q.get()
            if block is None:
                break
            if self.error:
                continue                      # keep draining, disk already failed
            try:
                self.wav.write(block)
                if time.time() - last_flush > 2.0:
                    self.wav.flush()          # updates the WAV header -> crash-safe
                    last_flush = time.time()
            except Exception as exc:
                self.error = str(exc)
        try:
            self.wav.close()
        except Exception as exc:
            self.error = self.error or str(exc)

    def stop_recording(self):
        with self.lock:
            self.recording = False
            self.q.put(None)
        self.thread.join()
        return self.frames / float(self.sr)


# --------------------------------------------------------------------------- #
#  Conversion + verification
# --------------------------------------------------------------------------- #
BLOCK = 1 << 16


def same_audio(a, b):
    """True if two audio files hold sample-for-sample identical PCM."""
    with sf.SoundFile(str(a)) as fa, sf.SoundFile(str(b)) as fb:
        if (fa.samplerate, fa.channels, fa.frames) != (fb.samplerate, fb.channels, fb.frames):
            return False
        while True:
            x = fa.read(BLOCK, dtype="int32")
            y = fb.read(BLOCK, dtype="int32")
            if len(x) == 0 and len(y) == 0:
                return True
            if len(x) != len(y) or not np.array_equal(x, y):
                return False


def to_flac(master, out):
    with sf.SoundFile(str(master)) as src, \
            sf.SoundFile(str(out), "w", samplerate=src.samplerate, channels=src.channels,
                         format="FLAC", subtype="PCM_24") as dst:
        for block in src.blocks(blocksize=BLOCK, dtype="int32"):
            dst.write(block)


def to_mp3(master, out):
    """320 kbps constant-bitrate MP3: the highest MP3 quality, and plays on everything."""
    with sf.SoundFile(str(master)) as src, \
            sf.SoundFile(str(out), "w", samplerate=src.samplerate, channels=src.channels,
                         format="MP3", subtype="MPEG_LAYER_III",
                         bitrate_mode="CONSTANT", compression_level=0.0) as dst:
        for block in src.blocks(blocksize=BLOCK, dtype="float32"):
            dst.write(block)


def to_alac(master, out):
    """Apple Lossless via macOS' built-in afconvert (nothing to install)."""
    subprocess.run(["afconvert", "-f", "m4af", "-d", "alac", str(master), str(out)],
                   check=True, capture_output=True)
    with tempfile.TemporaryDirectory() as td:
        back = Path(td) / "back.wav"
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI24", str(out), str(back)],
                       check=True, capture_output=True)
        return same_audio(master, back)


def convert_all(master, fmts, log, copy_stem=None):
    master = Path(master)
    copy_stem = copy_stem or master.stem
    made = [master]

    def target(ext):
        return master.with_name(copy_stem + ext)

    msize = master.stat().st_size
    log(f"{master.name}  -  WAV master, {human_size(msize)}, 24-bit untouched capture")

    def ratio(p):
        return f"{human_size(p.stat().st_size)}, {100 * p.stat().st_size / msize:.0f}% of WAV"

    if "flac" in fmts:
        out = target(".flac")
        try:
            log("Encoding FLAC...")
            to_flac(master, out)
            ok = same_audio(master, out)
            log(f"{'OK' if ok else '!!'} FLAC  {out.name}  {ratio(out)}  -  "
                f"{'bit-perfect, verified sample-for-sample' if ok else 'VERIFY FAILED - use the WAV'}")
        except Exception as exc:
            log(f"!! FLAC failed: {exc}")
        if out.exists():
            made.append(out)

    if "alac" in fmts:
        out = target(".m4a")
        try:
            log("Encoding Apple Lossless (M4A)...")
            ok = to_alac(master, out)
            log(f"{'OK' if ok else '!!'} M4A/ALAC  {out.name}  {ratio(out)}  -  "
                f"{'bit-perfect, verified' if ok else 'decoded copy differs slightly - keep WAV/FLAC'}")
        except Exception as exc:
            log(f"!! ALAC failed: {exc}")
        if out.exists():
            made.append(out)

    if "mp3" in fmts:
        out = target(".mp3")
        try:
            log("Encoding MP3 (320 kbps, top quality)...")
            to_mp3(master, out)
            log(f"OK MP3  {out.name}  {ratio(out)}  -  lossy by design, plays absolutely everywhere")
        except Exception as exc:
            log(f"!! MP3 failed: {exc}")
        if out.exists():
            made.append(out)

    return made


# --------------------------------------------------------------------------- #
#  Playback of the last master (streamed from disk, so long files are fine)
# --------------------------------------------------------------------------- #
class Player:
    def __init__(self):
        self.stream = None
        self.file = None

    @property
    def active(self):
        return self.stream is not None and self.stream.active

    def start(self, path):
        self.stop()
        f = sf.SoundFile(str(path))
        self.file = f

        def cb(out, frames, time_info, status):
            data = f.read(frames, dtype="float32", always_2d=True)
            n = len(data)
            out[:n] = data
            if n < frames:
                out[n:] = 0
                raise sd.CallbackStop

        self.stream = sd.OutputStream(samplerate=f.samplerate, channels=f.channels,
                                      dtype="float32", callback=cb)
        self.stream.start()

    def stop(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if self.file is not None:
            self.file.close()
            self.file = None


# --------------------------------------------------------------------------- #
#  GUI pieces
# --------------------------------------------------------------------------- #
class Halo(QGraphicsEffect):
    """Thin white outline around a widget's text/shapes. Invisible on the white panels,
    but it keeps dark text readable when the panel behind it is glass over a dark desktop."""
    R = 2
    OFFSETS = [QPoint(dx, dy) for dx, dy in
               ((-2, -1), (-2, 0), (-2, 1), (-1, -2), (-1, -1), (-1, 0), (-1, 1), (-1, 2),
                (0, -2), (0, -1), (0, 1), (0, 2), (1, -2), (1, -1), (1, 0), (1, 1), (1, 2),
                (2, -1), (2, 0), (2, 1))]

    def boundingRectFor(self, rect):
        return rect.adjusted(-self.R, -self.R, self.R, self.R)

    def draw(self, painter):
        off = QPoint()
        pm = self.sourcePixmap(Qt.LogicalCoordinates, off, QGraphicsEffect.PadToEffectiveBoundingRect)
        if pm.isNull():
            return
        sil = QPixmap(pm.size())
        sil.setDevicePixelRatio(pm.devicePixelRatio())
        sil.fill(Qt.transparent)
        sp = QPainter(sil)
        sp.drawPixmap(0, 0, pm)
        sp.setCompositionMode(QPainter.CompositionMode_SourceIn)
        sp.fillRect(sil.rect(), QColor(255, 255, 255, 235))
        sp.end()
        for d in self.OFFSETS:
            painter.drawPixmap(off + d, sil)
        painter.drawPixmap(off, pm)


def make_font(size, weight=QFont.Normal, mono=False):
    f = QFont()
    f.setFamilies(["Menlo", "SF Mono", "Courier New"] if mono else
                  ["Avenir Next", "Helvetica Neue", "Segoe UI", "Arial"])
    f.setPointSizeF(size)
    f.setWeight(weight)
    return f


class Meter(QWidget):
    """Peak/RMS bar, -60..0 dBFS, with peak-hold tick."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(58)
        self.peak = self.rms = self.hold = 0.0
        self._hold_age = 0

    @staticmethod
    def frac(v):
        return min(1.0, max(0.0, (to_db(v) + 60.0) / 60.0))

    def feed(self, peak_lin, rms_lin):
        fp, fr = self.frac(peak_lin), self.frac(rms_lin)
        self.peak = max(fp, self.peak - 0.03)
        self.rms = max(fr, self.rms - 0.03)
        if fp >= self.hold:
            self.hold, self._hold_age = fp, 0
        else:
            self._hold_age += 1
            if self._hold_age > 45:
                self.hold = max(0.0, self.hold - 0.012)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        track = QRectF(0, 4, w, 24)
        path = QPainterPath()
        path.addRoundedRect(track, 12, 12)
        p.fillPath(path, QColor(255, 255, 255, 110))
        p.setPen(QPen(QColor(11, 60, 93, 110), 1))
        p.drawPath(path)
        p.save()
        p.setClipPath(path)
        g = QLinearGradient(0, 0, w, 0)
        for pos, col in ((0.0, "#2CC6B0"), (0.62, "#9BDB5E"), (0.82, "#FFD23F"), (1.0, "#FF6B57")):
            g.setColorAt(pos, QColor(col))
        p.fillRect(QRectF(0, 4, w * self.peak, 24), g)
        p.fillRect(QRectF(0, 12, w * self.rms, 8), QColor(255, 255, 255, 120))
        p.restore()
        p.setPen(QPen(QColor(NAVY), 3, Qt.SolidLine, Qt.RoundCap))
        x = max(2, min(w - 2, w * self.hold))
        p.drawLine(QPointF(x, 5), QPointF(x, 27))
        font = make_font(9)
        p.setFont(font)
        for db in (-60, -40, -20, -10, -3, 0):
            x = w * (db + 60) / 60.0
            txt = f"{db}"
            tw = p.fontMetrics().horizontalAdvance(txt)
            tp = QPainterPath()             # outlined text: readable over light or dark desktops
            tp.addText(QPointF(min(max(0, x - tw / 2), w - tw), 46), font, txt)
            p.strokePath(tp, QPen(QColor(255, 255, 255, 235), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(tp, QColor(11, 60, 93))


CLOUDS = [(0.05, 0.10, 1.0, 9.0), (0.45, 0.06, 0.7, 6.0), (0.70, 0.30, 0.9, 7.5), (0.18, 0.47, 0.6, 5.0)]


class SkyWidget(QWidget):
    """Animated California scene: sky, reactive sun, drifting clouds, hills, palm, sea."""

    def __init__(self):
        super().__init__()
        self.level = 0.0
        self.glass = 0.0            # 0 = solid sky, 0.9 = nearly clear glass
        self.translucent = False
        self.grip_visible = False
        self.t0 = time.time()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(33)

    def _cloud(self, p, x, y, s):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 120))
        p.drawEllipse(QRectF(x, y + 6 * s, 130 * s, 36 * s))
        p.setBrush(QColor(255, 255, 255, 235))
        if self.translucent and self.glass > 0.3:      # soft blue rim so clouds still show over white
            p.setPen(QPen(QColor(110, 165, 215, int(150 * self.glass)), 1.6))
        p.drawEllipse(QRectF(x, y, 120 * s, 38 * s))
        p.drawEllipse(QRectF(x + 22 * s, y - 24 * s, 62 * s, 52 * s))
        p.drawEllipse(QRectF(x + 62 * s, y - 14 * s, 56 * s, 42 * s))

    def paintEvent(self, _):
        t = time.time() - self.t0
        w, h = self.width(), self.height()
        gl = self.glass if self.translucent else 0.0
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.translucent:              # start from clear glass every frame (no ghost trails)
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(self.rect(), Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        # only the sky washes out with the glass setting; the sun, clouds, hills, palm and sea
        # below stay strong so the scene is always easy to see
        sky = QLinearGradient(0, 0, 0, h)
        for pos, col in ((0.0, "#2A94EE"), (0.32, "#74C6FA"), (0.60, "#C2EAFF"),
                         (0.80, "#FFF1CC"), (0.90, "#FFD9A6")):
            c = QColor(col)
            c.setAlpha(int(255 * (1 - 0.97 * gl)))
            sky.setColorAt(pos, c)
        p.fillRect(self.rect(), sky)

        # sun (glow + rays swell with the microphone level)
        sx, sy, lv = w - 84, 50, self.level
        glow_r = 150 + lv * 120
        glow = QRadialGradient(sx, sy, glow_r)
        glow.setColorAt(0.0, QColor(255, 244, 160, 235))
        glow.setColorAt(0.28, QColor(255, 222, 100, 120))
        glow.setColorAt(1.0, QColor(255, 222, 100, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(sx, sy), glow_r, glow_r)
        r = 32 + lv * 10
        p.setPen(QPen(QColor(255, 210, 60, 210), 4, Qt.SolidLine, Qt.RoundCap))
        for i in range(14):
            a = t * 0.25 + i * 2 * math.pi / 14
            r1, r2 = r + 12, r + 24 + lv * 34 + (7 if i % 2 else 0)
            p.drawLine(QPointF(sx + math.cos(a) * r1, sy + math.sin(a) * r1),
                       QPointF(sx + math.cos(a) * r2, sy + math.sin(a) * r2))
        core = QRadialGradient(sx - 8, sy - 8, r * 1.5)
        core.setColorAt(0, QColor("#FFF7B0"))
        core.setColorAt(1, QColor("#FFB420"))
        p.setPen(Qt.NoPen)
        p.setBrush(core)
        p.drawEllipse(QPointF(sx, sy), r, r)

        for fx, fy, s, speed in CLOUDS:
            x = ((fx * w + t * speed) % (w + 320)) - 160
            self._cloud(p, x, fy * h, s)

        # distant coastal hills
        base = h * 0.885
        hills = QPainterPath()
        hills.moveTo(0, h)
        for x in range(0, w + 12, 12):
            y = base - 30 - 20 * math.sin(x / 150.0 + 1.0) - 12 * math.sin(x / 61.0)
            hills.lineTo(x, y)
        hills.lineTo(w, h)
        p.fillPath(hills, QColor(120, 176, 208, int(150 + 70 * gl)))

        # palm tree (bottom-left)
        k = max(0.5, min(0.62, h * 0.21 / 165.0))
        p.save()
        p.translate(w * 0.06, h - 8)
        p.scale(k, k)
        px, py = 0.0, 0.0
        trunk = QPainterPath(QPointF(px, py))
        trunk.quadTo(QPointF(px + 22, py - 90), QPointF(px + 8, py - 165))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#7A4E2B"), 7, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(trunk)
        top = QPointF(px + 8, py - 165)
        sway = math.sin(t * 0.9) * 5
        p.setPen(QPen(QColor("#1F8A4C"), 5, Qt.SolidLine, Qt.RoundCap))
        for dx, dy in ((-64, 12), (-46, -20), (-14, -38), (26, -34), (56, -6), (62, 22)):
            frond = QPainterPath(top)
            frond.quadTo(QPointF(top.x() + dx * 0.55 + sway, top.y() + dy - 26),
                         QPointF(top.x() + dx + sway * 1.5, top.y() + dy + 30))
            p.drawPath(frond)
        p.restore()

        # sea
        for k, (alpha, amp, off, col_a, col_b) in enumerate((
                (255, 4.0, 0.0, "#43C1DE", "#1B86B2"),
                (150, 5.0, 1.7, "#7FDCEB", "#2AA3C8"))):
            sea_top = h * 0.93 - k * 6
            path = QPainterPath()
            path.moveTo(0, h)
            for x in range(0, w + 8, 8):
                path.lineTo(x, sea_top + math.sin(x / 55.0 + t * (1.1 + 0.4 * k) + off) * amp)
            path.lineTo(w, h)
            g = QLinearGradient(0, sea_top, 0, h)
            c1, c2 = QColor(col_a), QColor(col_b)
            a_ = int(alpha * (1 - 0.3 * gl))
            c1.setAlpha(a_)
            c2.setAlpha(a_)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.fillPath(path, g)

        if self.grip_visible:             # resize handle (frameless window)
            p.setPen(QPen(QColor(11, 60, 93, 190), 2, Qt.SolidLine, Qt.RoundCap))
            for i in (6, 11, 16):
                p.drawLine(QPointF(w - 3, h - 3 - i), QPointF(w - 3 - i, h - 3))
        if self.translucent:              # crisp edge so the window is easy to find on any desktop
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 210), 2))
            p.drawRect(QRectF(1, 1, w - 2, h - 2))
            p.setPen(QPen(QColor(11, 60, 93, 90), 1))
            p.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))


def card():
    f = QFrame()
    f.setObjectName("card")
    return f


def make_style(glass):
    """Panels get a touch clearer as the window gets more see-through, but keep enough
    white behind the text to stay readable over any desktop picture."""
    card_a = int(180 - 162 * glass)          # 180 solid ... about 20 at 98% see-through
    edge_a = 200
    btn_a = int(220 - 110 * glass)
    field_a = int(245 - 60 * glass)
    log_a = int(205 - 25 * glass)            # the log is a reading area, so it stays mostly solid
    return f"""
QLabel {{ color: {NAVY}; }}
QScrollArea {{ background: transparent; border: none; }}
QWidget#content {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: rgba(11,60,93,90); border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QFrame#card {{ background: rgba(255,255,255,{card_a}); border-radius: 22px;
              border: 1px solid rgba(255,255,255,{edge_a}); }}
QComboBox {{ background: rgba(255,255,255,{field_a}); color: {NAVY}; border: 2px solid #BFE4FA; border-radius: 12px;
             padding: 7px 12px; font-size: 14px; }}
QComboBox QAbstractItemView {{ background: white; color: {NAVY};
             selection-background-color: #FFD27A; selection-color: {NAVY}; }}
QPushButton[class="soft"] {{ background: rgba(255,255,255,{btn_a}); color: {NAVY}; border: 2px solid #BFE4FA;
             border-radius: 14px; padding: 8px 14px; font-size: 13px; font-weight: 600; }}
QPushButton[class="soft"]:hover {{ background: rgba(255,255,255,245); border-color: #FFB84D; }}
QPushButton[class="soft"]:disabled {{ color: rgba(11,60,93,150); background: rgba(255,255,255,150); }}
QCheckBox {{ color: {NAVY}; font-size: 14px; spacing: 9px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 6px; border: 2px solid #3AA0E8;
             background: rgba(255,255,255,235); }}
QCheckBox::indicator:checked {{ background: #FF9A3C; border-color: #FF9A3C; }}
QCheckBox::indicator:disabled {{ background: #CFE9F8; border-color: #9CCBEA; }}
QPlainTextEdit {{ background: rgba(255,255,255,{log_a}); color: {NAVY}; border: none;
             border-radius: 14px; padding: 8px; font-size: 12px; }}
QLabel#status {{ background: rgba(255,255,255,{card_a}); border-radius: 10px; padding: 4px 9px; }}
QLineEdit {{ background: rgba(255,255,255,{field_a}); color: {NAVY}; border: 2px solid #BFE4FA; border-radius: 10px;
             padding: 4px 9px; font-size: 13px; }}
QLineEdit:focus {{ border-color: #FFB84D; }}
QSlider::groove:horizontal {{ height: 8px; background: rgba(255,255,255,170);
             border: 1px solid rgba(11,60,93,130); border-radius: 5px; }}
QSlider::sub-page:horizontal {{ background: #FF9A3C; border-radius: 4px; }}
QSlider::handle:horizontal {{ background: rgba(255,255,255,245); border: 2px solid #FF9A3C; width: 16px;
             margin: -6px 0; border-radius: 10px; }}
"""

REC_IDLE = ("QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #FFB347, stop:1 #FF7A2F);"
            " color: white; border: none; border-radius: 32px; font-size: 21px; font-weight: 700; }"
            "QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #FFC15E, stop:1 #FF8A45); }")
REC_LIVE = ("QPushButton { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #FF6B6B, stop:1 #D93A55);"
            " color: white; border: none; border-radius: 32px; font-size: 21px; font-weight: 700; }")


class DragCard(QFrame):
    """A panel you can grab to move a frameless window."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.window().windowHandle() is not None:
            self.window().windowHandle().startSystemMove()
            ev.accept()
        else:
            super().mousePressEvent(ev)


class Bridge(QObject):
    line = Signal(str)
    finished = Signal(object)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.solid = "--solid" in sys.argv
        self.frameless = not (self.solid or "--framed" in sys.argv)
        # set before the window is created: attribute and flags are read at creation time
        if self.frameless:
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinimizeButtonHint
                                | Qt.WindowCloseButtonHint)
        if not self.solid:
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(820, 420)
        self.engine = Engine()
        self.player = Player() if sd else None
        self.settings = QSettings("SunnyRecorder", "App")
        self.bridge = Bridge()
        self.bridge.line.connect(self.log)
        self.bridge.finished.connect(self._conversion_done)
        self.current_master = None
        self.copy_stem = None
        self.last_master = None
        self.converting = False
        self.smooth = 0.0

        # scenery fills the window; the controls sit in a scroll area on top of it,
        # so even on a very small screen every button stays reachable.
        self.sky = SkyWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.sky)
        sky_lay = QVBoxLayout(self.sky)
        sky_lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        content.setObjectName("content")
        scroll.setWidget(content)
        sky_lay.addWidget(scroll)
        root = QVBoxLayout(content)
        root.setContentsMargins(26, 8, 26, 50)
        root.setSpacing(6)

        hdr = DragCard()                  # title panel; in frameless mode it is also the drag handle
        hl = QVBoxLayout(hdr)
        hl.setContentsMargins(18, 6, 18, 6)
        hl.setSpacing(0)
        trow = QHBoxLayout()
        trow.setSpacing(8)
        if self.frameless:
            for name, colour, tip, slot in (("close", "#FF5F57", "Close", self.close),
                                            ("mini", "#FEBC2E", "Minimize", self.showMinimized)):
                dot = QPushButton()
                dot.setFixedSize(15, 15)
                dot.setToolTip(tip)
                dot.setCursor(Qt.PointingHandCursor)
                dot.setStyleSheet(f"QPushButton {{ background: {colour}; border: 1px solid rgba(11,60,93,120);"
                                  f" border-radius: 7px; }} QPushButton:hover {{ border: 2px solid {NAVY}; }}")
                dot.clicked.connect(slot)
                trow.addWidget(dot)
        title = QLabel(APP_NAME)
        title.setFont(make_font(26, QFont.Bold))
        trow.addWidget(title)
        trow.addStretch(1)
        sub = QLabel("Pure, unprocessed Mac microphone capture  -  24-bit lossless")
        sub.setFont(make_font(12))
        hl.addLayout(trow)
        hl.addWidget(sub)
        hrow = QHBoxLayout()              # left-aligned, so the sun stays clear of the panel
        hrow.addWidget(hdr)
        hrow.addStretch(1)
        root.addLayout(hrow)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        right = QVBoxLayout()
        right.setSpacing(8)
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)
        root.addLayout(cols, 1)

        def heading(n, text):
            lab_ = QLabel(f"<span style='color:#FF7A2F'>{n}</span>&nbsp;&nbsp;{text}")
            lab_.setFont(make_font(14, QFont.Bold))
            return lab_

        # ---- step 1: microphone ------------------------------------------------------------
        c1 = card()
        l1 = QVBoxLayout(c1)
        l1.setSpacing(6)
        l1.addWidget(heading(1, "Choose your microphone"))
        row = QHBoxLayout()
        self.combo = QComboBox()
        self.combo.setMinimumWidth(160)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setProperty("class", "soft")
        self.btn_refresh.clicked.connect(self.refresh_devices)
        row.addWidget(self.combo, 1)
        row.addWidget(self.btn_refresh)
        l1.addLayout(row)
        row_b = QHBoxLayout()
        self.lbl_fmt = QLabel("")
        self.lbl_fmt.setFont(make_font(11))
        self.chk_live = QCheckBox("Live meter")
        self.chk_live.setToolTip("Keep the microphone on while idle so you can check levels before recording.")
        self.chk_live.setChecked(self.settings.value("live", True, type=bool))
        self.chk_live.toggled.connect(self.on_live_toggled)
        row_b.addWidget(self.lbl_fmt, 1)
        row_b.addWidget(self.chk_live)
        l1.addLayout(row_b)
        left.addWidget(c1)

        # ---- step 2: where files go ----------------------------------------------------------------
        c3 = card()
        l3 = QVBoxLayout(c3)
        l3.setSpacing(6)
        l3.addWidget(heading(2, "Where your recordings are saved"))
        self.lbl_dir = QLabel("")
        self.lbl_dir.setWordWrap(True)
        self.lbl_dir.setFont(make_font(12))
        l3.addWidget(self.lbl_dir)
        rd = QHBoxLayout()
        self.btn_dir = QPushButton("Change folder...")
        self.btn_open = QPushButton("Open folder")
        self.btn_default = QPushButton("Use default")
        self.btn_dir.clicked.connect(self.choose_dir)
        self.btn_open.clicked.connect(self.open_folder)
        self.btn_default.clicked.connect(self.use_default_dir)
        self.btn_default.setToolTip(f"Reset to {tilde(DEFAULT_DIR)}")
        for b_ in (self.btn_dir, self.btn_open, self.btn_default):
            b_.setProperty("class", "soft")
            rd.addWidget(b_)
        l3.addLayout(rd)
        name_row = QHBoxLayout()
        lab_n = QLabel("Name")
        lab_n.setFixedWidth(82)
        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("optional, e.g. Guitar idea")
        self.edit_name.setMaxLength(60)
        self.edit_name.setToolTip("Name for this take. Leave empty to use Sunny.")
        self.chk_stamp = QCheckBox("Date + time")
        self.chk_stamp.setChecked(self.settings.value("stamp", True, type=bool))
        self.chk_stamp.setToolTip("Add the date and time to the name so every take is unique.")
        name_row.addWidget(lab_n)
        name_row.addWidget(self.edit_name, 1)
        name_row.addWidget(self.chk_stamp)
        l3.addLayout(name_row)
        tag_row = QHBoxLayout()
        lab_t = QLabel("Copies tag")
        lab_t.setFixedWidth(82)
        self.edit_tag = QLineEdit(self.settings.value("tag", "", type=str))
        self.edit_tag.setPlaceholderText("optional, e.g. FINAL")
        self.edit_tag.setMaxLength(30)
        self.edit_tag.setToolTip("Added to the names of the FLAC / Apple Lossless / MP3 copies "
                                 "(not the WAV master) so they stand out in Finder.")
        tag_row.addWidget(lab_t)
        tag_row.addWidget(self.edit_tag, 1)
        l3.addLayout(tag_row)
        self.edit_name.textChanged.connect(self.update_preview)
        self.edit_tag.textChanged.connect(self.save_naming)
        self.chk_stamp.toggled.connect(self.save_naming)
        note = QLabel("Also make:")
        note.setFont(make_font(12, QFont.DemiBold))
        self.chk_flac = QCheckBox("FLAC")
        self.chk_alac = QCheckBox("Apple Lossless")
        self.chk_mp3 = QCheckBox("MP3 320k")
        self.chk_flac.setToolTip("Lossless, about half the size of WAV, verified bit-perfect. Plays almost everywhere.")
        self.chk_alac.setToolTip("Lossless .m4a for the Music app, iPhone and iTunes, verified bit-perfect.")
        self.chk_mp3.setToolTip("Minimally lossy, top-quality 320 kbps. Plays on absolutely everything.")
        self.chk_flac.setChecked(self.settings.value("flac", True, type=bool))
        self.chk_alac.setChecked(self.settings.value("alac", False, type=bool))
        self.chk_mp3.setChecked(self.settings.value("mp3", False, type=bool))
        for c_ in (self.chk_flac, self.chk_alac, self.chk_mp3):
            c_.toggled.connect(self.save_formats)
        if not (IS_MAC and shutil.which("afconvert")):
            self.chk_alac.setChecked(False)
            self.chk_alac.setEnabled(False)
            self.chk_alac.setToolTip("Needs macOS (uses the built-in afconvert).")
        frow = QHBoxLayout()
        frow.addWidget(note)
        for c_ in (self.chk_flac, self.chk_alac, self.chk_mp3):
            frow.addWidget(c_)
        l3.addLayout(frow)
        self.lbl_preview = QLabel("")
        self.lbl_preview.setFont(make_font(10))
        self.lbl_preview.setWordWrap(True)
        l3.addWidget(self.lbl_preview)
        self.update_preview()
        left.addWidget(c3)
        left.addStretch(1)

        # ---- step 3: level + record --------------------------------------------------------------------
        c2 = card()
        l2 = QVBoxLayout(c2)
        l2.setSpacing(4)
        l2.addWidget(heading(3, "Check the level, then record"))
        self.lbl_time = QLabel("00:00:00")
        self.lbl_time.setFont(make_font(30, QFont.Normal, mono=True))
        self.lbl_time.setAlignment(Qt.AlignCenter)
        self.meter = Meter()
        self.lbl_stats = QLabel("Peak  -inf dBFS      Clips 0      Dropouts 0")
        self.lbl_stats.setFont(make_font(11, mono=True))
        self.lbl_stats.setAlignment(Qt.AlignCenter)
        l2.addWidget(self.lbl_time)
        l2.addWidget(self.meter)
        l2.addWidget(self.lbl_stats)
        right.addWidget(c2)

        self.btn_rec = QPushButton("Record")
        self.btn_rec.setMinimumHeight(58)
        self.btn_rec.setCursor(Qt.PointingHandCursor)
        self.btn_rec.setStyleSheet(REC_IDLE)
        self.btn_rec.clicked.connect(self.toggle_record)
        right.addWidget(self.btn_rec)

        r3 = QHBoxLayout()
        self.btn_play = QPushButton("Play last take")
        self.btn_reveal = QPushButton("Show last take in Finder")
        for b in (self.btn_play, self.btn_reveal):
            b.setProperty("class", "soft")
            b.setEnabled(False)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_reveal.clicked.connect(self.reveal)
        r3.addWidget(self.btn_play)
        r3.addWidget(self.btn_reveal)
        right.addLayout(r3)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setFont(make_font(11, QFont.DemiBold))
        right.addWidget(self.status)
        self.logbox = QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setFont(make_font(11, mono=True))
        self.logbox.setMinimumHeight(48)
        self.logbox.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)   # soaks up spare height only
        right.addWidget(self.logbox, 1)

        cg = card()                       # see-through control
        lg = QHBoxLayout(cg)
        lg.setContentsMargins(14, 6, 14, 6)
        lab_g = QLabel("See-through")
        lab_g.setFont(make_font(12, QFont.DemiBold))
        self.sld_glass = QSlider(Qt.Horizontal)
        self.sld_glass.setRange(0, 98)
        self.sld_glass.setValue(self.settings.value("glass2", 85, type=int))
        self.lbl_glass = QLabel("")
        self.lbl_glass.setMinimumWidth(40)
        lg.addWidget(lab_g)
        lg.addWidget(self.sld_glass, 1)
        lg.addWidget(self.lbl_glass)
        right.addWidget(cg)
        self.sld_glass.valueChanged.connect(self.apply_glass)
        if self.solid:
            self.sld_glass.setEnabled(False)
            self.sld_glass.setToolTip("Started with --solid, so the window is opaque.")

        self.sky.translucent = not self.solid
        self.sky.grip_visible = self.frameless
        self.apply_glass(self.sld_glass.value())
        if not self.solid:                # outlined text: legible over any desktop, even at 98% see-through
            for w_ in self.findChildren(QLabel) + self.findChildren(QCheckBox):
                w_.setGraphicsEffect(Halo(w_))
        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(22, 22)
        self.grip.setVisible(self.frameless)
        self.grip.raise_()
        for b in self.findChildren(QPushButton):
            if b.property("class") == "soft":
                b.setCursor(Qt.PointingHandCursor)
                b.setMinimumHeight(34)
                b.style().unpolish(b)
                b.style().polish(b)

        self.out_dir = Path(self.settings.value("dir", str(DEFAULT_DIR)))
        self.refresh_dir_label()
        self.log(f"Recordings are saved in: {self.out_dir}")

        if sd is None:
            self.status.setText(f"Audio system unavailable: {SD_ERROR}")
            self.btn_rec.setEnabled(False)
        else:
            self.populate_devices()
            self.combo.currentIndexChanged.connect(self.on_device_changed)
            self.on_device_changed()

        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start(33)

    # ---- utilities --------------------------------------------------------- #
    def log(self, text):
        self.logbox.appendPlainText(text)

    def formats(self):
        f = []
        if self.chk_flac.isChecked():
            f.append("flac")
        if self.chk_alac.isChecked():
            f.append("alac")
        if self.chk_mp3.isChecked():
            f.append("mp3")
        return f

    def refresh_devices(self):
        if self.engine.recording:
            return
        self.engine.close()
        self.populate_devices()
        self.on_device_changed()

    def populate_devices(self):
        if sd is None or self.engine.recording:
            return
        try:
            sd._terminate()
            sd._initialize()                  # pick up newly plugged-in interfaces
        except Exception:
            pass
        self.combo.blockSignals(True)
        self.combo.clear()
        devices = Engine.list_inputs()
        for idx, name in devices:
            self.combo.addItem(name, idx)
        wanted = self.settings.value("device", "")
        pick = -1
        for i, (_, name) in enumerate(devices):
            if name == wanted:
                pick = i
        if pick < 0:
            for i, (_, name) in enumerate(devices):
                if "macbook" in name.lower():
                    pick = i
                    break
        if pick < 0:
            try:
                dflt = sd.default.device[0]
                pick = next((i for i, (idx, _) in enumerate(devices) if idx == dflt), 0)
            except Exception:
                pick = 0
        if devices:
            self.combo.setCurrentIndex(max(0, pick))
        self.combo.blockSignals(False)
        if not devices:
            self.status.setText("No microphone found. Plug one in and press Refresh.")

    def on_device_changed(self):
        if sd is None or self.engine.recording or self.combo.currentIndex() < 0:
            return
        self.settings.setValue("device", self.combo.currentText())
        self.engine.close()
        try:
            info = sd.query_devices(self.combo.currentData())
            ch = max(1, min(2, int(info["max_input_channels"])))
            self.lbl_fmt.setText(f"{info['default_samplerate'] / 1000:g} kHz, "
                                 f"{'stereo' if ch == 2 else 'mono'}, 24-bit, unprocessed")
            if self.chk_live.isChecked():
                self.engine.open(self.combo.currentData())
            self.status.setText("Ready. Speak or play something to check the level, then press Record.")
        except Exception as exc:
            self.status.setText(f"Could not open that microphone: {exc}")

    def on_live_toggled(self, on):
        self.settings.setValue("live", on)
        if self.engine.recording:
            return
        if on:
            self.on_device_changed()
        else:
            self.engine.close()

    def save_formats(self):
        self.settings.setValue("flac", self.chk_flac.isChecked())
        self.settings.setValue("alac", self.chk_alac.isChecked())
        self.settings.setValue("mp3", self.chk_mp3.isChecked())
        self.update_preview()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "grip"):
            self.grip.move(self.width() - 22, self.height() - 22)
            self.grip.raise_()

    def report_glass(self):
        """One log line that says whether macOS really gave the window an alpha channel."""
        try:
            fmt = self.windowHandle().format()
            self.log(f"Glass window: {'frameless' if self.frameless else 'framed'}, alpha channel "
                     f"{'yes' if fmt.alphaBufferSize() > 0 else 'NO'}, platform {QGuiApplication.platformName()}")
        except Exception as exc:
            self.log(f"Glass window: could not check ({exc})")

    def apply_glass(self, v):
        g = 0.0 if self.solid else v / 100.0
        self.sky.glass = g
        self.lbl_glass.setText(f"{v}%")
        self.setStyleSheet(make_style(g))
        self.settings.setValue("glass2", int(v))

    def naming(self):
        """(base name, copies tag) as they will be used for the next take, with DATE_TIME as a placeholder."""
        typed = safe_name(self.edit_name.text())
        base = typed or "Sunny"
        if self.chk_stamp.isChecked() or not typed:
            base += "_DATE_TIME"
        return base, safe_name(self.edit_tag.text())

    def update_preview(self):
        if not hasattr(self, "lbl_preview"):
            return
        base, tag = self.naming()
        lines = [f"WAV master:  {base}.wav"]
        exts = [e for e, on in ((".flac", self.chk_flac.isChecked()), (".m4a", self.chk_alac.isChecked()),
                                (".mp3", self.chk_mp3.isChecked())) if on]
        if exts:
            copies = f"{base}_{tag}" if tag else base
            lines.append(f"Copies:  {copies}  ({' '.join(exts)})")
        self.lbl_preview.setText("\n".join(lines))

    def save_naming(self):
        self.settings.setValue("tag", self.edit_tag.text())
        self.settings.setValue("stamp", self.chk_stamp.isChecked())
        self.update_preview()

    def refresh_dir_label(self):
        d = self.out_dir
        if d.is_dir():
            n = len(list(d.glob("*.wav")))
            note = f"{n} WAV recording{'s' if n != 1 else ''} already in this folder" if n else "Folder is ready and empty"
        else:
            note = "This folder will be created when you press Record"
        self.lbl_dir.setText(f"<span style='font-size:15px;font-weight:700'>{html.escape(tilde(d))}</span>"
                             f"<br><span style='font-size:11px'>{note}</span>")
        self.lbl_dir.setToolTip(str(d))

    def set_out_dir(self, d):
        self.out_dir = Path(d)
        self.settings.setValue("dir", str(self.out_dir))
        self.refresh_dir_label()
        self.log(f"Recordings will now be saved in: {self.out_dir}")

    def choose_dir(self):
        start = str(self.out_dir if self.out_dir.is_dir() else Path.home())
        d = QFileDialog.getExistingDirectory(self, "Choose where recordings are saved", start)
        if d:
            self.set_out_dir(d)

    def use_default_dir(self):
        self.set_out_dir(DEFAULT_DIR)

    def open_folder(self):
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.status.setText(f"Could not create that folder: {exc}")
            return
        if IS_MAC:
            subprocess.run(["open", str(self.out_dir)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.out_dir)))

    # ---- record / stop ------------------------------------------------------ #
    def toggle_record(self):
        if self.converting:
            return
        if self.engine.recording:
            self.finish_recording()
        else:
            self.begin_recording()

    def begin_recording(self):
        if self.player and self.player.active:
            self.player.stop()
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.out_dir).free < 300 * 1024 * 1024:
                self.status.setText("Less than 300 MB free in that folder - choose another folder.")
                return
            if not self.engine.alive:
                self.engine.open(self.combo.currentData())
            base, tag = self.naming()
            base = base.replace("DATE_TIME", datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
            stem, self.copy_stem = free_stems(self.out_dir, base, tag)
            self.current_master = self.out_dir / f"{stem}.wav"
            self.engine.start_recording(self.current_master)
        except Exception as exc:
            self.status.setText(f"Could not start recording: {exc}")
            return
        self.btn_rec.setText("Stop")
        self.btn_rec.setStyleSheet(REC_LIVE)
        for w_ in (self.combo, self.btn_refresh, self.btn_dir, self.btn_default, self.chk_live,
                   self.chk_flac, self.chk_alac, self.chk_mp3, self.btn_play,
                   self.edit_name, self.edit_tag, self.chk_stamp):
            w_.setEnabled(False)
        self.status.setText(f"Recording to {tilde(self.out_dir)}/{self.current_master.name}")

    def finish_recording(self):
        secs = self.engine.stop_recording()
        self.btn_rec.setText("Record")
        self.btn_rec.setStyleSheet(REC_IDLE)
        self.combo.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self.btn_dir.setEnabled(True)
        self.btn_default.setEnabled(True)
        self.chk_live.setEnabled(True)
        self.chk_flac.setEnabled(True)
        self.chk_mp3.setEnabled(True)
        for w_ in (self.edit_name, self.edit_tag, self.chk_stamp):
            w_.setEnabled(True)
        self.chk_alac.setEnabled(IS_MAC and bool(shutil.which("afconvert")))
        if not self.chk_live.isChecked():
            self.engine.close()
        master = self.current_master
        if self.engine.error:
            self.log(f"!! Disk error while writing: {self.engine.error}")
        if secs < 0.2:
            try:
                master.unlink()
            except OSError:
                pass
            self.status.setText("Nothing was recorded, so no file was kept.")
            self.btn_play.setEnabled(self.last_master is not None)
            return
        self.log(f"Captured {fmt_time(secs)}  -  clips: {self.engine.clips}  -  dropouts: {self.engine.overruns}")
        if not self.engine.heard_signal:
            self.log("!! The recording is pure digital silence - see the microphone permission note above.")
        self.last_master = master
        fmts = self.formats()
        if not fmts:
            self._conversion_done([master])
            return
        self.converting = True
        self.btn_rec.setEnabled(False)
        self.status.setText("Converting and verifying...")

        copy_stem = self.copy_stem

        def work():
            made = [master]
            try:
                made = convert_all(master, fmts, self.bridge.line.emit, copy_stem)
            finally:
                self.bridge.finished.emit(made)
        threading.Thread(target=work, daemon=True).start()

    def _conversion_done(self, made=None):
        self.converting = False
        self.btn_rec.setEnabled(True)
        self.btn_play.setEnabled(True)
        self.btn_reveal.setEnabled(True)
        if self.last_master is not None:
            folder = self.last_master.parent
            files = [Path(f) for f in (made or [self.last_master]) if Path(f).exists()]
            self.log(f"SAVED in {folder}  (press Open folder to see them)")
            for f in files:
                self.log(f"   {f.name}")
            kinds = ", ".join(f.suffix.lstrip(".").upper() for f in files)
            self.status.setText(f"Saved {len(files)} file{'s' if len(files) != 1 else ''} ({kinds}) in {tilde(folder)}")
            self.refresh_dir_label()

    # ---- playback / finder ---------------------------------------------------- #
    def toggle_play(self):
        if not self.player or not self.last_master:
            return
        if self.player.active:
            self.player.stop()
            self.btn_play.setText("Play last take")
            return
        try:
            self.player.start(self.last_master)
            self.btn_play.setText("Stop playback")
        except Exception as exc:
            self.status.setText(f"Playback failed: {exc}")

    def reveal(self):
        if not self.last_master:
            return
        if IS_MAC:
            subprocess.run(["open", "-R", str(self.last_master)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.out_dir)))

    # ---- 30 fps UI update -------------------------------------------------------- #
    def tick(self):
        e = self.engine
        if self.player and self.btn_play.text() != "Play last take" and not self.player.active:
            self.player.stop()
            self.btn_play.setText("Play last take")
        if not e.alive:
            self.meter.feed(0.0, 0.0)
            self.sky.level *= 0.9
            if e.recording:                   # device vanished mid-take: save what we have
                self.log("!! Microphone disconnected - saving what was captured.")
                self.finish_recording()
            return
        peak, rms = e.take_peak(), e.rms
        self.meter.feed(peak, rms)
        self.smooth = max(self.meter.frac(peak), self.smooth * 0.9)
        self.sky.level = self.smooth
        if e.recording:
            self.lbl_time.setText(fmt_time(e.frames / float(e.sr)))
        peak_db = self.meter.hold * 60.0 - 60.0
        self.lbl_stats.setText(f"Peak {peak_db:6.1f} dBFS      Clips {e.clips}      Dropouts {e.overruns}")
        if e.zero_frames > 3 * e.sr and not e.recording:
            self.status.setText("Hearing pure silence. Approve the microphone prompt, or allow your "
                                "Terminal / editor in System Settings > Privacy & Security > Microphone, "
                                "then restart the app.")
        elif e.recording and e.frames > 3 * e.sr and not e.heard_signal:
            self.status.setText("Recording digital silence - microphone permission is probably blocked "
                                "(System Settings > Privacy & Security > Microphone).")

    def closeEvent(self, ev):
        if self.engine.recording:
            self.engine.stop_recording()      # finalises the WAV so nothing is lost
        self.engine.close()
        if self.player:
            self.player.stop()
        ev.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    win = Window()
    avail = QGuiApplication.primaryScreen().availableGeometry()   # excludes menu bar and Dock
    w = max(820, min(920, avail.width() - 40))
    h = max(420, min(600, avail.height() - (40 if win.frameless else 70)))
    win.resize(w, h)
    win.move(avail.x() + (avail.width() - w) // 2, avail.y() + 16)
    win.show()
    win.report_glass()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
