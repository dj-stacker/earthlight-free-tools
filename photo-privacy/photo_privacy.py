#!/usr/bin/env python3
"""Photo Privacy 1.0.0: take hidden information out of photos, videos and voice recordings, without re-compressing them.

Photos and recordings often carry more than the picture or sound: GPS location, camera make, model and serial
numbers, dates and times, software names, embedded thumbnails (which can show the uncropped original), XMP and IPTC
records, comments, the hidden extra pictures in iPhone portrait files, and the location tags and data tracks in videos
and voice memos. Photo Privacy removes all of that. What stays: the picture or sound itself, byte for byte where the
format allows; the rotation flag (so a photo isn't shown sideways); the colour profile (so colours don't shift); and,
only when asked (--keep-rights), the author and copyright notice. Originals are never changed unless --in-place is given.

JPEG, PNG, WebP and GIF are rewritten losslessly here; TIFF is re-saved losslessly with Pillow; HEIC, HEIF and AVIF
become JPEG with macOS's sips (or keep their format with exiftool, if installed); video and audio go through ffmpeg
with stream copy (nothing re-encoded).

Free software from EarthLight (https://earthlight.ca), by Earthlight Media Productions. MIT licence: see LICENSE.

Requirements: Python 3.8 or newer and Pillow (pip install Pillow). Optional: ffmpeg and ffprobe for video and audio;
macOS sips or exiftool for HEIC, HEIF and AVIF.

How to run:
    python3 photo_privacy.py photo.jpg                 # writes photo_clean.jpg next to it
    python3 photo_privacy.py Pictures/ --out Cleaned/  # cleans every supported file in a folder
    python3 photo_privacy.py photo.jpg --dry-run       # only reports what it would remove
    python3 photo_privacy.py --help
"""
from __future__ import annotations

import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

VERSION = "1.0.0"

IMAGE_EXTS = {".jpg": "jpeg", ".jpeg": "jpeg", ".jpe": "jpeg", ".jfif": "jpeg", ".png": "png", ".webp": "webp", ".gif": "gif",
              ".tif": "tiff", ".tiff": "tiff", ".heic": "heic", ".heif": "heic", ".avif": "heic"}
MEDIA_EXTS = {".mp4", ".m4v", ".mov", ".3gp", ".m4a", ".mkv", ".webm", ".mka", ".aac", ".mp3", ".wav", ".ogg", ".opus", ".flac"}


@dataclass
class Result:
    data: bytes = b""
    name: str = ""
    changed: bool = False
    found: List[str] = field(default_factory=list)
    note: str = ""


def kind_of(name: str) -> Optional[str]:
    ext = Path(name).suffix.lower()
    return IMAGE_EXTS.get(ext) or ("media" if ext in MEDIA_EXTS else None)


