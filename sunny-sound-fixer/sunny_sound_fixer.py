#!/usr/bin/env python3
"""
Sunny Sound Fixer  -  version 1.0.0

Makes spoken recordings easier to listen to. Open a sound file, press Auto-fix (or
pick a preset and move the sliders), compare the original and the fixed version
with volume-matched playback, then save a fixed copy. All processing happens on
your own computer and the original file is never changed.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media Productions.
MIT licence: see LICENSE.

Requirements: Python 3.9 or newer; PySide6, sounddevice, soundfile, numpy, scipy.
Optional: deepfilternet-rs (AI noise removal). On macOS, the built-in afconvert tool
adds Apple Lossless output and M4A/AAC input.

How to run:  python3 sunny_sound_fixer.py [sound file]     python3 sunny_sound_fixer.py --version

Details
-------
Open a recording (WAV, FLAC, MP3, M4A, AIFF, OGG ...) and make it easier to listen to:
  * volume brought to the level you choose (loudness in LUFS) with a true-peak safety limiter
  * voices made clearer: clarity, de-esser (sibilance), squawk / ring suppression
  * tone control and a 5-band equalizer, rumble cut
  * noise removal by a neural network that runs entirely on this computer (optional install),
    with a built-in non-AI cleaner as the fallback
  * volume evener + compressor so quiet and loud passages sit together
"Auto-fix" listens to your file and sets everything for you. Compare Original and Fixed with
loudness-matched playback, then save a 24-bit WAV (plus FLAC / Apple Lossless / MP3 if you like).
Your original file is never changed.

Run it:      python3 sunny_sound_fixer.py
Needs:       pip install PySide6 sounddevice soundfile numpy scipy   (script version: installed for you on first run)
Optional AI: pip install deepfilternet-rs        (the app has an install button for it)
Options:     --framed   normal macOS title bar     --solid   opaque window
"""
import html
import importlib
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

VERSION = "1.0.0"
FROZEN = getattr(sys, "frozen", False)      # True when running as a packaged app (.app / .exe)

if "--version" in sys.argv[1:]:
    print(f"Sunny Sound Fixer {VERSION}")
    sys.exit(0)


def _bootstrap():
    if FROZEN:                                # packaged apps already include their packages
        return
    wanted = (("numpy", "numpy"), ("scipy", "scipy"), ("soundfile", "soundfile"),
              ("sounddevice", "sounddevice"), ("PySide6", "PySide6"))
    missing = []
    for mod, pkg in wanted:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(pkg)
        except Exception:
            pass                          # installed but e.g. PortAudio absent: handled later
    if missing and not os.environ.get("SUNNY_BOOTSTRAPPED"):
        print("Sunny Sound Fixer: installing", ", ".join(missing), "...")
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

from PySide6.QtCore import (QObject, QPoint, QPointF, QRectF, QSettings, Qt, QTimer, QUrl,   # noqa: E402
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QGuiApplication, QLinearGradient,   # noqa: E402
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,   # noqa: E402
                               QGraphicsEffect, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizeGrip,
                               QSizePolicy, QSlider, QTabWidget, QTextEdit, QVBoxLayout, QWidget)

APP_NAME = "Sunny Sound Fixer"
NAVY = "#0B3C5D"
IS_MAC = sys.platform == "darwin"


# --------------------------------------------------------------------------- #
#  Helpers and file conversion (shared with Sunny Recorder)
# --------------------------------------------------------------------------- #
def tilde(path):
    """<home>/Music/x  ->  ~/Music/x  (friendlier to read)."""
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
    log(f"{master.name}  -  WAV master, {human_size(msize)}, processed and saved")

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


# =========================================================================== #
#  PART 1 - signal processing (numpy / scipy only; no GUI in here)
# =========================================================================== #
from scipy import signal                                   # noqa: E402
from scipy.ndimage import (gaussian_filter1d, median_filter,   # noqa: E402
                           minimum_filter1d, uniform_filter1d)


def db(x):
    return 20.0 * np.log10(np.maximum(x, 1e-9))


def lin(d):
    return 10.0 ** (d / 20.0)


def to_mono(x):
    return x.mean(axis=1)


def linked(x):
    """Per-sample level shared by all channels (so stereo dynamics stay balanced)."""
    return np.sqrt(np.mean(np.square(x), axis=1))


def frame_energy(m, win, hop):
    """Mean-square of overlapping frames; returns (energies, start indices)."""
    win = max(1, min(win, len(m)))
    c = np.concatenate([[0.0], np.cumsum(np.square(m, dtype=np.float64))])
    starts = np.arange(0, len(m) - win + 1, hop)
    return (c[starts + win] - c[starts]) / win, starts


def gain_to_samples(gain_db, centers, n):
    """Interpolate a per-frame gain curve (dB) to a per-sample linear gain."""
    if len(gain_db) == 1:
        return np.full(n, lin(gain_db[0]))
    return lin(np.interp(np.arange(n), centers, gain_db))


def follow(values, attack, release):
    """Asymmetric one-pole follower. attack/release are per-step smoothing coefficients (0..1)."""
    out = np.empty_like(values, dtype=np.float64)
    e = float(values[0])
    for i, v in enumerate(values):
        k = attack if v > e else release
        e = k * e + (1.0 - k) * v
        out[i] = e
    return out


def coef(ms, step_s):
    return float(np.exp(-step_s / max(ms / 1000.0, 1e-6)))


# ---- EQ building blocks (RBJ cookbook biquads as second-order sections) ----------- #
def biquad(kind, fs, f0, gain_db, q=0.9):
    f0 = min(f0, 0.45 * fs)
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2 * np.pi * f0 / fs
    cw, sw = np.cos(w0), np.sin(w0)
    alpha = sw / (2.0 * q)
    if kind == "peak":
        b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
        a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    else:
        sq = 2 * np.sqrt(A) * alpha
        if kind == "lowshelf":
            b = [A * ((A + 1) - (A - 1) * cw + sq), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - sq)]
            a = [(A + 1) + (A - 1) * cw + sq, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - sq]
        else:  # highshelf
            b = [A * ((A + 1) + (A - 1) * cw + sq), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - sq)]
            a = [(A + 1) - (A - 1) * cw + sq, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - sq]
    b = np.array(b) / a[0]
    a = np.array(a) / a[0]
    return np.r_[b, a]


def run_sos(x, rows):
    if not rows:
        return x
    return signal.sosfilt(np.array(rows, dtype=np.float64), x, axis=0)


def highpass_rows(fs, hz, order=4):
    if hz <= 0:
        return []
    return list(signal.butter(order, hz, "highpass", fs=fs, output="sos"))


# ---- loudness (ITU-R BS.1770 / EBU R128) ----------------------------------------------- #
def k_weight_rows(fs):
    G, Q, fc = 3.999843853973347, 0.7071752369554196, 1681.9744509555319
    K = np.tan(np.pi * fc / fs)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    s1 = [(Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0,
          1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0]
    fc2, Q2 = 38.13547087602444, 0.5003270373238773
    K = np.tan(np.pi * fc2 / fs)
    a0 = 1.0 + K / Q2 + K * K
    s2 = [1.0, -2.0, 1.0, 1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q2 + K * K) / a0]
    return [np.array(s1), np.array(s2)]


def lufs(x, fs):
    """Integrated loudness in LUFS (returns -inf for silence)."""
    y = run_sos(x, k_weight_rows(fs))
    win, hop = int(0.4 * fs), int(0.1 * fs)
    z = 0.0
    for c in range(y.shape[1]):
        e, _ = frame_energy(y[:, c], win, hop)
        z = z + e
    l = -0.691 + 10 * np.log10(z + 1e-12)
    keep = l > -70.0
    if not keep.any():
        return -np.inf
    rel = -0.691 + 10 * np.log10(np.mean(z[keep])) - 10.0
    keep = l > max(rel, -70.0)
    if not keep.any():
        return -np.inf
    return float(-0.691 + 10 * np.log10(np.mean(z[keep])))


def true_peak_db(x, fs, block=1 << 19):
    """Inter-sample ('true') peak in dBTP using 4x oversampling."""
    peak = 0.0
    for i in range(0, len(x), block):
        seg = x[max(0, i - 64): i + block + 64]
        up = signal.resample_poly(seg, 4, 1, axis=0)
        peak = max(peak, float(np.abs(up).max()))
    return float(db(peak))


def level_stats(x, fs):
    """Noise floor / speech level / activity mask from 400 ms frames (dBFS RMS)."""
    win, hop = int(0.4 * fs), int(0.1 * fs)
    e, starts = frame_energy(to_mono(x), win, hop)
    lvl = 10 * np.log10(e + 1e-12)
    valid = lvl > -85.0                                  # ignore stretches of digital silence
    floor = float(np.percentile(lvl[valid] if valid.sum() > 3 else lvl, 10))
    active = lvl > floor + 8.0
    if active.sum() < max(3, 0.05 * len(lvl)):      # steady material (music, tone): all frames count
        active = np.ones_like(lvl, dtype=bool)
    speech = float(np.percentile(lvl[active], 90))
    return dict(lvl=lvl, starts=starts, win=win, floor=floor, active=active, speech=speech)


# ---- dynamics --------------------------------------------------------------------------------------------- #
def auto_level(x, fs, amount, target_db=-20.0, max_up=14.0, max_down=9.0):
    """Slow gain riding: evens out quiet and loud passages, never lifts the noise between words."""
    if amount <= 0:
        return x
    st = level_stats(x, fs)
    lvl, starts, win, act = st["lvl"], st["starts"], st["win"], st["active"]
    desired = np.clip(target_db - lvl, -max_down, max_up) * amount
    idx = np.arange(len(lvl))
    if act.sum() == 0:
        return x
    desired = np.interp(idx, idx[act], desired[act])          # hold gain through pauses
    step = 0.1
    g = -follow(-desired, coef(300, step), coef(1000, step))  # gain drops quickly (300 ms), rises slowly (1 s)
    centers = starts + win / 2.0
    return x * gain_to_samples(g, centers, len(x))[:, None]


def compressor(x, fs, thresh_db, ratio, attack_ms=6.0, release_ms=140.0, knee_db=8.0):
    hop = max(1, int(fs * 0.002))
    pk = np.max(np.abs(x), axis=1)
    nfr = len(pk) // hop
    if nfr < 2:
        return x
    fr = pk[: nfr * hop].reshape(nfr, hop).max(axis=1)
    lvl = db(fr)
    step = hop / fs
    env = follow(lvl, coef(attack_ms, step), coef(release_ms, step))
    over = env - thresh_db
    slope = 1.0 / ratio - 1.0
    gr = np.where(over <= -knee_db / 2, 0.0,
                  np.where(over >= knee_db / 2, slope * over, slope * (over + knee_db / 2) ** 2 / (2 * knee_db)))
    centers = np.arange(nfr) * hop + hop / 2.0
    return x * gain_to_samples(gr, centers, len(x))[:, None]


def deesser(x, fs, freq, amount_db, active_floor_db=None):
    """Split-band de-esser: only the sibilant band is turned down, only while it sticks out."""
    if amount_db <= 0.05:
        return x
    hi = min(freq * 1.75, 0.47 * fs)                    # sibilance spreads well above its centre frequency
    lo = min(freq * 0.68, hi * 0.6)
    # zero-phase 4th-order band: subtracting a scaled copy then turns that whole band down evenly
    band = signal.sosfiltfilt(signal.butter(4, [lo, hi], "bandpass", fs=fs, output="sos"), x, axis=0)
    below = run_sos(x, list(signal.butter(2, lo * 0.8, "lowpass", fs=fs, output="sos")))
    hop = max(1, int(fs * 0.002))
    eb, starts = frame_energy(linked(band), hop * 2, hop)
    el, _ = frame_energy(linked(below), hop * 2, hop)
    ef, _ = frame_energy(linked(x), hop * 2, hop)
    if len(eb) < 3:
        return x
    ratio = np.sqrt(eb / (el + 1e-12))
    lf = 10 * np.log10(ef + 1e-12)
    okf = lf > -100.0
    floor = np.percentile(lf[okf] if okf.sum() > 5 else lf, 10) if active_floor_db is None else active_floor_db
    act = lf > floor + 10.0
    if act.sum() < 5:
        return x
    # threshold = typical voiced level of the band plus 4-8 dB: a bigger 'amount' also reacts earlier
    thr = np.percentile(ratio[act], 30) * (2.6 - 1.0 * min(1.0, amount_db / 12.0))
    red = np.clip(20 * np.log10(np.maximum(ratio, 1e-9) / thr) * 0.85, 0.0, amount_db)
    red = np.where(act & (10 * np.log10(eb + 1e-12) > floor - 5.0), red, 0.0)
    step = hop / fs
    g = -follow(red, coef(1.5, step), coef(35.0, step))       # dip fast, recover slowly
    centers = starts + hop - hop                            # act 2 ms early, so the start of an 's' is caught too
    gl = gain_to_samples(g, centers, len(x))[:, None]
    return x - band * (1.0 - gl)


def peak_track(x, oversample=True, block=1 << 19):
    """Per-sample peak across channels; with oversample=True it also sees the peaks between samples."""
    if not oversample:
        return np.max(np.abs(x), axis=1)
    out = np.empty(len(x))
    pad = 64
    for i in range(0, len(x), block):
        seg = x[max(0, i - pad): i + block + pad]
        up = np.abs(signal.resample_poly(seg, 4, 1, axis=0)).max(axis=1)
        k0 = i - max(0, i - pad)
        n = min(block, len(x) - i)
        out[i: i + n] = up[4 * k0: 4 * (k0 + n)].reshape(n, 4).max(axis=1)
    return np.maximum(out, np.max(np.abs(x), axis=1))


def limiter(x, fs, ceiling_db=-1.0, lookahead_ms=6.0, release_ms=120.0):
    """Look-ahead true-peak limiter. Smoothing window equals the look-ahead, so peaks never pass the ceiling."""
    ceil = lin(ceiling_db)
    peak = np.max(np.abs(x), axis=1)
    if peak.max() <= ceil * 0.7:                 # nowhere near the ceiling, even between samples
        return x
    peak = peak_track(x)
    if peak.max() <= ceil:
        return x
    need = np.minimum(1.0, ceil / np.maximum(peak, 1e-12))
    L = max(1, int(fs * lookahead_ms / 1000.0))
    g = minimum_filter1d(need, size=2 * L + 1, mode="nearest")
    g = uniform_filter1d(g, size=2 * L + 1, mode="nearest")
    # slow, linear recovery after a reduction:  g_r[n] = min_k<=n ( g[k] + step*(n-k) )
    step = 1.0 / (release_ms / 1000.0 * fs)
    n = np.arange(len(g))
    g = np.minimum(step * n + np.minimum.accumulate(g - step * n), 1.0)
    g = np.minimum(g, need)
    return x * g[:, None]


# ---- squawk / resonance finder --------------------------------------------------------------------------- #
def active_audio(x, fs, max_seconds=90):
    st = level_stats(x, fs)
    m = to_mono(x)
    parts, total = [], 0
    for s, a in zip(st["starts"], st["active"]):
        if a:
            parts.append(m[s: s + int(0.1 * fs)])          # each 100 ms hop of an active frame
            total += len(parts[-1])
            if total > max_seconds * fs:
                break
    return (np.concatenate(parts) if parts else m), st