def tool(name: str) -> Optional[str]:
    for p in (shutil.which(name), f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"):
        if p and os.path.exists(p):
            return p
    return None


# ------------------------------------------------------------------ EXIF: what's in it, and a minimal one to keep
def exif_facts(raw: bytes) -> Tuple[List[str], dict]:
    """raw is the EXIF block after 'Exif\\0\\0'. Returns (what it reveals, the few things worth keeping)."""
    found, keep = [], {}
    try:
        from PIL import Image
        ex = Image.Exif()
        ex.load(b"Exif\x00\x00" + raw)
        if ex.get_ifd(0x8825):
            found.append("GPS location")
        if ex.get(0x010F) or ex.get(0x0110):
            found.append("camera make and model")
        sub = ex.get_ifd(0x8769)
        if sub.get(0xA431) or sub.get(0x927C):
            found.append("camera serial number or maker data")
        if ex.get(0x0132) or sub.get(0x9003) or sub.get(0x9004):
            found.append("date and time taken")
        if ex.get(0x0131):
            found.append("software")
        if ex.get(0x013B) or ex.get(0x8298):
            found.append("author or copyright")
        if b"\xff\xd8" in raw[8:]:
            found.append("embedded thumbnail")
        if ex.get(0x0112):
            keep[0x0112] = int(ex.get(0x0112))
        for tag in (0x013B, 0x8298):
            v = ex.get(tag)
            if isinstance(v, bytes):
                v = v.decode("latin-1", "replace")
            if isinstance(v, str) and v.strip("\x00 ").strip():
                keep[tag] = v.strip("\x00 ").strip()[:200]
    except Exception:
        found.append("EXIF data")
    return found or ["EXIF data"], keep


def minimal_exif(orientation: Optional[int], artist: str = "", copyright_: str = "") -> bytes:
    """An APP1 EXIF block holding only the rotation flag (and, if given, author and copyright)."""
    entries = []
    if orientation and orientation != 1:
        entries.append((0x0112, 3, 1, struct.pack(">HH", orientation, 0)))
    for tag, text in ((0x013B, artist), (0x8298, copyright_)):
        if text:
            entries.append((tag, 2, len(text.encode("latin-1", "replace")) + 1, text.encode("latin-1", "replace") + b"\x00"))
    if not entries:
        return b""
    entries.sort()
    ifd_size = 2 + 12 * len(entries) + 4
    extra, out_entries = b"", b""
    for tag, typ, count, value in entries:
        if len(value) <= 4:
            out_entries += struct.pack(">HHI", tag, typ, count) + value.ljust(4, b"\x00")
        else:
            out_entries += struct.pack(">HHII", tag, typ, count, 8 + ifd_size + len(extra))
            extra += value + (b"\x00" if len(value) % 2 else b"")
    tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + struct.pack(">H", len(entries)) + out_entries + b"\x00\x00\x00\x00" + extra
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


# ------------------------------------------------------------------ JPEG: segment by segment, picture data untouched
def jpeg(data: bytes, keep_rights: bool = False) -> Tuple[bytes, List[str]]:
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    out, i, n, found, keep = bytearray(), 2, len(data), [], {}
    while i < n:
        if data[i] != 0xFF:
            raise ValueError("damaged JPEG")
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker == 0xD9:                                  # end of the picture: anything after (MPO extras) goes
            out += b"\xff\xd9"
            if i < n:
                found.append("extra hidden pictures (iPhone portrait/MPO) or trailing data")
            break
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            out += bytes((0xFF, marker))
            continue
        if i + 2 > n:
            raise ValueError("damaged JPEG")
        length = int.from_bytes(data[i:i + 2], "big")
        body = data[i:i + length]
        p = body[2:]
        i += length
        drop = False
        if 0xE0 <= marker <= 0xEF or marker == 0xFE:
            if marker == 0xE0 and p.startswith(b"JFIF\x00"):
                drop = False
            elif marker == 0xE2 and p.startswith(b"ICC_PROFILE\x00"):
                drop = False
            elif marker == 0xEE and p.startswith(b"Adobe"):
                drop = False                               # colour transform: needed to decode some JPEGs
            else:
                drop = True
                if marker == 0xE1 and p.startswith(b"Exif\x00\x00"):
                    f, k = exif_facts(p[6:])
                    found += f
                    keep.update({t: v for t, v in k.items() if t not in keep})
                elif marker == 0xE1 and b"ns.adobe.com/xap" in p[:64]:
                    found.append("XMP record" + (" with location" if b"GPS" in p else ""))
                elif marker == 0xED:
                    found.append("IPTC/Photoshop record")
                elif marker == 0xFE:
                    found.append("comment")
                elif marker == 0xE0 and p.startswith(b"JFXX\x00"):
                    found.append("embedded thumbnail")
                elif marker == 0xE2 and p.startswith(b"MPF\x00"):
                    found.append("extra hidden pictures (iPhone portrait/MPO)")
                else:
                    found.append(f"APP{marker - 0xE0} record")
        if not drop:
            out += bytes((0xFF, marker)) + body
        if marker == 0xDA:                                  # picture data: copied until the next real marker
            j = i
            while j < n - 1 and not (data[j] == 0xFF and data[j + 1] != 0x00 and not 0xD0 <= data[j + 1] <= 0xD7):
                j += 1
            out += data[i:j]
            i = j
    mini = minimal_exif(keep.get(0x0112), keep.get(0x013B, "") if keep_rights else "", keep.get(0x8298, "") if keep_rights else "")
    return b"\xff\xd8" + mini + bytes(out), sorted(set(found))


# ------------------------------------------------------------------ PNG, WebP, GIF: drop the information chunks
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"bKGD", b"pHYs",
            b"hIST", b"sPLT", b"acTL", b"fcTL", b"fdAT", b"cICP", b"mDCv", b"cLLi"}


def png(data: bytes) -> Tuple[bytes, List[str]]:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not a PNG")
    out, i, found = bytearray(data[:8]), 8, []
    while i + 8 <= len(data):
        length = int.from_bytes(data[i:i + 4], "big")
        ctype = data[i + 4:i + 8]
        chunk = data[i:i + 12 + length]
        if ctype in PNG_KEEP:
            out += chunk
        else:
            body = data[i + 8:i + 8 + length]
            if ctype == b"eXIf":
                found += exif_facts(body[6:] if body.startswith(b"Exif\x00\x00") else body)[0]
            elif ctype in (b"tEXt", b"zTXt", b"iTXt"):
                found.append("XMP record" + (" with location" if b"GPS" in body else "") if b"XML:com.adobe.xmp" in body[:40] else "text record")
            elif ctype == b"tIME":
                found.append("date and time")
            elif ctype in (b"caBX", b"jumb"):
                found.append("content credentials")
            else:
                found.append(f"{ctype.decode('latin-1')} record")
        i += 12 + length
        if ctype == b"IEND":
            break
    return bytes(out), sorted(set(found))


def webp(data: bytes) -> Tuple[bytes, List[str]]:
    if not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise ValueError("not a WebP")
    chunks, i, found = [], 12, []
    while i + 8 <= len(data):
        cc, size = data[i:i + 4], int.from_bytes(data[i + 4:i + 8], "little")
        body = data[i + 8:i + 8 + size]
        i += 8 + size + (size & 1)
        if cc == b"EXIF":
            found += exif_facts(body[6:] if body.startswith(b"Exif\x00\x00") else body)[0]
            continue
        if cc == b"XMP ":
            found.append("XMP record" + (" with location" if b"GPS" in body else ""))
            continue
        if cc == b"VP8X":
            body = bytes([body[0] & ~0x0C]) + body[1:]      # no EXIF, no XMP
        chunks.append(cc + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) & 1 else b""))
    payload = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload, sorted(set(found))


def gif(data: bytes) -> Tuple[bytes, List[str]]:
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("not a GIF")
    flags = data[10]
    i = 13 + (3 * (2 ** ((flags & 7) + 1)) if flags & 0x80 else 0)
    out, found = bytearray(data[:i]), []

    def blocks(j):
        while data[j]:
            j += 1 + data[j]
        return j + 1
    while i < len(data):
        b = data[i]
        if b == 0x21:
            label, end = data[i + 1], blocks(i + 2)
            app = data[i + 3:i + 14] if label == 0xFF else b""
            if label == 0xFE:
                found.append("comment")
            elif label == 0xFF and app.startswith(b"XMP Data"):
                found.append("XMP record")
            else:
                out += data[i:end]
            i = end
        elif b == 0x2C:
            lflags = data[i + 9]
            j = i + 10 + (3 * (2 ** ((lflags & 7) + 1)) if lflags & 0x80 else 0) + 1
            end = blocks(j)
            out += data[i:end]
            i = end
        elif b == 0x3B:
            out += b"\x3b"
            break
        else:
            raise ValueError("damaged GIF")
    return bytes(out), sorted(set(found))