def spectrum_db(m, fs, nperseg=4096):
    f, p = signal.welch(m, fs, nperseg=min(nperseg, len(m)), noverlap=min(nperseg, len(m)) // 2)
    return f, 10 * np.log10(p + 1e-20)


def find_resonances(x, fs, max_bands=4, fmin=700.0, fmax=6500.0):
    """Broad peaks in the long-term voice spectrum that stand out from their surroundings (honk, squawk, ring)."""
    m, _ = active_audio(x, fs)
    if len(m) < fs * 2:
        return []
    f, ps = spectrum_db(m, fs)
    top = min(9000.0, 0.45 * fs)
    logf = np.geomspace(200.0, top, 500)
    curve = np.interp(logf, f, ps)
    ppo = 500 / np.log2(top / 200.0)                       # grid points per octave
    curve = gaussian_filter1d(curve, sigma=ppo * 0.12)     # merge voice harmonics into an envelope
    base = median_filter(curve, size=int(ppo * 1.2) | 1, mode="nearest")
    prom = curve - base
    pk, props = signal.find_peaks(prom, prominence=3.0, distance=int(ppo * 0.35))
    out = []
    for i, p in zip(pk, props["prominences"]):
        if fmin <= logf[i] <= fmax:
            w = signal.peak_widths(prom, [i], rel_height=0.5)[0][0]
            q = float(np.clip(1.414 / max(w / ppo, 0.15), 1.6, 10.0))
            out.append((float(logf[i]), q, float(p)))
    out.sort(key=lambda t: -t[2])
    return out[:max_bands]


def resonance_rows(fs, bands, strength, max_cut=8.0):
    rows = []
    for f0, q, prom in bands:
        cut = -min(max_cut, max(prom - 1.5, 0.0) * 0.8) * strength
        if cut < -0.15:
            rows.append(biquad("peak", fs, f0, cut, q))
    return rows


# ---- noise reduction ---------------------------------------------------------------------------------------- #
def spectral_denoise(x, fs, depth_db=16.0):
    """Built-in (non-AI) cleaner: learns the noise from the quietest moments and subtracts it."""
    out = np.empty_like(x)
    floor = lin(-depth_db)
    for c in range(x.shape[1]):
        f, t, Z = signal.stft(x[:, c], fs, nperseg=2048, noverlap=1536)
        p = np.abs(Z) ** 2
        noise = np.percentile(p, 12, axis=1, keepdims=True) * 1.6
        gain = np.maximum(1.0 - 1.4 * noise / (p + 1e-18), floor)
        gain = uniform_filter1d(uniform_filter1d(gain, 3, axis=1), 3, axis=0)
        _, y = signal.istft(Z * gain, fs, nperseg=2048, noverlap=1536)
        y = y[: len(x)]
        out[: len(y), c] = y
        if len(y) < len(x):
            out[len(y):, c] = 0.0
    return out


def ai_engine_available():
    try:
        import deepfilternet_rs                             # noqa: F401
        return True
    except Exception:
        return False


def ai_denoise(x, fs, progress=None, cancelled=None):
    """Neural noise removal (DeepFilterNet, runs entirely on this computer, mono 48 kHz internally)."""
    from deepfilternet_rs import DeepFilterNetRealtime
    from math import gcd
    g = gcd(48000, int(fs))
    up, down = 48000 // g, int(fs) // g
    out = np.zeros_like(x)
    st = level_stats(x, fs)
    pre = lin(float(np.clip(-24.0 - st["speech"], 0.0, 24.0)))      # lift very quiet files before the model
    total = x.shape[1]
    for c in range(total):
        m = x[:, c] * pre
        if fs != 48000:
            m = signal.resample_poly(m, up, down)
        m = m.astype(np.float32)
        proc = DeepFilterNetRealtime(model_path=None, atten_lim=100.0, log_level="error",
                                     compensate_delay=True, post_filter_beta=0.0)
        chunk = proc.frame_length * 100
        pieces = []
        for i in range(0, len(m), chunk):
            if cancelled and cancelled():
                proc.close()
                raise RuntimeError("cancelled")
            o = proc.process_chunk(m[i: i + chunk])
            if o.size:
                pieces.append(o)
            if progress:
                progress((c + min(1.0, (i + chunk) / max(len(m), 1))) / total)
        tail = proc.finalize()
        if tail.size:
            pieces.append(tail)
        y = np.concatenate(pieces) if pieces else np.zeros(0, np.float32)
        y = np.pad(y, (0, max(0, len(m) - len(y))))[: len(m)].astype(np.float64)
        if fs != 48000:
            y = signal.resample_poly(y, down, up)
        y = np.pad(y, (0, max(0, len(x) - len(y))))[: len(x)]
        out[:, c] = y / pre
    return out


# ---- the whole chain ------------------------------------------------------------------------------------------ #
DEFAULTS = dict(rumble=80, ai_on=False, ai_amount=70, squawk=40, clarity=35, deess=45, deess_hz=6500,
                tone=0, eq_100=0.0, eq_300=0.0, eq_1k=0.0, eq_3k=0.0, eq_8k=0.0,
                autolevel=50, compress=35, normalize=True, target=-16.0, ceiling=-1.0, mono=False)


def eq_rows(fs, P):
    c, t = P["clarity"] / 100.0, P["tone"] / 100.0
    rows = []
    spec = [("peak", 3000, 4.0 * c, 0.9), ("peak", 280, -3.0 * c, 1.0), ("highshelf", 9000, 2.0 * c, 0.7),
            ("lowshelf", 200, -4.5 * t, 0.7), ("highshelf", 4000, 4.5 * t, 0.7),
            ("lowshelf", 100, P["eq_100"], 0.7), ("peak", 300, P["eq_300"], 0.9), ("peak", 1000, P["eq_1k"], 0.9),
            ("peak", 3000, P["eq_3k"], 0.9), ("highshelf", 8000, P["eq_8k"], 0.7)]
    for kind, f0, g, q in spec:
        if abs(g) >= 0.05 and f0 < 0.45 * fs:
            rows.append(biquad(kind, fs, f0, g, q))
    return rows


def process(x, fs, P, ai_cache=None, progress=None, cancelled=None, notes=None):
    """Run the chain on x (n, ch float64) and return the fixed audio. notes: list to receive messages."""
    notes = notes if notes is not None else []
    prog = progress or (lambda f, s: None)
    y = x.astype(np.float64, copy=True)
    if P["mono"] and y.shape[1] > 1:
        y = np.repeat(to_mono(y)[:, None], 1, axis=1)
    prog(0.02, "Cutting rumble")
    y = run_sos(y, highpass_rows(fs, P["rumble"]))

    if P["ai_on"] and P["ai_amount"] > 0:
        amt = P["ai_amount"] / 100.0
        key = ("ai", len(y), float(y[:: max(1, len(y) // 997)].sum()), P["rumble"], P["mono"], ai_available_flag())
        wet = ai_cache.get(key) if ai_cache is not None else None
        if wet is None:
            if ai_available_flag():
                prog(0.06, "AI noise cleanup (running on this computer)")
                wet = ai_denoise(y, fs, progress=lambda f: prog(0.06 + 0.5 * f, "AI noise cleanup"), cancelled=cancelled)
            else:
                prog(0.06, "Noise cleanup (built-in)")
                wet = spectral_denoise(y, fs)
                notes.append("AI engine not installed, used the built-in spectral cleaner instead.")
            if ai_cache is not None:
                ai_cache.clear()
                ai_cache[key] = wet
        y = y * (1.0 - amt) + wet * amt

    prog(0.6, "Equalizing")
    rows = []
    if P["squawk"] > 0:
        bands = find_resonances(y, fs)
        rows += resonance_rows(fs, bands, P["squawk"] / 100.0)
        if bands:
            notes.append("Squawk cuts at " + ", ".join(f"{b[0]:.0f} Hz" for b in bands if b))
    rows += eq_rows(fs, P)
    y = run_sos(y, rows)

    prog(0.7, "Leveling the volume")
    y = auto_level(y, fs, P["autolevel"] / 100.0)
    if P["compress"] > 0:
        a = P["compress"] / 100.0
        st = level_stats(y, fs)
        y = compressor(y, fs, thresh_db=st["speech"] + 5.0 - 5.0 * a, ratio=1.0 + 3.5 * a)
    prog(0.8, "Taming sibilance")
    y = deesser(y, fs, P["deess_hz"], 12.0 * P["deess"] / 100.0)

    prog(0.9, "Setting the final volume")
    ceil = P["ceiling"]
    if P["normalize"]:
        cur = lufs(y, fs)
        if np.isfinite(cur):
            want = P["target"] - cur
            if want > 36.0:
                notes.append("This file is extremely quiet; volume boost was capped at +36 dB.")
                want = 36.0
            y = limiter(y * lin(want), fs, ceil)
            for _ in range(3):
                got = lufs(y, fs)
                if not np.isfinite(got) or abs(got - P["target"]) <= 0.25:
                    break
                y = limiter(y * lin(min(P["target"] - got, 6.0)), fs, ceil)
            got = lufs(y, fs)
            if np.isfinite(got) and got < P["target"] - 0.6:
                notes.append(f"Peaks stop this file from getting louder without distortion: reached {got:.1f} LUFS.")
        else:
            notes.append("The file is silent, so volume was left alone.")
    else:
        y = limiter(y, fs, ceil)
    tp = true_peak_db(y, fs)
    if tp > ceil + 0.02:
        y = y * lin(ceil - tp)
    return np.clip(y, -1.0, 1.0)


def ai_available_flag():
    return ai_engine_available()


# =========================================================================== #
#  PART 2 - listening to the file (analysis + auto-fix) and reading / writing files
# =========================================================================== #
def analyze(x, fs):
    """Measure what is wrong with a recording."""
    st = level_stats(x, fs)
    m, _ = active_audio(x, fs)
    f, ps = spectrum_db(m, fs)
    top = 0.45 * fs

    def bd(lo, hi):
        mk = (f >= lo) & (f <= min(hi, top))
        return float(10 * np.log10(np.mean(10 ** (ps[mk] / 10)) + 1e-20)) if mk.any() else -120.0

    lv, act = st["lvl"], st["active"]
    a = dict(fs=fs, seconds=len(x) / fs, channels=x.shape[1], lufs=lufs(x, fs),
             peak_db=float(db(np.abs(x).max())), floor=st["floor"], speech=st["speech"],
             snr=st["speech"] - st["floor"],
             dr=float(np.percentile(lv[act], 95) - np.percentile(lv[act], 10)) if act.any() else 0.0,
             rumble=bd(20, 70) - bd(300, 3000), mud=bd(200, 400) - bd(1000, 3000),
             bright=bd(5000, 9000) - bd(1000, 3000))
    # sibilance: how far the 's' sounds stick out, and where they live
    n_fft = 1024
    if len(m) > n_fft * 8:
        fr, _, Z = signal.stft(m, fs, nperseg=n_fft, noverlap=n_fft * 3 // 4)
        mag = np.abs(Z) ** 2
        hi_top = min(10000.0, top)
        hb = (fr >= 4000) & (fr <= hi_top)
        lb = (fr >= 100) & (fr < 4000)
        r = mag[hb].sum(axis=0) / (mag[lb].sum(axis=0) + 1e-18)
        loud = mag.sum(axis=0) > np.percentile(mag.sum(axis=0), 30)
        idx = np.where(loud & (r >= np.percentile(r[loud], 95)))[0] if loud.any() else np.array([], int)
        a["sib_index"] = float(10 * np.log10(np.percentile(r[loud], 95) + 1e-12)) if loud.any() else -30.0
        a["sib_hz"] = 6500.0
        if len(idx):
            spec = mag[:, idx].mean(axis=1)
            cb = (fr >= 4500) & (fr <= min(9500.0, top))
            if cb.any():
                a["sib_hz"] = float(fr[cb][np.argmax(gaussian_filter1d(spec[cb], 3))])
    else:
        a["sib_index"], a["sib_hz"] = -30.0, 6500.0
    a["resonances"] = find_resonances(x, fs)
    return a


def describe(a):
    """Rate every measurement in plain words. Returns (name, value, verdict, level 0 ok/1 fair/2 poor, explanation)."""
    rows = []

    def add(name, value, verdict, level, why):
        rows.append((name, value, verdict, level, why))

    lu = a["lufs"]
    if not np.isfinite(lu):
        add("Loudness", "silent", "no sound found", 2, "Overall volume as the ear judges it (LUFS).")
    else:
        v, lv = (("very quiet", 2) if lu < -30 else ("quiet", 1) if lu < -22 else ("very loud", 1) if lu > -12
                 else ("good range", 0))
        add("Loudness", f"{lu:.1f} LUFS", v, lv,
            "Overall volume as the ear judges it. Podcasts and videos aim for about -16 LUFS.")
    pk = a["peak_db"]
    v, lv = (("at the limit, may be clipping", 2) if pk > -0.5 else ("little headroom", 1) if pk > -3 else ("fine", 0))
    add("Loudest peak", f"{pk:.1f} dBFS", v, lv, "The single loudest instant. 0 dBFS is the most a file can hold.")
    snr = a["snr"]
    v, lv = (("very noisy", 2) if snr < 15 else ("noisy", 2) if snr < 25 else ("some noise", 1) if snr < 34
             else ("clean", 0))
    add("Voice above noise", f"{snr:.0f} dB", v, lv,
        "How far the speech sits above the hiss, fans and room sound between the words.")
    dr = a["dr"]
    v, lv = (("steady", 0) if dr < 8 else ("some variation", 1) if dr < 15 else ("large swings", 2))
    add("Volume swings", f"{dr:.0f} dB", v, lv, "The gap between the quiet and the loud parts of the recording.")
    r = a["rumble"]
    v, lv = (("strong rumble or hum", 2) if r > -12 else ("some rumble", 1) if r > -22 else ("none", 0))
    add("Low rumble", "below 70 Hz", v, lv, "Thumps, desk bumps and mains hum that you feel more than hear.")
    m = a["mud"]
    v, lv = (("muddy", 2) if m > 12 else ("slightly muddy", 1) if m > 8 else ("clear", 0))
    add("Muddiness", f"{m:+.0f} dB", v, lv, "Boomy low-mids (200-400 Hz) compared with the speech frequencies.")
    br = a["bright"]
    v, lv = (("dull", 1) if br < -32 else ("thin or harsh", 1) if br > -10 else ("balanced", 0))
    add("Brightness", f"{br:+.0f} dB", v, lv, "Treble (5-9 kHz) compared with the speech frequencies.")
    si = a["sib_index"]
    v, lv = (("harsh", 2) if si > -3 else ("noticeable", 1) if si > -9 else ("mild", 0))
    add("Sibilance ('s' sounds)", f"around {a['sib_hz'] / 1000:.1f} kHz", v, lv,
        "How sharply the 's' and 'sh' sounds stick out.")
    res = a["resonances"]
    if res:
        add("Squawk / ringing", ", ".join(f"{f0:.0f} Hz" for f0, _, _ in res), "found", 1,
            "Honky or ringing tones that stand out from the rest of the voice.")
    else:
        add("Squawk / ringing", "none found", "clean", 0, "Honky or ringing tones that stand out from the voice.")
    return rows


def suggest(a, ai_ok):
    """Turn the measurements into slider settings. Returns (settings, changes) where each change is
    (tab, slider name, new setting, why)."""
    P = dict(DEFAULTS)
    ch = []

    def note(tab, name, setting, why):
        ch.append((tab, name, setting, why))

    if a["rumble"] > -12:
        P["rumble"] = 110
    elif a["rumble"] > -22:
        P["rumble"] = 90
    else:
        P["rumble"] = 70
    note("Clean-up", "Rumble cut", f"{P['rumble']} Hz", "Removes the low thumps and hum below that pitch.")
    snr = a["snr"]
    P["ai_on"] = bool(snr < 34)
    P["ai_amount"] = int(np.clip(100 - (snr - 8) * 3.2, 30, 95))
    if P["ai_on"]:
        note("Clean-up", "Noise cleanup", f"ON at {P['ai_amount']}%",
             f"The voice is only {snr:.0f} dB above the background noise." +
             ("" if ai_ok else " The AI engine is not installed, so the built-in cleaner will do it."))
    else:
        note("Clean-up", "Noise cleanup", "OFF", f"The voice is {snr:.0f} dB above the noise, which is clean enough.")
    res = a["resonances"]
    if res:
        worst = max(p for _, _, p in res)
        P["squawk"] = int(np.clip(28 + 7 * worst, 30, 85))
        note("Voice", "Squawk suppression", f"{P['squawk']}%",
             "Gently notches out ringing near " + ", ".join(f"{f0:.0f} Hz" for f0, _, _ in res) + ".")
    else:
        P["squawk"] = 0
        note("Voice", "Squawk suppression", "Off", "No honky or ringing tones were found.")
    P["clarity"] = int(np.clip(35 + (a["mud"] > 12) * 15 + (a["bright"] < -30) * 10, 30, 70))
    note("Voice", "Clarity", f"{P['clarity']}%",
         "Lifts the consonants that carry meaning" + (" and trims the muddy low-mids." if a["mud"] > 12 else "."))
    if a["bright"] < -32:
        P["tone"] = 20
        note("Tone & EQ", "Tone", "+20 (brighter)", "The recording sounds dull.")
    elif a["bright"] > -10:
        P["tone"] = -20
        note("Tone & EQ", "Tone", "-20 (warmer)", "The recording sounds thin or harsh.")
    P["deess_hz"] = int(np.clip(round(a["sib_hz"] / 100.0) * 100, 4500, 9500))
    P["deess"] = 65 if a["sib_index"] > -3 else 45 if a["sib_index"] > -9 else 25
    note("Voice", "De-esser", f"{P['deess']}% at {P['deess_hz'] / 1000:.1f} kHz",
         "Turns down the sharp 's' sounds, centred where they were measured.")
    P["autolevel"] = 40 if a["dr"] < 10 else 65 if a["dr"] < 18 else 80
    P["compress"] = 35 if a["dr"] < 10 else 50
    note("Level", "Volume evener", f"{P['autolevel']}%", f"Volume swings by {a['dr']:.0f} dB, so quiet passages are brought up.")
    note("Level", "Compressor", f"{P['compress']}%", "Gently evens out the loudest syllables.")
    P["normalize"], P["target"], P["ceiling"] = True, -16.0, -1.0
    note("Level", "Final volume", "-16 LUFS, ceiling -1.0 dB",
         f"Brings the file from {a['lufs']:.1f} LUFS to the podcast and video standard without clipping.")
    return P, ch


PRESETS = {
    "Voice - podcast / interview": dict(DEFAULTS),
    "Voice - noisy room": dict(DEFAULTS, rumble=100, ai_on=True, ai_amount=85, squawk=50, clarity=45, deess=55,
                               autolevel=65, compress=50),
    "Music - gentle polish": dict(DEFAULTS, rumble=30, squawk=0, clarity=0, deess=0, autolevel=0, compress=0,
                                  target=-14.0),
    "Everything off": dict(DEFAULTS, rumble=0, squawk=0, clarity=0, deess=0, autolevel=0, compress=0, normalize=False),
}


# ---- reading and writing ---------------------------------------------------------------------------------------- #
def load_audio(path):
    path = Path(path)
    src = path
    tmp = None
    if path.suffix.lower() in (".m4a", ".aac", ".mp4", ".alac") and shutil.which("afconvert"):
        tmp = Path(tempfile.mkdtemp()) / "in.wav"                 # macOS decodes Apple formats for us
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEF32", str(path), str(tmp)], check=True, capture_output=True)
        src = tmp
    try:
        x, fs = sf.read(str(src), always_2d=True, dtype="float64")
    finally:
        if tmp is not None:
            shutil.rmtree(tmp.parent, ignore_errors=True)
    if x.shape[1] > 2:
        x = x[:, :2]
    return x, int(fs)


def save_wav(y, fs, path, bits=24):
    if bits == 16:                                            # TPDF dither before the 16-bit rounding
        rng = np.random.default_rng()
        y = np.clip(y + (rng.random(y.shape) - rng.random(y.shape)) / 32768.0, -1.0, 1.0)
        sf.write(str(path), y, fs, subtype="PCM_16")
    else:
        sf.write(str(path), y, fs, subtype="PCM_24")


# --------------------------------------------------------------------------- #
#  Look and feel (same sunny scene as Sunny Recorder)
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


# =========================================================================== #
#  PART 3 - the window
# =========================================================================== #
EXTRA_STYLE = f"""
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: rgba(255,255,255,175); color: {NAVY}; padding: 5px 13px; border-radius: 11px;
               margin-right: 4px; font-weight: 600; font-size: 12px; }}
QTabBar::tab:selected {{ background: #FF9A3C; color: white; }}
QProgressBar {{ background: rgba(255,255,255,175); border-radius: 8px; max-height: 14px; text-align: center;
               color: {NAVY}; font-size: 10px; }}
QProgressBar::chunk {{ background: #FF9A3C; border-radius: 8px; }}
QTextEdit {{ background: rgba(255,255,255,210); color: {NAVY}; border: none; border-radius: 14px; padding: 6px; }}
QCheckBox {{ padding-right: 4px; }}
QPushButton[class="ab"] {{ background: rgba(255,255,255,200); color: {NAVY}; border: 2px solid #BFE4FA;
               border-radius: 14px; padding: 6px 14px; font-weight: 700; font-size: 13px; }}
QPushButton[class="ab"]:checked {{ background: #FF9A3C; color: white; border-color: #FF9A3C; }}
"""


LEVEL_COL = {0: "#1E7B45", 1: "#B86200", 2: "#C0392B"}
INTRO_HTML = ("<p style='margin:0'><b>What is this box?</b><br>"
              "This is the <b>Auto-fix report</b>. When you open a sound file, I measure it here: loudness, "
              "background noise, harsh 's' sounds, honky or ringing tones, rumble and volume swings, and I rate "
              "each one in plain words.<br><br>"
              "Press <b>Auto-fix</b> and I also list every slider I moved, and why. "
              "Your original file is never changed; fixed copies are saved separately.</p>")


def about_html(a):
    out = ["<p style='margin:0 0 3px 0'><b>About your file</b> "
           "<span style='font-size:10px'>(measured just now, nothing has been changed yet)</span></p>"]
    for name, value, verdict, level, why in describe(a):
        out.append(f"<p style='margin:1px 0'><b>{html.escape(name)}</b>: {html.escape(value)} - "
                   f"<b style='color:{LEVEL_COL[level]}'>{html.escape(verdict)}</b><br>"
                   f"<span style='font-size:10px'>{html.escape(why)}</span></p>")
    return "".join(out)


def changes_html(changes):
    out = ["<p style='margin:6px 0 3px 0'><b>What Auto-fix changed</b> "
           "<span style='font-size:10px'>(each slider is on the tab named; you can still adjust it)</span></p>"]
    for tab, name, setting, why in changes:
        out.append(f"<p style='margin:1px 0'><b>{html.escape(name)}</b> &rarr; {html.escape(setting)} "
                   f"<span style='font-size:10px'>[{html.escape(tab)} tab]</span><br>"
                   f"<span style='font-size:10px'>{html.escape(why)}</span></p>")
    return "".join(out)


class Bridge(QObject):
    loaded = Signal(object)
    preview_done = Signal(object)
    progress = Signal(float, str)
    log = Signal(str)
    save_done = Signal(object)
    ai_installed = Signal(bool, str)


# ---- playback (Original / Fixed, switchable while playing) ------------------------------------------- #
class Player:
    def __init__(self):
        self.a = self.b = None
        self.mode = "B"
        self.pos = 0
        self.loop = True
        self.stream = None
        self.playing = False
        self.level = 0.0
        self.fs = 44100
        self.ch = 1

    def set_buffers(self, a, b, fs):
        was = self.playing
        if self.stream is not None and (fs != self.fs or b.shape[1] != self.ch):
            self.stop()
            was = False
        self.a, self.b, self.fs, self.ch = a.astype(np.float32), b.astype(np.float32), fs, b.shape[1]
        self.pos = self.pos % max(len(b), 1)
        return was

    def _cb(self, out, frames, ti, status):
        buf = self.a if self.mode == "A" else self.b
        n = len(buf)
        pos = self.pos
        if n == 0:
            out[:] = 0
            raise sd.CallbackStop
        got = buf[pos: pos + frames]
        out[: len(got)] = got
        pos += len(got)
        stop = False
        if len(got) < frames:
            if self.loop:
                rest = frames - len(got)
                out[len(got):] = np.resize(buf, (rest, buf.shape[1]))[:rest]
                pos = rest % n
            else:
                out[len(got):] = 0
                pos, stop = 0, True
        self.pos = pos
        self.level = float(np.abs(out).max())
        if stop:
            self.playing = False
            raise sd.CallbackStop

    def start(self):
        if sd is None or self.b is None:
            return
        self.stop()
        self.stream = sd.OutputStream(samplerate=self.fs, channels=self.ch, dtype="float32", callback=self._cb)
        self.stream.start()
        self.playing = True

    def stop(self):
        self.playing = False
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.level = 0.0


# ---- two small plots ----------------------------------------------------------------------------------- #
def envelope(y, cols=700):
    m = y[:, 0] if y.shape[1] == 1 else to_mono(y)
    n = len(m)
    edges = np.linspace(0, n, min(cols, max(2, n)) + 1).astype(int)[:-1]
    return np.stack([np.minimum.reduceat(m, edges), np.maximum.reduceat(m, edges)], axis=1)


def tonal_curve(y, fs):
    m, _ = active_audio(y, fs, max_seconds=40)
    f, ps = spectrum_db(m, fs)
    grid = np.geomspace(40.0, min(20000.0, 0.45 * fs), 240)
    c = gaussian_filter1d(np.interp(grid, f[1:], ps[1:]), 4.5)
    return grid, c - float(np.mean(c[(grid >= 300) & (grid <= 3000)]))


class WaveView(QWidget):
    seek = Signal(float)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(50)
        self.o = self.f = None
        self.pos = 0.0

    def set_data(self, o, f):
        self.o, self.f = o, f
        self.update()

    def set_pos(self, p):
        if abs(p - self.pos) > 1e-4:
            self.pos = p
            self.update()

    def mousePressEvent(self, e):
        self.seek.emit(float(min(1.0, max(0.0, e.position().x() / max(1, self.width())))))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
        p.fillPath(bg, QColor(255, 255, 255, 120))
        p.setClipPath(bg)
        mid = h / 2.0
        p.setPen(QPen(QColor(11, 60, 93, 60), 1))
        p.drawLine(QPointF(0, mid), QPointF(w, mid))
        if self.o is not None and self.f is not None:
            scale = max(float(np.abs(self.o).max()), float(np.abs(self.f).max()), 1e-6)
            for env, col in ((self.o, QColor(70, 110, 150, 165)), (self.f, QColor(255, 140, 40, 220))):
                n = len(env)
                xs = np.linspace(0, w, n)
                top = [QPointF(x, mid - mx / scale * mid * 0.92) for x, mx in zip(xs, env[:, 1])]
                bot = [QPointF(x, mid - mn / scale * mid * 0.92) for x, mn in zip(xs[::-1], env[::-1, 0])]
                p.setPen(Qt.NoPen)
                p.setBrush(col)
                p.drawPolygon(QPolygonF(top + bot))
        p.setPen(QPen(QColor(NAVY), 2))
        p.drawLine(QPointF(self.pos * w, 0), QPointF(self.pos * w, h))


class SpecView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(64)
        self.d = None

    def set_data(self, d):
        self.d = d
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(0, 0, w, h), 12, 12)
        p.fillPath(bg, QColor(255, 255, 255, 120))
        p.setClipPath(bg)
        font = make_font(9)
        p.setFont(font)

        def label(x, y, text):
            tp = QPainterPath()
            tp.addText(QPointF(x, y), font, text)
            p.strokePath(tp, QPen(QColor(255, 255, 255, 235), 3.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(tp, QColor(NAVY))

        label(8, 13, "Tonal balance (volume matched)")
        if self.d is None:
            return
        grid, co, cf = self.d
        lo_f, hi_f = math.log10(grid[0]), math.log10(grid[-1])

        def X(f):
            return (math.log10(f) - lo_f) / (hi_f - lo_f) * w

        top = max(float(co.max()), float(cf.max())) + 3.0
        span = 42.0

        def Y(v):
            return 22 + (top - v) / span * (h - 30)

        p.setPen(QPen(QColor(11, 60, 93, 50), 1))
        for f0, txt in ((100, "100"), (1000, "1k"), (10000, "10k")):
            if grid[0] < f0 < grid[-1]:
                p.drawLine(QPointF(X(f0), 20), QPointF(X(f0), h - 2))
                label(X(f0) + 3, h - 4, txt + " Hz" if f0 == 100 else txt)
        for c, col, wd in ((co, QColor(70, 110, 150, 210), 2.0), (cf, QColor(255, 130, 30, 240), 2.4)):
            path = QPainterPath()
            for i, (f0, v) in enumerate(zip(grid, c)):
                pt = QPointF(X(f0), min(max(Y(v), 18), h - 2))
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            p.setPen(QPen(col, wd))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)


# ---- the window ------------------------------------------------------------------------------------------- #
FMT_PCT = lambda v: "Off" if v == 0 else f"{v:.0f}%"                    # noqa: E731
FMT_DB = lambda v: f"{v:+.1f} dB"                                       # noqa: E731


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.solid = "--solid" in sys.argv
        self.frameless = not (self.solid or "--framed" in sys.argv)
        if self.frameless:
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinimizeButtonHint
                                | Qt.WindowCloseButtonHint)
        if not self.solid:
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(960, 460)
        self.setAcceptDrops(True)
        self.settings = QSettings("SunnyRecorder", "SoundFixer")
        self.bridge = Bridge()
        self.bridge.loaded.connect(self.on_loaded)
        self.bridge.preview_done.connect(self.on_preview)
        self.bridge.progress.connect(self.on_progress)
        self.bridge.log.connect(self.report_line)
        self.bridge.save_done.connect(self.on_saved)
        self.bridge.ai_installed.connect(self.on_ai_installed)

        self.x = None
        self.fs = 44100
        self.path = None
        self.analysis = None
        self.gen = 0
        self.ai_cache_prev, self.ai_cache_full = {}, {}
        self.out_dir = None
        self.out_custom = False
        self.saving = False
        self.cancel = False
        self.orig_ex = self.fix_ex = None
        self.orig_gain = 1.0
        self.player = Player()
        self.busy_load = False

        self.sky = SkyWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.sky)
        sky_lay = QVBoxLayout(self.sky)
        sky_lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        content.setObjectName("content")
        scroll.setWidget(content)
        sky_lay.addWidget(scroll)
        root = QVBoxLayout(content)
        root.setContentsMargins(26, 8, 26, 36)
        root.setSpacing(6)

        hdr = DragCard()
        hl = QVBoxLayout(hdr)
        hl.setContentsMargins(18, 6, 18, 6)
        hl.setSpacing(0)
        trow = QHBoxLayout()
        trow.setSpacing(8)
        if self.frameless:
            for colour, tip, slot in (("#FF5F57", "Close", self.close), ("#FEBC2E", "Minimize", self.showMinimized)):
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
        sub = QLabel("Clearer voices, better tone, the right volume")
        sub.setFont(make_font(12))
        hl.addLayout(trow)
        hl.addWidget(sub)
        hrow = QHBoxLayout()
        hrow.addWidget(hdr)
        hrow.addStretch(1)
        root.addLayout(hrow)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.setSpacing(8)
        right.setSpacing(8)
        cols.addLayout(left, 47)
        cols.addLayout(right, 53)
        root.addLayout(cols, 1)

        def heading(n, text):
            lab_ = QLabel(f"<span style='color:#FF7A2F'>{n}</span>&nbsp;&nbsp;{text}")
            lab_.setFont(make_font(14, QFont.Bold))
            return lab_

        def soft(text, tip=""):
            b = QPushButton(text)
            b.setProperty("class", "soft")
            b.setToolTip(tip)
            return b

        # ---- 1  open ---------------------------------------------------------------------------------------
        c1 = card()
        l1 = QVBoxLayout(c1)
        l1.setSpacing(5)
        l1.addWidget(heading(1, "Open a sound file"))
        r1 = QHBoxLayout()
        self.btn_open = soft("Open file...", "Or drag a sound file onto this window")
        self.btn_auto = soft("Auto-fix", "Listen to the file and set everything for you")
        self.btn_auto.setEnabled(False)
        self.combo_preset = QComboBox()
        self.combo_preset.addItems(list(PRESETS))
        self.combo_preset.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_preset.setMinimumContentsLength(12)
        r1.addWidget(self.btn_open)
        r1.addWidget(self.btn_auto)
        r1.addStretch(1)
        l1.addLayout(r1)
        r1b = QHBoxLayout()
        lab_pre = QLabel("Preset")
        lab_pre.setFont(make_font(12, QFont.DemiBold))
        r1b.addWidget(lab_pre)
        r1b.addWidget(self.combo_preset, 1)
        l1.addLayout(r1b)
        self.lbl_file = QLabel("Drop a recording here, or press Open file")
        self.lbl_file.setWordWrap(True)
        self.lbl_file.setFont(make_font(12, QFont.Bold))
        self.lbl_info = QLabel("")
        self.lbl_info.setFont(make_font(11))
        self.lbl_info.setWordWrap(True)
        l1.addWidget(self.lbl_file)
        l1.addWidget(self.lbl_info)
        left.addWidget(c1)

        # ---- 2  shape ---------------------------------------------------------------------------------------
        c2 = card()
        l2 = QVBoxLayout(c2)
        l2.setSpacing(4)
        l2.addWidget(heading(2, "Shape the sound"))
        self.tabs = QTabWidget()
        l2.addWidget(self.tabs)
        self.rows, self.checks = {}, {}

        def page(name):
            pg = QWidget()
            g = QGridLayout(pg)
            g.setContentsMargins(2, 6, 2, 2)
            g.setVerticalSpacing(5)
            g.setColumnStretch(1, 1)
            self.tabs.addTab(pg, name)
            return g

        def add_slider(g, r, key, text, lo, hi, scale, fmt, tip):
            lab_ = QLabel(text)
            lab_.setFont(make_font(12))
            lab_.setToolTip(tip)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setToolTip(tip)
            val = QLabel("")
            val.setMinimumWidth(66)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setFont(make_font(11, QFont.DemiBold))
            g.addWidget(lab_, r, 0)
            g.addWidget(sl, r, 1)
            g.addWidget(val, r, 2)
            self.rows[key] = (sl, val, scale, fmt)
            sl.valueChanged.connect(lambda _v, k=key: self.param_changed(k))

        def add_check(g, r, key, text, tip):
            cb = QCheckBox(text)
            cb.setToolTip(tip)
            g.addWidget(cb, r, 0, 1, 3)
            self.checks[key] = cb
            cb.toggled.connect(lambda _v, k=key: self.param_changed(k))

        g = page("Clean-up")
        add_slider(g, 0, "rumble", "Rumble cut", 0, 30, 5, lambda v: "Off" if v == 0 else f"{v:.0f} Hz",
                   "Removes low thumps, desk bumps and mains hum below this pitch.")
        add_check(g, 1, "ai_on", "Noise cleanup  (AI when installed)",
                  "Removes hiss, fans, room noise and hum. Uses a neural network that runs on this computer.")
        add_slider(g, 2, "ai_amount", "Cleanup strength", 0, 100, 1, FMT_PCT,
                   "How much of the cleaned sound to use. Lower keeps more of the room atmosphere.")
        self.lbl_ai = QLabel("")
        self.lbl_ai.setFont(make_font(10))
        self.lbl_ai.setWordWrap(True)
        g.addWidget(self.lbl_ai, 3, 0, 1, 2)
        self.btn_ai = soft("Install AI engine", "Downloads a small package (deepfilternet-rs) with the model included")
        g.addWidget(self.btn_ai, 3, 2)
        add_check(g, 4, "mono", "Make it mono (one channel)", "Best for a single voice. Halves the file size too.")

        g = page("Voice")
        add_slider(g, 0, "clarity", "Clarity", 0, 100, 1, FMT_PCT,
                   "Lifts the consonants that carry meaning and trims the muddy low-mids.")
        add_slider(g, 1, "deess", "De-esser amount", 0, 100, 1, FMT_PCT,
                   "Turns down harsh 's' and 'sh' sounds, and only while they stick out.")
        add_slider(g, 2, "deess_hz", "De-esser pitch", 40, 100, 100, lambda v: f"{v / 1000:.1f} kHz",
                   "Where the harsh 's' sounds live. Auto-fix measures this for you.")
        add_slider(g, 3, "squawk", "Squawk suppression", 0, 100, 1, FMT_PCT,
                   "Finds honky, ringing or squawky resonances in the voice and gently notches them out.")

        g = page("Tone && EQ")
        add_slider(g, 0, "tone", "Tone (warm - bright)", -100, 100, 1, lambda v: f"{v:+.0f}",
                   "One knob: left is warmer and rounder, right is brighter and crisper.")
        for r, (key, text, tip) in enumerate((
                ("eq_100", "Bass  100 Hz", "Low shelf: weight and thump."),
                ("eq_300", "Warmth  300 Hz", "Body of the voice. Cut a little if it sounds boxy."),
                ("eq_1k", "Honk  1 kHz", "Nasal, telephone quality lives here."),
                ("eq_3k", "Presence  3 kHz", "Clarity and attack. Boost for intelligibility."),
                ("eq_8k", "Air  8 kHz", "High shelf: sparkle and openness.")), start=1):
            add_slider(g, r, key, text, -24, 24, 0.5, FMT_DB, tip)

        g = page("Level")
        add_slider(g, 0, "autolevel", "Volume evener", 0, 100, 1, FMT_PCT,
                   "Slowly rides the volume so quiet parts come up and loud parts settle. Never lifts silence.")
        add_slider(g, 1, "compress", "Compressor", 0, 100, 1, FMT_PCT,
                   "Gently squeezes the loudest syllables so the voice sits evenly.")
        add_check(g, 2, "normalize", "Bring the volume to this level", "Sets the overall loudness to the target below.")
        add_slider(g, 3, "target", "Target loudness", -30, -9, 1, lambda v: f"{v:.0f} LUFS",
                   "-16: podcasts and video. -14: streaming music. -19: quiet mono voice. -23: broadcast.")
        add_slider(g, 4, "ceiling", "Peak ceiling", -60, -1, 0.1, lambda v: f"{v:.1f} dB",
                   "Nothing will ever go above this level (true peak), so it can't clip.")
        left.addWidget(c2)

        cr = card()
        lr = QVBoxLayout(cr)
        lr.setContentsMargins(12, 6, 12, 6)
        lr.setSpacing(2)
        lab_r = QLabel("Auto-fix report: what I measured in your file and what I changed")
        lab_r.setFont(make_font(12, QFont.Bold))
        lab_r.setWordWrap(True)
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setFont(make_font(11))
        self.report.setMinimumHeight(96)
        self.report.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        lr.addWidget(lab_r)
        lr.addWidget(self.report, 1)
        left.addWidget(cr, 1)
        self.rep_about, self.rep_changes, self.rep_log = INTRO_HTML, "", []

        # ---- 3  listen --------------------------------------------------------------------------------------
        c3 = card()
        l3 = QVBoxLayout(c3)
        l3.setSpacing(4)
        l3.addWidget(heading(3, "Listen and compare"))
        self.wave = WaveView()
        self.spec = SpecView()
        l3.addWidget(self.wave)
        l3.addWidget(self.spec)
        ex = QHBoxLayout()
        lab_p = QLabel("Preview")
        lab_p.setFont(make_font(12))
        self.combo_len = QComboBox()
        for txt, sec in (("15 seconds", 15), ("30 seconds", 30), ("Whole file", 0)):
            self.combo_len.addItem(txt, sec)
        self.combo_len.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_len.setMinimumContentsLength(9)
        self.sld_start = QSlider(Qt.Horizontal)
        self.sld_start.setToolTip("Which part of the file to preview")
        self.lbl_start = QLabel("from 0:00")
        self.lbl_start.setFont(make_font(11))
        self.lbl_start.setMinimumWidth(70)
        ex.addWidget(lab_p)
        ex.addWidget(self.combo_len)
        ex.addWidget(self.sld_start, 1)
        ex.addWidget(self.lbl_start)
        l3.addLayout(ex)
        tr = QHBoxLayout()
        self.btn_play = soft("Play")
        self.btn_play.setEnabled(sd is not None)
        self.btn_a = QPushButton("Original")
        self.btn_b = QPushButton("Fixed")
        for b_ in (self.btn_a, self.btn_b):
            b_.setProperty("class", "ab")
            b_.setCheckable(True)
            b_.setCursor(Qt.PointingHandCursor)
        self.btn_b.setChecked(True)
        self.chk_match = QCheckBox("Match volume")
        self.chk_match.setChecked(True)
        self.chk_match.setToolTip("Plays the original as loud as the fixed version, so you hear the quality, not the volume.")
        self.chk_loop = QCheckBox("Loop")
        self.chk_loop.setChecked(True)
        for w_ in (self.btn_play, self.btn_a, self.btn_b):
            tr.addWidget(w_)
        tr.addStretch(1)
        l3.addLayout(tr)
        tr2 = QHBoxLayout()
        tr2.addWidget(self.chk_match)
        tr2.addSpacing(10)
        tr2.addWidget(self.chk_loop)
        tr2.addStretch(1)
        l3.addLayout(tr2)
        self.lbl_levels = QLabel("")
        self.lbl_levels.setWordWrap(True)
        self.lbl_levels.setFont(make_font(11, QFont.DemiBold))
        l3.addWidget(self.lbl_levels)
        right.addWidget(c3)

        # ---- 4  save -----------------------------------------------------------------------------------------
        c4 = card()
        l4 = QVBoxLayout(c4)
        l4.setSpacing(5)
        l4.addWidget(heading(4, "Save the fixed file"))
        self.lbl_dir = QLabel("")
        self.lbl_dir.setWordWrap(True)
        self.lbl_dir.setFont(make_font(12))
        l4.addWidget(self.lbl_dir)
        rd = QHBoxLayout()
        self.btn_dir = soft("Change folder...")
        self.btn_open_dir = soft("Open folder")
        self.edit_tag = QLineEdit(self.settings.value("tag", "fixed", type=str))
        self.edit_tag.setMaxLength(30)
        self.edit_tag.setPlaceholderText("name ending, e.g. fixed")
        self.edit_tag.setToolTip("Added to the original name:  interview.wav  becomes  interview_fixed.wav")
        rd.addWidget(self.btn_dir)
        rd.addWidget(self.btn_open_dir)
        rd.addStretch(1)
        l4.addLayout(rd)
        rf = QHBoxLayout()
        note = QLabel("Also make:")
        note.setFont(make_font(12, QFont.DemiBold))
        self.chk_flac = QCheckBox("FLAC")
        self.chk_alac = QCheckBox("Apple Lossless")
        self.chk_mp3 = QCheckBox("MP3 320k")
        self.chk_flac.setChecked(self.settings.value("flac", True, type=bool))
        self.chk_alac.setChecked(self.settings.value("alac", False, type=bool))
        self.chk_mp3.setChecked(self.settings.value("mp3", False, type=bool))
        if not (IS_MAC and shutil.which("afconvert")):
            self.chk_alac.setChecked(False)
            self.chk_alac.setEnabled(False)
        self.combo_bits = QComboBox()
        self.combo_bits.addItem("24-bit WAV", 24)
        self.combo_bits.addItem("16-bit WAV", 16)
        rn = QHBoxLayout()
        lab_n = QLabel("Name ending")
        lab_n.setFont(make_font(12, QFont.DemiBold))
        rn.addWidget(lab_n)
        rn.addWidget(self.edit_tag, 1)
        rn.addWidget(self.combo_bits)
        l4.addLayout(rn)
        rf.addWidget(note)
        for w_ in (self.chk_flac, self.chk_alac, self.chk_mp3):
            rf.addWidget(w_)
        rf.addStretch(1)
        l4.addLayout(rf)
        self.btn_save = QPushButton("Fix and save")
        self.btn_save.setMinimumHeight(40)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setStyleSheet(REC_IDLE.replace("32px", "23px").replace("21px", "18px"))
        self.btn_save.setEnabled(False)
        l4.addWidget(self.btn_save)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        l4.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setFont(make_font(11, QFont.DemiBold))
        l4.addWidget(self.status)
        right.addWidget(c4)
        right.addStretch(1)

        cg = card()
        lg = QHBoxLayout(cg)
        lg.setContentsMargins(14, 6, 14, 6)
        lab_g = QLabel("See-through")
        lab_g.setFont(make_font(12, QFont.DemiBold))
        self.sld_glass = QSlider(Qt.Horizontal)
        self.sld_glass.setRange(0, 98)
        self.sld_glass.setValue(50)          # always starts half see-through
        self.lbl_glass = QLabel("")
        self.lbl_glass.setMinimumWidth(40)
        lg.addWidget(lab_g)
        lg.addWidget(self.sld_glass, 1)
        lg.addWidget(self.lbl_glass)
        cg.setFixedWidth(250)
        hrow.addWidget(cg)
        hrow.addSpacing(130)
        self.sld_glass.valueChanged.connect(self.apply_glass)
        if self.solid:
            self.sld_glass.setEnabled(False)

        # ---- wiring -------------------------------------------------------------------------------------------
        self.sky.translucent = not self.solid
        self.sky.grip_visible = self.frameless
        self.apply_glass(self.sld_glass.value())
        self.set_params(PRESETS[self.combo_preset.currentText()])
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.run_preview)
        self.btn_open.clicked.connect(self.choose_file)
        self.btn_auto.clicked.connect(self.auto_fix)
        self.combo_preset.activated.connect(lambda _i: self.apply_preset())
        self.btn_ai.clicked.connect(self.install_ai)
        self.combo_len.currentIndexChanged.connect(self.length_changed)
        self.sld_start.valueChanged.connect(self.start_changed)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_a.clicked.connect(lambda: self.set_mode("A"))
        self.btn_b.clicked.connect(lambda: self.set_mode("B"))
        self.chk_match.toggled.connect(self.rebuild_player)
        self.chk_loop.toggled.connect(lambda v: setattr(self.player, "loop", v))
        self.wave.seek.connect(self.seek_to)
        self.btn_dir.clicked.connect(self.choose_dir)
        self.btn_open_dir.clicked.connect(self.open_folder)
        self.btn_save.clicked.connect(self.save_clicked)
        for c_ in (self.chk_flac, self.chk_alac, self.chk_mp3):
            c_.toggled.connect(self.save_prefs)
        self.edit_tag.textChanged.connect(self.save_prefs)

        for b in self.findChildren(QPushButton):
            if b.property("class") == "soft":
                b.setCursor(Qt.PointingHandCursor)
                b.setMinimumHeight(32)
                b.style().unpolish(b)
                b.style().polish(b)
        for w_ in self.findChildren(QCheckBox):          # slack so the last letter is never clipped
            w_.ensurePolished()
            w_.setMinimumWidth(w_.sizeHint().width() + 14)
        for w_ in self.findChildren(QLabel):
            if not w_.wordWrap():
                w_.ensurePolished()
                w_.setMinimumWidth(max(w_.minimumWidth(), w_.sizeHint().width() + 8))
        if not self.solid:
            for w_ in self.findChildren(QLabel) + self.findChildren(QCheckBox):
                w_.setGraphicsEffect(Halo(w_))
        self.grip = QSizeGrip(self)
        self.grip.setFixedSize(22, 22)
        self.grip.setVisible(self.frameless)
        self.grip.raise_()
        self.refresh_ai_label()
        self.refresh_dir_label()
        self.render_report()
        if sd is None:
            self.status.setText(f"Playback unavailable: {SD_ERROR}. Fixing and saving still work.")
        else:
            self.status.setText("Open a sound file to begin.")
        self.ticker = QTimer(self)
        self.ticker.timeout.connect(self.tick)
        self.ticker.start(33)

    # ---- window chrome ------------------------------------------------------------------------------------
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if hasattr(self, "grip"):
            self.grip.move(self.width() - 22, self.height() - 22)
            self.grip.raise_()

    def apply_glass(self, v):
        g = 0.0 if self.solid else v / 100.0
        self.sky.glass = g
        self.lbl_glass.setText(f"{v}%")
        self.setStyleSheet(make_style(g) + EXTRA_STYLE)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.open_path(urls[0].toLocalFile())

    def closeEvent(self, ev):
        self.cancel = True
        self.player.stop()
        ev.accept()

    # ---- parameters ----------------------------------------------------------------------------------------
    def get_P(self):
        P = dict(DEFAULTS)
        for k, (sl, _val, scale, _fmt) in self.rows.items():
            P[k] = sl.value() * scale
        for k, cb in self.checks.items():
            P[k] = cb.isChecked()
        P["deess_hz"] = float(P["deess_hz"])
        return P

    def set_params(self, P):
        for k, (sl, val, scale, fmt) in self.rows.items():
            sl.blockSignals(True)
            sl.setValue(int(round(P[k] / scale)))
            sl.blockSignals(False)
            val.setText(fmt(sl.value() * scale))
        for k, cb in self.checks.items():
            cb.blockSignals(True)
            cb.setChecked(bool(P[k]))
            cb.blockSignals(False)

    def param_changed(self, key):
        if key in self.rows:
            sl, val, scale, fmt = self.rows[key]
            val.setText(fmt(sl.value() * scale))
        self.schedule_preview()

    def apply_preset(self):
        name = self.combo_preset.currentText()
        self.set_params(PRESETS[name])
        self.rep_changes = (f"<p style='margin:6px 0 0 0'><b>Preset applied:</b> {html.escape(name)}. "
                            "All sliders were set to that preset's values.</p>")
        self.render_report()
        self.schedule_preview(50)

    def auto_fix(self):
        if self.analysis is None:
            return
        P, changes = suggest(self.analysis, ai_engine_available())
        self.set_params(P)
        self.rep_changes = changes_html(changes)
        self.render_report()
        self.schedule_preview(50)

    # ---- opening a file ---------------------------------------------------------------------------------------
    def choose_file(self):
        start = str(self.path.parent) if self.path else str(Path.home())
        p, _ = QFileDialog.getOpenFileName(self, "Open a sound file", start,
                                           "Sound files (*.wav *.flac *.mp3 *.m4a *.aiff *.aif *.ogg *.caf *.aac);;All files (*)")
        if p:
            self.open_path(p)

    def open_path(self, p):
        if self.busy_load or self.saving:
            return
        self.busy_load = True
        self.player.stop()
        self.status.setText("Reading and measuring the file...")
        self.lbl_file.setText(Path(p).name)

        def work():
            try:
                x, fs = load_audio(p)
                a = analyze(x, fs)
                self.bridge.loaded.emit(dict(ok=True, path=Path(p), x=x, fs=fs, a=a))
            except Exception as exc:
                self.bridge.loaded.emit(dict(ok=False, err=str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def on_loaded(self, r):
        self.busy_load = False
        if not r["ok"]:
            self.status.setText(f"Could not open that file: {r['err']}")
            return
        self.x, self.fs, self.path, self.analysis = r["x"], r["fs"], r["path"], r["a"]
        self.ai_cache_prev.clear()
        self.ai_cache_full.clear()
        a = self.analysis
        self.lbl_file.setText(tilde(self.path))
        self.lbl_info.setText(f"{fmt_time(a['seconds'])}  -  {a['fs'] / 1000:g} kHz  -  "
                              f"{'stereo' if a['channels'] > 1 else 'mono'}  -  {a['lufs']:.1f} LUFS  -  "
                              f"peak {a['peak_db']:.1f} dBFS")
        if not self.out_custom:
            self.out_dir = self.path.parent
        self.refresh_dir_label()
        self.btn_auto.setEnabled(True)
        self.btn_save.setEnabled(True)
        self.rep_about = about_html(a)
        self.rep_changes = ("<p style='margin:6px 0 0 0'>Press <b>Auto-fix</b> and I will set every slider for you "
                            "and list what I changed and why. Or pick a preset and adjust the sliders yourself.</p>")
        self.rep_log = []
        self.render_report()
        self.length_changed()

    # ---- preview excerpt ------------------------------------------------------------------------------------------
    def excerpt_len(self):
        sec = self.combo_len.currentData()
        return len(self.x) if not sec else min(len(self.x), int(sec * self.fs))

    def length_changed(self):
        if self.x is None:
            return
        n, L = len(self.x), self.excerpt_len()
        best = 0
        if L < n:
            st = level_stats(self.x, self.fs)
            score = np.clip(st["lvl"] - st["floor"], 0, None)
            k = max(1, int(L / (0.1 * self.fs)))
            cs = np.concatenate([[0.0], np.cumsum(score)])
            if len(cs) > k:
                best = int(st["starts"][int(np.argmax(cs[k:] - cs[:-k]))])
                best = max(0, min(best, n - L))
        self.sld_start.blockSignals(True)
        self.sld_start.setRange(0, max(0, int((n - L) / self.fs * 10)))
        self.sld_start.setValue(int(best / self.fs * 10))
        self.sld_start.setEnabled(L < n)
        self.sld_start.blockSignals(False)
        self.start_changed(None, run=False)
        self.schedule_preview(50)

    def start_changed(self, _v, run=True):
        s = self.sld_start.value() / 10.0
        self.lbl_start.setText(f"from {int(s // 60)}:{int(s % 60):02d}")
        if run:
            self.schedule_preview()

    def excerpt(self):
        i0 = int(self.sld_start.value() / 10.0 * self.fs)
        L = self.excerpt_len()
        i0 = max(0, min(i0, len(self.x) - L))
        return i0, i0 + L

    def schedule_preview(self, delay=350):
        if self.x is not None and not self.saving:
            self.preview_timer.start(delay)

    def run_preview(self):
        if self.x is None:
            return
        self.gen += 1
        gen, P = self.gen, self.get_P()
        i0, i1 = self.excerpt()
        seg = self.x[i0:i1]
        fs = self.fs
        self.status.setText("Processing the preview...")

        def work():
            notes = []
            try:
                y = process(seg, fs, P, ai_cache=self.ai_cache_prev, notes=notes, cancelled=lambda: gen != self.gen)
            except RuntimeError:
                return
            except Exception as exc:
                self.bridge.preview_done.emit(dict(gen=gen, err=str(exc)))
                return
            self.bridge.preview_done.emit(dict(gen=gen, y=y, seg=seg, notes=notes))
        threading.Thread(target=work, daemon=True).start()

    def on_preview(self, r):
        if r["gen"] != self.gen:
            return
        if "err" in r:
            self.status.setText(f"Something went wrong: {r['err']}")
            return
        y, seg = r["y"], r["seg"]
        if seg.shape[1] != y.shape[1]:
            seg = to_mono(seg)[:, None]
        self.orig_ex, self.fix_ex = seg, y
        lo, lf = lufs(seg, self.fs), lufs(y, self.fs)
        peak_o = float(np.abs(seg).max()) + 1e-9
        g = lin(float(np.clip(lf - lo, -30, 40))) if np.isfinite(lo) and np.isfinite(lf) else 1.0
        self.orig_gain = min(g, 0.98 / peak_o)
        self.lbl_levels.setText(f"Original {lo:.1f} LUFS   ->   Fixed {lf:.1f} LUFS   |   "
                                f"true peak {true_peak_db(y, self.fs):.1f} dBTP")
        self.wave.set_data(envelope(seg), envelope(y))
        try:
            g1, c1 = tonal_curve(seg, self.fs)
            _g2, c2 = tonal_curve(y, self.fs)
            self.spec.set_data((g1, c1, c2))
        except Exception:
            self.spec.set_data(None)
        self.rebuild_player()
        msg = "Preview ready."
        if r["notes"]:
            msg += "  " + "  ".join(r["notes"])
        self.status.setText(msg)

    # ---- playback ---------------------------------------------------------------------------------------------------
    def rebuild_player(self, *_):
        if self.fix_ex is None:
            return
        a = self.orig_ex * (self.orig_gain if self.chk_match.isChecked() else 1.0)
        self.player.loop = self.chk_loop.isChecked()
        self.player.set_buffers(np.clip(a, -1, 1), self.fix_ex, self.fs)

    def set_mode(self, m):
        self.player.mode = m
        self.btn_a.setChecked(m == "A")
        self.btn_b.setChecked(m == "B")

    def toggle_play(self):
        if self.fix_ex is None or sd is None:
            return
        if self.player.playing:
            self.player.stop()
        else:
            try:
                self.player.start()
            except Exception as exc:
                self.status.setText(f"Playback failed: {exc}")

    def seek_to(self, frac):
        if self.fix_ex is not None:
            self.player.pos = int(frac * (len(self.fix_ex) - 1))

    def tick(self):
        pl = self.player
        if pl.playing and pl.b is not None:
            self.wave.set_pos(pl.pos / max(1, len(pl.b)))
        self.btn_play.setText("Stop" if pl.playing else "Play")
        self.sky.level = max(min(1.0, pl.level * 2.5), self.sky.level * 0.9)

    # ---- folders -------------------------------------------------------------------------------------------------------
    def refresh_dir_label(self):
        d = self.out_dir
        if d is None:
            self.lbl_dir.setText("<span style='font-size:13px'>Saved next to the original file "
                                 "(or choose another folder)</span>")
            return
        self.lbl_dir.setText(f"<span style='font-size:14px;font-weight:700'>{html.escape(tilde(d))}</span><br>"
                             f"<span style='font-size:11px'>{'Folder you chose' if self.out_custom else 'Same folder as the original'}</span>")
        self.lbl_dir.setToolTip(str(d))

    def choose_dir(self):
        start = str(self.out_dir if self.out_dir else Path.home())
        d = QFileDialog.getExistingDirectory(self, "Choose where fixed files are saved", start)
        if d:
            self.out_dir, self.out_custom = Path(d), True
            self.refresh_dir_label()

    def open_folder(self):
        if self.out_dir is None:
            return
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if IS_MAC:
            subprocess.run(["open", str(self.out_dir)])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.out_dir)))

    def save_prefs(self):
        self.settings.setValue("flac", self.chk_flac.isChecked())
        self.settings.setValue("alac", self.chk_alac.isChecked())
        self.settings.setValue("mp3", self.chk_mp3.isChecked())
        self.settings.setValue("tag", self.edit_tag.text())

    # ---- saving --------------------------------------------------------------------------------------------------------------
    def render_report(self):
        parts = [self.rep_about, self.rep_changes]
        if self.rep_log:
            parts.append("<p style='margin:6px 0 2px 0'><b>Progress</b></p>" +
                         "".join(f"<div>{html.escape(t)}</div>" for t in self.rep_log))
        self.report.setHtml("".join(parts))
        bar = self.report.verticalScrollBar()
        bar.setValue(bar.maximum() if self.rep_log else 0)

    def report_line(self, text):
        self.rep_log.append(text)
        self.render_report()

    def on_progress(self, f, text):
        self.progress.setValue(int(f * 1000))
        self.status.setText(text)

    def save_clicked(self):
        if self.saving:
            self.cancel = True
            self.btn_save.setText("Cancelling...")
            return
        if self.x is None:
            return
        self.preview_timer.stop()
        self.gen += 1                       # drop any preview still running
        self.player.stop()
        P, fs, x = self.get_P(), self.fs, self.x
        fmts = [k for k, c in (("flac", self.chk_flac), ("alac", self.chk_alac), ("mp3", self.chk_mp3)) if c.isChecked()]
        bits = self.combo_bits.currentData()
        tag = safe_name(self.edit_tag.text()) or "fixed"
        out_dir = self.out_dir or self.path.parent
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.status.setText(f"Could not use that folder: {exc}")
            return
        stem, _ = free_stems(out_dir, f"{safe_name(self.path.stem) or 'sound'}_{tag}", "")
        master = out_dir / f"{stem}.wav"
        self.saving, self.cancel = True, False
        self.btn_save.setText("Cancel")
        self.rep_log = [f"Fixing {self.path.name} ..."]
        self.render_report()
        self.progress.setValue(0)

        def prog(f, text):
            if self.cancel:
                raise RuntimeError("cancelled")
            self.bridge.progress.emit(f, text)

        def work():
            try:
                notes = []
                y = process(x, fs, P, ai_cache=self.ai_cache_full, progress=prog,
                            cancelled=lambda: self.cancel, notes=notes)
                self.bridge.progress.emit(0.96, "Writing the files")
                save_wav(y, fs, master, bits)
                for n_ in notes:
                    self.bridge.log.emit(n_)
                made = convert_all(master, fmts, self.bridge.log.emit)
                self.bridge.save_done.emit(dict(ok=True, made=made, lu=lufs(y, fs), tp=true_peak_db(y, fs)))
            except RuntimeError:
                self.bridge.save_done.emit(dict(ok=False, err="Cancelled."))
            except Exception as exc:
                self.bridge.save_done.emit(dict(ok=False, err=str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def on_saved(self, r):
        self.saving = False
        self.btn_save.setText("Fix and save")
        self.progress.setValue(1000 if r["ok"] else 0)
        if not r["ok"]:
            self.status.setText(r["err"])
            self.report_line(r["err"])
            return
        made = [p for p in r["made"] if Path(p).exists()]
        kinds = ", ".join(Path(p).suffix.lstrip(".").upper() for p in made)
        self.report_line(f"SAVED in {made[0].parent}  (press Open folder to see them)")
        for p in made:
            self.report_line(f"   {Path(p).name}")
        self.status.setText(f"Saved {len(made)} file{'s' if len(made) != 1 else ''} ({kinds}) in "
                            f"{tilde(made[0].parent)}  -  {r['lu']:.1f} LUFS, {r['tp']:.1f} dBTP")
        self.refresh_dir_label()

    # ---- the optional AI engine -------------------------------------------------------------------------------------------------
    def refresh_ai_label(self):
        ok = ai_engine_available()
        self.lbl_ai.setText("AI engine ready (DeepFilterNet, runs on this computer)." if ok else
                            "AI engine not installed - the built-in cleaner is used until you install it.")
        self.btn_ai.setVisible(not ok and not FROZEN)

    def install_ai(self):
        if FROZEN:      # a packaged app cannot pip-install into itself
            self.status.setText("The AI engine can be added when running the script version "
                                "(pip install deepfilternet-rs). The built-in cleaner works here.")
            return
        self.btn_ai.setEnabled(False)
        self.status.setText("Installing the AI engine (a small download, needs internet once)...")

        def work():
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", "deepfilternet-rs"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                importlib.invalidate_caches()
                ok = ai_engine_available()
                self.bridge.ai_installed.emit(ok, "" if ok else "Installed, but it could not be loaded.")
            except Exception as exc:
                self.bridge.ai_installed.emit(False, f"Install failed: {exc}")
        threading.Thread(target=work, daemon=True).start()

    def on_ai_installed(self, ok, msg):
        self.btn_ai.setEnabled(True)
        self.refresh_ai_label()
        self.status.setText("AI engine installed." if ok else msg)
        if ok:
            self.ai_cache_prev.clear()
            self.schedule_preview(50)

    def report_glass(self):
        try:
            fmt = self.windowHandle().format()
            self.report_line(f"Glass window: {'frameless' if self.frameless else 'framed'}, alpha channel "
                             f"{'yes' if fmt.alphaBufferSize() > 0 else 'NO'}")
        except Exception:
            pass


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    win = Window()
    avail = QGuiApplication.primaryScreen().availableGeometry()      # excludes menu bar and Dock
    w = max(960, min(1060, avail.width() - 40))
    h = max(460, min(770, avail.height() - (40 if win.frameless else 70)))
    win.resize(w, h)
    win.move(avail.x() + (avail.width() - w) // 2, avail.y() + 16)
    win.show()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        win.open_path(args[0])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