def tiff(data: bytes) -> Tuple[bytes, List[str]]:
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    found = []
    if im.getexif().get_ifd(0x8825):
        found.append("GPS location")
    if im.getexif():
        found.append("EXIF data")
    frames, out = [], io.BytesIO()
    try:
        while True:
            frames.append(im.copy())
            im.seek(im.tell() + 1)
    except EOFError:
        pass
    comp = im.info.get("compression") or "raw"
    opts = {"compression": comp if comp in ("raw", "tiff_lzw", "tiff_adobe_deflate", "packbits") else "tiff_lzw"}
    if im.info.get("icc_profile"):
        opts["icc_profile"] = im.info["icc_profile"]
    if im.info.get("dpi"):
        opts["dpi"] = im.info["dpi"]
    frames[0].save(out, "TIFF", save_all=len(frames) > 1, append_images=frames[1:], **opts)
    return out.getvalue(), sorted(set(found or ["TIFF tags"]))


def heic(data: bytes, name: str, convert: bool = True) -> Tuple[bytes, str, List[str]]:
    """HEIC/HEIF/AVIF -> JPEG with macOS sips (many browsers can't show HEIC); else exiftool in place.
    convert=False (when the file must keep its name and format): exiftool only, keeping the format."""
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / ("in" + Path(name).suffix.lower())
        src.write_bytes(data)
        sips = tool("sips") if convert else None
        if sips:
            dst = Path(td) / "out.jpg"
            r = subprocess.run([sips, "-s", "format", "jpeg", "-s", "formatOptions", "best", str(src), "--out", str(dst)],
                               capture_output=True, timeout=120)
            if r.returncode == 0 and dst.exists():
                clean, found = jpeg(dst.read_bytes())
                return clean, str(Path(name).with_suffix(".jpg")), sorted(set(found + ["converted to JPEG"]))
        ex = tool("exiftool")
        if ex:
            r = subprocess.run([ex, "-q", "-all=", "-tagsfromfile", "@", "-ICC_Profile", "-Orientation", "-overwrite_original", str(src)],
                               capture_output=True, timeout=120)
            if r.returncode == 0:
                return src.read_bytes(), name, ["metadata (removed with exiftool)"]
    raise RuntimeError("HEIC needs macOS sips or exiftool")


def scrub_bytes(data: bytes, name: str, keep_rights: bool = False, convert_heic: bool = True) -> Result:
    """A picture, cleaned. Result.changed says whether anything was removed; Result.name may change (HEIC -> .jpg)."""
    k = kind_of(name)
    if not k or k == "media":
        return Result(data, name, False, [], "not a picture")
    if k == "heic":
        clean, new_name, found = heic(data, name, convert_heic)
        return Result(clean, new_name, True, found)
    fn = {"jpeg": lambda d: jpeg(d, keep_rights), "png": png, "webp": webp, "gif": gif, "tiff": tiff}[k]
    head = data[:12]
    actual = ("jpeg" if head.startswith(b"\xff\xd8") else "png" if head.startswith(b"\x89PNG") else
              "webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "gif" if head[:3] == b"GIF" else
              "tiff" if head[:4] in (b"II*\x00", b"MM\x00*") else k)
    if actual != k:
        fn = {"jpeg": lambda d: jpeg(d, keep_rights), "png": png, "webp": webp, "gif": gif, "tiff": tiff}[actual]
    clean, found = fn(data)
    if actual == "jpeg":
        verify_jpeg(data, clean)
    return Result(clean if found else data, name, bool(found), found)


def verify_jpeg(before: bytes, after: bytes) -> None:
    """The cleaned JPEG must decode to exactly the same picture."""
    from PIL import Image
    a, b = Image.open(io.BytesIO(before)), Image.open(io.BytesIO(after))
    a.load(); b.load()
    if a.size != b.size or a.mode != b.mode or a.tobytes() != b.tobytes():
        raise ValueError("the cleaned picture doesn't match the original")


# ------------------------------------------------------------------ video and audio: ffmpeg, streams copied
LOCATION_KEYS = ("location", "iso6709", "©xyz", "xyz", "gps")


# Safety: ffmpeg chooses its reader from what is INSIDE a file, and some readers (DASH, HLS, concat, IMF) open other
# files or network addresses named in it, so a crafted "video" could pull in files it should not. Files are read only
# with these container readers ("mov" covers mp4/m4a/3gp, "matroska" covers webm; the audio readers are for
# recordings), and only from local files and pipes.
FF_PROTOCOLS = "file,pipe,fd"
FF_FORMATS = "mov,matroska,avi,mpeg,mpegts,ogg,wav,mp3,aac,flac"


def harden(cmd, formats=FF_FORMATS):
    """An ffmpeg/ffprobe command with -protocol_whitelist and -format_whitelist before each input (other
    programs are left alone). An input the command itself forces with -f also allows that one format."""
    cmd = [str(c) for c in cmd]
    if not cmd or "-format_whitelist" in cmd:
        return cmd
    exe = os.path.basename(cmd[0]).lower()
    if exe.startswith("ffprobe"):
        return cmd[:1] + ["-protocol_whitelist", FF_PROTOCOLS, "-format_whitelist", formats] + cmd[1:]
    if not exe.startswith("ffmpeg"):
        return cmd
    out, forced, i = cmd[:1], "", 1
    while i < len(cmd):
        if cmd[i] == "-f" and i + 1 < len(cmd):
            forced = cmd[i + 1]
        if cmd[i] == "-i" and i + 1 < len(cmd):
            out += ["-protocol_whitelist", FF_PROTOCOLS,
                    "-format_whitelist", f"{forced},{formats}" if forced else formats, "-i", cmd[i + 1]]
            forced, i = "", i + 2
            continue
        out.append(cmd[i])
        i += 1
    return out


def probe(path: Path) -> dict:
    fp = tool("ffprobe")
    if not fp:
        raise RuntimeError("ffprobe isn't installed")
    r = subprocess.run(harden([fp, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)]),
                       capture_output=True, text=True, timeout=120)
    return json.loads(r.stdout or "{}")


def media_facts(info: dict) -> List[str]:
    found = []
    tags = {k.lower(): v for k, v in ((info.get("format") or {}).get("tags") or {}).items()}
    if any(any(x in k for x in LOCATION_KEYS) for k in tags):
        found.append("GPS location")
    if any(k in tags for k in ("com.apple.quicktime.make", "com.apple.quicktime.model", "make", "model")):
        found.append("device make and model")
    if any("software" in k or k == "encoder" and "lavf" not in str(tags[k]).lower() for k in tags):
        found.append("software")
    if any(k in tags for k in ("creation_time", "com.apple.quicktime.creationdate", "date")):
        found.append("date and time")
    if any(k in tags for k in ("artist", "author", "comment", "title", "description")):
        found.append("text tags")
    if any(s.get("codec_type") in ("data", "attachment") for s in info.get("streams") or []):
        found.append("data track (can hold location)")
    return found


def scrub_media_file(src: Path, dst: Path) -> Result:
    """Video or audio: every tag and data track dropped, picture and sound copied untouched, checked afterwards."""
    ff = tool("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg isn't installed")
    before = probe(src)
    found = media_facts(before)
    if not found:
        return Result(b"", src.name, False, [])
    ext = src.suffix.lower()
    cmd = [ff, "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:v?", "-map", "0:a?", "-map", "0:s?", "-c", "copy",
           "-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1", "-fflags", "+bitexact"]
    if ext in (".mp4", ".m4v", ".mov", ".3gp", ".m4a"):
        cmd += ["-movflags", "+faststart"]
    r = subprocess.run(harden(cmd + [str(dst)]), capture_output=True, text=True, timeout=3600)
    if r.returncode != 0 or not dst.exists():
        raise RuntimeError(f"ffmpeg couldn't rewrite it ({(r.stderr or '').strip()[:120]})")
    after = probe(dst)
    kinds = lambda i: sorted(s.get("codec_type") for s in i.get("streams") or [] if s.get("codec_type") in ("video", "audio"))  # noqa: E731
    dur = lambda i: float((i.get("format") or {}).get("duration") or 0)                                                     # noqa: E731
    if kinds(before) != kinds(after) or abs(dur(before) - dur(after)) > 0.5 or "GPS location" in media_facts(after):
        raise RuntimeError("the rewritten file didn't match the original; left as it was")
    return Result(b"", src.name, True, found)


# ------------------------------------------------------------------ command line
def _collect(paths: List[str], recursive: bool) -> List[Path]:
    files: List[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            files += sorted(f for f in it if f.is_file() and kind_of(f.name) and not f.name.startswith("."))
        elif p.is_file():
            files.append(p)
        else:
            print(f"{p}: not found")
    return files


def _target(src: Path, new_name: str, out: Optional[Path], in_place: bool) -> Path:
    if in_place:
        return src.with_name(new_name)
    n = Path(new_name)
    if out and (out / new_name).resolve() != src.resolve():   # never overwrite an original by accident
        return out / new_name
    if out:
        return out / f"{n.stem}_clean{n.suffix}"
    return src.with_name(f"{n.stem}_clean{n.suffix}")


def _process(src: Path, args) -> bool:
    k = kind_of(src.name)
    if not k:
        print(f"{src}: skipped (not a supported photo, video or audio file)")
        return True
    if k == "media":
        if args.dry_run:
            found = media_facts(probe(src))
            print(f"{src}: would remove " + (", ".join(found) if found else "nothing (no hidden information found)"))
            return True
        dst = _target(src, src.name, args.out, args.in_place)
        tmp = dst.with_name(f".{dst.stem}.photo-privacy-tmp{dst.suffix}")
        try:
            r = scrub_media_file(src, tmp)
            if r.changed:
                os.replace(tmp, dst)
        finally:
            if tmp.exists():
                tmp.unlink()
        print(f"{src}: " + (f"removed {', '.join(r.found)} -> {dst}" if r.changed else "nothing hidden found, no copy written"))
        return True
    r = scrub_bytes(src.read_bytes(), src.name, keep_rights=args.keep_rights, convert_heic=not args.keep_heic)
    if not r.changed:
        print(f"{src}: nothing hidden found, no copy written")
        return True
    if args.dry_run:
        print(f"{src}: would remove {', '.join(r.found)}")
        return True
    dst = _target(src, Path(r.name).name, args.out, args.in_place)
    tmp = dst.with_name(f".{dst.name}.photo-privacy-tmp")
    tmp.write_bytes(r.data)
    os.replace(tmp, dst)
    if args.in_place and dst != src and src.exists():
        src.unlink()                                       # HEIC converted to .jpg: the old file is replaced by the new one
    print(f"{src}: removed {', '.join(r.found)} -> {dst}")
    return True


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="photo_privacy.py",
                                 description="Remove hidden information (location, camera, dates and more) from photos, "
                                             "videos and voice recordings without re-compressing them. Free software "
                                             "from EarthLight (https://earthlight.ca).")
    ap.add_argument("paths", nargs="+", metavar="FILE_OR_FOLDER", help="files or folders to clean")
    ap.add_argument("--out", type=Path, metavar="FOLDER", help="write cleaned copies into this folder "
                    "(default: next to each original, as NAME_clean.EXT)")
    ap.add_argument("--dry-run", action="store_true", help="only report what would be removed; write nothing")
    ap.add_argument("--in-place", action="store_true", help="overwrite the originals (cannot be undone)")
    ap.add_argument("--recursive", "-r", action="store_true", help="also look inside subfolders")
    ap.add_argument("--keep-rights", action="store_true", help="keep the author and copyright notice in JPEGs")
    ap.add_argument("--keep-heic", action="store_true", help="keep HEIC/HEIF/AVIF as they are (needs exiftool) "
                    "instead of converting them to JPEG")
    ap.add_argument("--version", action="version", version=f"Photo Privacy {VERSION}")
    args = ap.parse_args(argv)
    if args.in_place and args.out:
        ap.error("use either --out or --in-place, not both")
    if args.out and not args.dry_run:
        args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for src in _collect(args.paths, args.recursive):
        try:
            _process(src, args)
        except Exception as e:                              # one bad file should not stop the rest
            failed += 1
            print(f"{src}: could not clean it ({e}); original left as it was")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
