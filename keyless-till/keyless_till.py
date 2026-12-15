#!/usr/bin/env python3
"""
Keyless Till 2.0

A self-hosted, watch-only Bitcoin payment server for small shops. It gives
every customer a fresh receive address worked out from your wallet's PUBLIC
key, shows them a checkout page with a QR code, watches a public block
explorer until the payment confirms, and can tell your website by a signed
webhook. It never holds private keys and refuses to accept them, so the
money lands straight in the wallet you already have.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media
Productions. MIT licence: see LICENSE.

Requirements: Python 3.8 or newer, standard library only. Internet access
to an Esplora block-explorer API (mempool.space by default), optionally
through Tor.

  * Issues a fresh receive address for every customer, derived from your
    wallet's PUBLIC key (zpub / ypub / xpub / descriptor).  The money lands in
    the wallet you already have.
  * Holds no private keys, ever.  It refuses to accept them.  A thief who
    steals this whole server cannot spend a single satoshi.
  * No Bitcoin Core, no blockchain download, no paid provider.  Payments are
    detected through a free Esplora block-explorer API (mempool.space by
    default, optionally over Tor, or your own server later).
  * Python 3.8+ standard library only.  One file.  No pip install.

How to run:
    python3 keyless_till.py                  # start (admin 127.0.0.1:8088, checkout 127.0.0.1:8089)
    python3 keyless_till.py --selftest       # verify the crypto against published BIP test vectors
    python3 keyless_till.py --test           # offline tests of the watcher, webhooks and prices
    python3 keyless_till.py --install-service   # macOS: start at login, restart if it stops
    python3 keyless_till.py --version
    python3 keyless_till.py --help

Use a watch-only public key (zpub, xpub or descriptor), check address 0
against your wallet, and test with a small amount first. Provided as-is,
with no warranty.

New in 2.0 (same data folder and database; v1's invoices carry on):
  * webhooks are retried until your shop answers OK, and carry amounts and a timestamp
  * dollar quotes need two of three price sources (mempool.space, Coinbase, Kraken) to agree
  * a payment is marked "paid" only once a second block explorer agrees
  * a paid invoice whose payment disappears becomes "reversed" instead of quietly changing
  * larger payments can need more confirmations (large_sats / confirmations_large)
  * the API reports the watcher's health and returns each invoice's QR code

Data lives in ~/.keyless_till/ (override with --data-dir).  Back up till.db;
it holds only public keys and invoice records.
"""

import argparse
import hashlib
import hmac
import html
import http.client
import http.server
import json
import os
import re
import secrets
import socket
import socketserver
import sqlite3
import ssl
import struct
import sys
import threading
import time
import urllib.parse

VERSION = "2.0"

# =============================================================================
# 1. Hashing
# =============================================================================

def sha256(b):
    return hashlib.sha256(b).digest()


def _ripemd160_pure(msg):
    """Pure-Python RIPEMD-160 (used when OpenSSL 3 has dropped it)."""
    M = 0xFFFFFFFF

    def rol(x, n):
        return ((x << n) | (x >> (32 - n))) & M

    def f(j, x, y, z):
        if j < 16:
            return x ^ y ^ z
        if j < 32:
            return (x & y) | (~x & M & z)
        if j < 48:
            return (x | (~y & M)) ^ z
        if j < 64:
            return (x & z) | (y & (~z & M))
        return x ^ (y | (~z & M))

    KL = [0x00000000, 0x5A827999, 0x6ED9EBA1, 0x8F1BBCDC, 0xA953FD4E]
    KR = [0x50A28BE6, 0x5C4DD124, 0x6D703EF3, 0x7A6D76E9, 0x00000000]
    RL = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
          7, 4, 13, 1, 10, 6, 15, 3, 12, 0, 9, 5, 2, 14, 11, 8,
          3, 10, 14, 4, 9, 15, 8, 1, 2, 7, 0, 6, 13, 11, 5, 12,
          1, 9, 11, 10, 0, 8, 12, 4, 13, 3, 7, 15, 14, 5, 6, 2,
          4, 0, 5, 9, 7, 12, 2, 10, 14, 1, 3, 8, 11, 6, 15, 13]
    RR = [5, 14, 7, 0, 9, 2, 11, 4, 13, 6, 15, 8, 1, 10, 3, 12,
          6, 11, 3, 7, 0, 13, 5, 10, 14, 15, 8, 12, 4, 9, 1, 2,
          15, 5, 1, 3, 7, 14, 6, 9, 11, 8, 12, 2, 10, 0, 4, 13,
          8, 6, 4, 1, 3, 11, 15, 0, 5, 12, 2, 13, 9, 7, 10, 14,
          12, 15, 10, 4, 1, 5, 8, 7, 6, 2, 13, 14, 0, 3, 9, 11]
    SL = [11, 14, 15, 12, 5, 8, 7, 9, 11, 13, 14, 15, 6, 7, 9, 8,
          7, 6, 8, 13, 11, 9, 7, 15, 7, 12, 15, 9, 11, 7, 13, 12,
          11, 13, 6, 7, 14, 9, 13, 15, 14, 8, 13, 6, 5, 12, 7, 5,
          11, 12, 14, 15, 14, 15, 9, 8, 9, 14, 5, 6, 8, 6, 5, 12,
          9, 15, 5, 11, 6, 8, 13, 12, 5, 12, 13, 14, 11, 8, 5, 6]
    SR = [8, 9, 9, 11, 13, 15, 15, 5, 7, 7, 8, 11, 14, 14, 12, 6,
          9, 13, 15, 7, 12, 8, 9, 11, 7, 7, 12, 7, 6, 15, 13, 11,
          9, 7, 15, 11, 8, 6, 6, 14, 12, 13, 5, 14, 13, 13, 7, 5,
          15, 5, 8, 11, 14, 14, 6, 14, 6, 9, 12, 9, 12, 5, 15, 8,
          8, 5, 12, 9, 12, 5, 14, 6, 8, 13, 6, 5, 15, 13, 11, 11]
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    ml = len(msg) * 8
    msg = msg + b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + struct.pack("<Q", ml)
    for off in range(0, len(msg), 64):
        X = struct.unpack("<16I", msg[off:off + 64])
        al, bl, cl, dl, el = h
        ar, br, cr, dr, er = h
        for j in range(80):
            t = (rol((al + f(j, bl, cl, dl) + X[RL[j]] + KL[j // 16]) & M, SL[j]) + el) & M
            al, el, dl, cl, bl = el, dl, rol(cl, 10), bl, t
            t = (rol((ar + f(79 - j, br, cr, dr) + X[RR[j]] + KR[j // 16]) & M, SR[j]) + er) & M
            ar, er, dr, cr, br = er, dr, rol(cr, 10), br, t
        t = (h[1] + cl + dr) & M
        h[1] = (h[2] + dl + er) & M
        h[2] = (h[3] + el + ar) & M
        h[3] = (h[4] + al + br) & M
        h[4] = (h[0] + bl + cr) & M
        h[0] = t
    return struct.pack("<5I", *h)


def ripemd160(b):
    try:
        return hashlib.new("ripemd160", b).digest()
    except (ValueError, TypeError):
        return _ripemd160_pure(b)


def hash160(b):
    return ripemd160(sha256(b))


def tagged_hash(tag, msg):
    t = sha256(tag.encode())
    return sha256(t + t + msg)


# =============================================================================
# 2. secp256k1 public-key arithmetic (no private keys are ever handled)
# =============================================================================

P = 2 ** 256 - 2 ** 32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _jac_double(p):
    x, y, z = p
    if y == 0:
        return (0, 0, 0)
    s = (4 * x * y * y) % P
    m = (3 * x * x) % P
    nx = (m * m - 2 * s) % P
    ny = (m * (s - nx) - 8 * pow(y, 4, P)) % P
    nz = (2 * y * z) % P
    return (nx, ny, nz)


def _jac_add(p, q):
    if p[2] == 0:
        return q
    if q[2] == 0:
        return p
    x1, y1, z1 = p
    x2, y2, z2 = q
    z1s, z2s = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2s % P, x2 * z1s % P
    s1, s2 = y1 * z2s * z2 % P, y2 * z1s * z1 % P
    if u1 == u2:
        return _jac_double(p) if s1 == s2 else (0, 0, 0)
    h, r = (u2 - u1) % P, (s2 - s1) % P
    h2 = h * h % P
    h3 = h * h2 % P
    u1h2 = u1 * h2 % P
    nx = (r * r - h3 - 2 * u1h2) % P
    ny = (r * (u1h2 - nx) - s1 * h3) % P
    nz = h * z1 * z2 % P
    return (nx, ny, nz)


def _to_affine(p):
    if p[2] == 0:
        return None
    zi = pow(p[2], P - 2, P)
    return (p[0] * zi * zi % P, p[1] * zi * zi * zi % P)


def point_add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return _to_affine(_jac_add((a[0], a[1], 1), (b[0], b[1], 1)))


def point_mul(k, pt=G):
    r = (0, 0, 0)
    q = (pt[0], pt[1], 1)
    while k:
        if k & 1:
            r = _jac_add(r, q)
        q = _jac_double(q)
        k >>= 1
    return _to_affine(r)


def ser_p(pt):
    return bytes([2 + (pt[1] & 1)]) + pt[0].to_bytes(32, "big")


def parse_p(b):
    if len(b) != 33 or b[0] not in (2, 3):
        raise ValueError("bad compressed public key")
    x = int.from_bytes(b[1:], "big")
    if x >= P:
        raise ValueError("bad public key x")
    y2 = (pow(x, 3, P) + 7) % P
    y = pow(y2, (P + 1) // 4, P)
    if y * y % P != y2:
        raise ValueError("public key is not on the curve")
    if (y & 1) != (b[0] & 1):
        y = P - y
    return (x, y)


# =============================================================================
# 3. Encodings: base58check, bech32 / bech32m
# =============================================================================

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(b):
    n = int.from_bytes(b, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    pad = len(b) - len(b.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(s):
    n = 0
    for c in s:
        i = B58.find(c)
        if i < 0:
            raise ValueError("invalid base58 character")
        n = n * 58 + i
    full = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\0" * pad + full


def b58check_encode(payload):
    return b58encode(payload + sha256(sha256(payload))[:4])


def b58check_decode(s):
    raw = b58decode(s)
    if len(raw) < 5 or sha256(sha256(raw[:-4]))[:4] != raw[-4:]:
        raise ValueError("checksum mismatch - check for a typo")
    return raw[:-4]


BECH = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(vals):
    gen = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for v in vals:
        top = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    return chk


def _hrp_expand(h):
    return [ord(x) >> 5 for x in h] + [0] + [ord(x) & 31 for x in h]


def _convertbits(data, frm, to):
    acc, bits, out, maxv = 0, 0, [], (1 << to) - 1
    for v in data:
        acc = (acc << frm) | v
        bits += frm
        while bits >= to:
            bits -= to
            out.append((acc >> bits) & maxv)
    if bits:
        out.append((acc << (to - bits)) & maxv)
    return out


def segwit_address(hrp, witver, prog):
    const = 1 if witver == 0 else 0x2bc830a3
    data = [witver] + _convertbits(prog, 8, 5)
    pm = _polymod(_hrp_expand(hrp) + data + [0] * 6) ^ const
    chk = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(BECH[d] for d in data + chk)


# =============================================================================
# 4. Extended public keys, descriptors, address derivation
# =============================================================================

# version bytes -> (network, default script, is_private)
XKEY_VERSIONS = {
    0x0488B21E: ("main", "wpkh?", False),  # xpub  (script ambiguous)
    0x049D7CB2: ("main", "sh-wpkh", False),  # ypub
    0x04B24746: ("main", "wpkh", False),     # zpub
    0x043587CF: ("test", "wpkh?", False),  # tpub
    0x044A5262: ("test", "sh-wpkh", False),  # upub
    0x045F1CF6: ("test", "wpkh", False),     # vpub
    0x0488ADE4: ("main", "", True), 0x049D7878: ("main", "", True),
    0x04B2430C: ("main", "", True), 0x04358394: ("test", "", True),
    0x044A4E28: ("test", "", True), 0x045F18BC: ("test", "", True),
}
SCRIPT_NAMES = {
    "wpkh": "Native SegWit (bc1q…)",
    "sh-wpkh": "Nested SegWit (3…)",
    "pkh": "Legacy (1…)",
    "tr": "Taproot (bc1p…)",
}


class PrivateMaterial(Exception):
    """Raised when someone pastes something that can spend money."""


def looks_private(text):
    t = text.strip()
    if re.search(r"\b[xyztuv]prv[1-9A-HJ-NP-Za-km-z]{20,}", t):
        return "an extended PRIVATE key (…prv)"
    if re.fullmatch(r"[5KLc9][1-9A-HJ-NP-Za-km-z]{50,51}", t):
        return "a WIF private key"
    words = re.findall(r"[a-z]+", t.lower())
    if len(words) in (12, 15, 18, 21, 24) and len(words) == len(t.split()) \
            and all(3 <= len(w) <= 8 for w in words):
        return "a seed phrase (recovery words)"
    if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", t):
        return "a raw 32-byte private key"
    return None


class XPub:
    def __init__(self, s):
        raw = b58check_decode(s)
        if len(raw) != 78:
            raise ValueError("not an extended key (wrong length)")
        ver = int.from_bytes(raw[:4], "big")
        if ver not in XKEY_VERSIONS:
            raise ValueError("unknown extended-key version")
        net, script, priv = XKEY_VERSIONS[ver]
        if priv:
            raise PrivateMaterial("an extended PRIVATE key")
        self.network, self.default_script = net, script
        self.depth = raw[4]
        self.parent_fp = raw[5:9].hex()
        self.child = int.from_bytes(raw[9:13], "big")
        self.chain = raw[13:45]
        self.key = parse_p(raw[45:78])
        self.text = s

    def ckd(self, i):
        """Non-hardened public child derivation (BIP32 CKDpub)."""
        if i >= 0x80000000:
            raise ValueError("cannot derive hardened children from a public key")
        I = hmac.new(self.chain, ser_p(self.key) + struct.pack(">I", i), hashlib.sha512).digest()
        il = int.from_bytes(I[:32], "big")
        if il >= N:
            raise ValueError("invalid child (astronomically rare) - skip this index")
        pt = point_add(point_mul(il), self.key)
        if pt is None:
            raise ValueError("invalid child (point at infinity)")
        c = object.__new__(XPub)
        c.network, c.default_script = self.network, self.default_script
        c.depth, c.child, c.chain, c.key, c.text = self.depth + 1, i, I[32:], pt, ""
        return c

    def fingerprint(self):
        return hash160(ser_p(self.key))[:4].hex()


def address_for(pub_pt, script, network):
    main = network == "main"
    if script == "wpkh":
        return segwit_address("bc" if main else "tb", 0, hash160(ser_p(pub_pt)))
    if script == "sh-wpkh":
        redeem = b"\x00\x14" + hash160(ser_p(pub_pt))
        return b58check_encode(bytes([0x05 if main else 0xC4]) + hash160(redeem))
    if script == "pkh":
        return b58check_encode(bytes([0x00 if main else 0x6F]) + hash160(ser_p(pub_pt)))
    if script == "tr":  # BIP86 key-path-only taproot
        x, y = pub_pt
        if y & 1:
            pub_pt = (x, P - y)
        t = int.from_bytes(tagged_hash("TapTweak", x.to_bytes(32, "big")), "big")
        if t >= N:
            raise ValueError("invalid taproot tweak")
        q = point_add(pub_pt, point_mul(t))
        return segwit_address("bc" if main else "tb", 1, q[0].to_bytes(32, "big"))
    raise ValueError("unknown script type")


class WalletSource:
    """A watch-only receive chain: extended pubkey + script type (+ origin info)."""

    DESC_RE = re.compile(
        r"^(?P<wrap>wpkh|sh\(wpkh|pkh|tr)\("
        r"(?:\[(?P<origin>[0-9a-fA-F]{8}(?:/[0-9]+['hH]?)*)\])?"
        r"(?P<key>[1-9A-HJ-NP-Za-km-z]{100,120})"
        r"(?P<path>(?:/[0-9]+)*(?:/<0;1>)?/\*)?\)\)?$")

    def __init__(self, text, script_override=""):
        what = looks_private(text) or looks_private("".join(text.split()))
        if what:
            raise PrivateMaterial(what)
        text = "".join(text.split())  # strip whitespace / line breaks
        text = text.split("#", 1)[0]  # drop descriptor checksum
        self.origin = ""
        self.chain_path = [0]  # default: receive chain .../0/i
        if "(" in text:
            m = self.DESC_RE.match(text)
            if not m:
                raise ValueError("descriptor not recognised - supported: wpkh(), sh(wpkh()), pkh(), tr() "
                                 "with a single key ending in /0/* or /<0;1>/*")
            wrap = m.group("wrap")
            if wrap == "sh(wpkh" and not text.endswith("))"):
                raise ValueError("malformed sh(wpkh(...)) descriptor")
            self.script = {"wpkh": "wpkh", "sh(wpkh": "sh-wpkh", "pkh": "pkh", "tr": "tr"}[wrap]
            self.origin = m.group("origin") or ""
            self.xpub = XPub(m.group("key"))
            path = m.group("path") or "/0/*"
            parts = [p for p in path.split("/") if p and p != "*"]
            self.chain_path = [0 if p == "<0;1>" else int(p) for p in parts]
            if len(self.chain_path) > 2:
                raise ValueError("descriptor path too deep")
        else:
            self.xpub = XPub(text)
            ds = self.xpub.default_script
            self.script = script_override or ("wpkh" if ds == "wpkh?" else ds)
        if script_override and script_override in SCRIPT_NAMES:
            self.script = script_override
        self.network = self.xpub.network
        self._chain = self.xpub
        for step in self.chain_path:
            self._chain = self._chain.ckd(step)
        self._cache = {}

    @property
    def ambiguous(self):
        return self.xpub.default_script == "wpkh?" and not self.origin

    def address(self, i):
        if i not in self._cache:
            self._cache[i] = address_for(self._chain.ckd(i).key, self.script, self.network)
        return self._cache[i]

    def canonical(self):
        wrap = {"wpkh": "wpkh(%s)", "sh-wpkh": "sh(wpkh(%s))", "pkh": "pkh(%s)", "tr": "tr(%s)"}[self.script]
        inner = ("[%s]" % self.origin if self.origin else "") + self.xpub.text + \
            "".join("/%d" % p for p in self.chain_path) + "/*"
        return wrap % inner


# =============================================================================
# 5. QR code encoder (byte mode, error-correction level M, versions 1-13)
# =============================================================================

# version: (ec codewords per block, [(blocks, data codewords per block), ...])
_QR_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]), 11: (30, [(1, 50), (4, 51)]),
    12: (22, [(6, 36), (2, 37)]), 13: (22, [(8, 37), (1, 38)]),
}
_QR_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
             7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
             11: [6, 30, 54], 12: [6, 32, 58], 13: [6, 34, 62]}

_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_divisor(deg):
    res = [0] * (deg - 1) + [1]
    root = 1
    for _ in range(deg):
        for j in range(deg):
            res[j] = _gmul(res[j], root)
            if j + 1 < deg:
                res[j] ^= res[j + 1]
        root = _gmul(root, 2)
    return res


def _rs_remainder(data, div):
    res = [0] * len(div)
    for b in data:
        factor = b ^ res.pop(0)
        res.append(0)
        for i, c in enumerate(div):
            res[i] ^= _gmul(c, factor)
    return res


def qr_matrix(text, force_mask=None):
    data = text.encode("utf-8")
    for ver in range(1, 14):
        ec, groups = _QR_M[ver]
        cap = sum(b * d for b, d in groups)
        cbits = 8 if ver <= 9 else 16
        if 4 + cbits + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("text too long for QR")
    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in range(cbits - 1, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    cw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(cw) < cap:
        cw.append(pad)
        pad ^= 0xEC ^ 0x11
    blocks, k, div = [], 0, _rs_divisor(ec)
    for nb, nd in groups:
        for _ in range(nb):
            blk = cw[k:k + nd]
            k += nd
            blocks.append((blk, _rs_remainder(blk, div)))
    final = []
    for i in range(max(len(b[0]) for b in blocks)):
        final += [b[0][i] for b in blocks if i < len(b[0])]
    for i in range(ec):
        final += [b[1][i] for b in blocks]

    size = ver * 4 + 17
    mod = [[0] * size for _ in range(size)]
    fn = [[False] * size for _ in range(size)]

    def setf(x, y, v):
        mod[y][x] = 1 if v else 0
        fn[y][x] = True

    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    d = max(abs(dx), abs(dy))
                    setf(x, y, d not in (2, 4))
    al = _QR_ALIGN[ver]
    for i, ax in enumerate(al):
        for j, ay in enumerate(al):
            if (i == 0 and j == 0) or (i == 0 and j == len(al) - 1) or (i == len(al) - 1 and j == 0):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    setf(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(mask):
        d = (0 << 3) | mask  # level M = 00
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        b = ((d << 10) | rem) ^ 0x5412
        bit = lambda i: (b >> i) & 1
        for i in range(6):
            setf(8, i, bit(i))
        setf(8, 7, bit(6))
        setf(8, 8, bit(7))
        setf(7, 8, bit(8))
        for i in range(9, 15):
            setf(14 - i, 8, bit(i))
        for i in range(8):
            setf(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i))
        setf(8, size - 8, 1)

    draw_format(0)  # reserve the areas
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        vb = (ver << 12) | rem
        for i in range(18):
            v = (vb >> i) & 1
            a, b = size - 11 + i % 3, i // 3
            setf(a, b, v)
            setf(b, a, v)

    i, right = 0, size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                up = ((right + 1) & 2) == 0
                y = size - 1 - vert if up else vert
                if not fn[y][x] and i < len(final) * 8:
                    mod[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1
                    i += 1
        right -= 2

    masks = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0,
             lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
             lambda x, y: (x // 3 + y // 2) % 2 == 0,
             lambda x, y: x * y % 2 + x * y % 3 == 0,
             lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
             lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0]

    def apply(m):
        for y in range(size):
            for x in range(size):
                if not fn[y][x] and masks[m](x, y):
                    mod[y][x] ^= 1

    def penalty():
        p = 0
        lines = mod + [list(c) for c in zip(*mod)]
        pat1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
        pat2 = pat1[::-1]
        for ln in lines:
            run, prev = 0, -1
            for v in ln:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        p += run - 2
                    run, prev = 1, v
            if run >= 5:
                p += run - 2
            for s in range(len(ln) - 10):
                seg = ln[s:s + 11]
                if seg == pat1 or seg == pat2:
                    p += 40
        for y in range(size - 1):
            for x in range(size - 1):
                c = mod[y][x]
                if c == mod[y][x + 1] == mod[y + 1][x] == mod[y + 1][x + 1]:
                    p += 3
        dark = sum(map(sum, mod))
        p += abs(dark * 20 - size * size * 10) // (size * size) * 10
        return p

    best, best_p = 0, None
    for m in range(8):
        apply(m)
        draw_format(m)
        pen = penalty()
        if force_mask is not None:
            pen = 0 if m == force_mask else 1
        if best_p is None or pen < best_p:
            best, best_p = m, pen
        apply(m)
    apply(best)
    draw_format(best)
    return mod


def qr_svg(text, fg="#0e2723", bg="#f3f6ee"):
    m = qr_matrix(text)
    n, q = len(m), 4
    path = "".join("M%d %dh1v1h-1z" % (x + q, y + q)
                   for y in range(n) for x in range(n) if m[y][x])
    s = n + 2 * q
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" shape-rendering="crispEdges" '
            'role="img" aria-label="QR code"><rect width="%d" height="%d" fill="%s"/>'
            '<path d="%s" fill="%s"/></svg>') % (s, s, s, s, bg, path, fg)


# =============================================================================
# 6. Storage
# =============================================================================

DEFAULT_SETTINGS = {
    "store_name": "My Store",
    "api_base": "https://mempool.space/api",
    "api_fallback": "https://blockstream.info/api",
    "socks_proxy": "",            # e.g. 127.0.0.1:9050 for Tor
    "confirmations": "1",
    "expiry_minutes": "60",
    "poll_seconds": "60",
    "public_base_url": "http://127.0.0.1:8089",
    "webhook_url": "",
    "fiat": "CAD",
    # 2.0
    "price_sources": "mempool,coinbase,kraken",
    "price_tolerance": "0.02",
    "dual_check": "1",
    "large_sats": "0",
    "confirmations_large": "3",
}


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        new = not os.path.exists(path)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if new:
            os.chmod(path, 0o600)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS wallets(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, descriptor TEXT NOT NULL UNIQUE,
            script TEXT NOT NULL, network TEXT NOT NULL, next_index INTEGER NOT NULL,
            created INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS invoices(
            id TEXT PRIMARY KEY, wallet_id INTEGER NOT NULL, idx INTEGER NOT NULL,
            address TEXT NOT NULL UNIQUE, amount_sats INTEGER NOT NULL, label TEXT,
            memo TEXT, fiat_note TEXT, status TEXT NOT NULL, created INTEGER NOT NULL,
            expires INTEGER NOT NULL, received_sats INTEGER NOT NULL DEFAULT 0,
            seen_sats INTEGER NOT NULL DEFAULT 0, confirmations INTEGER NOT NULL DEFAULT 0,
            txids TEXT NOT NULL DEFAULT '', last_checked INTEGER NOT NULL DEFAULT 0,
            paid_at INTEGER, late INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS inv_status ON invoices(status);
        """)
        for k, v in DEFAULT_SETTINGS.items():
            self.db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", (k, v))
        have = {r[1] for r in self.db.execute("PRAGMA table_info(invoices)").fetchall()}
        for col, decl in (("notify_status", "TEXT NOT NULL DEFAULT ''"), ("notify_attempts", "INTEGER NOT NULL DEFAULT 0"),
                          ("notify_next", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:                      # 2.0: a v1 database gains these in place
                self.db.execute("ALTER TABLE invoices ADD COLUMN %s %s" % (col, decl))
        self.db.execute("INSERT OR IGNORE INTO settings VALUES('api_token',?)", (secrets.token_urlsafe(32),))
        self.db.execute("INSERT OR IGNORE INTO settings VALUES('webhook_secret',?)", (secrets.token_urlsafe(32),))
        self._sources = {}

    def q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        r = self.q(sql, args)
        return r[0] if r else None

    def setting(self, k):
        r = self.one("SELECT value FROM settings WHERE key=?", (k,))
        return r["value"] if r else DEFAULT_SETTINGS.get(k, "")

    def set_setting(self, k, v):
        self.q("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))

    def source(self, wallet_row):
        wid = wallet_row["id"]
        if wid not in self._sources:
            self._sources[wid] = WalletSource(wallet_row["descriptor"])
        return self._sources[wid]

    def add_wallet(self, name, src, start_index):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO wallets(name,descriptor,script,network,next_index,created) VALUES(?,?,?,?,?,?)",
                (name, src.canonical(), src.script, src.network, start_index, int(time.time())))
            return cur.lastrowid

    def new_invoice(self, wallet_id, amount_sats, label, memo, fiat_note, expiry_min):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                w = self.db.execute("SELECT * FROM wallets WHERE id=? AND archived=0", (wallet_id,)).fetchone()
                if not w:
                    raise ValueError("wallet not found")
                src = self.source(w)
                idx = w["next_index"]
                while True:  # skip any index already used by an invoice (defensive)
                    addr = src.address(idx)
                    if not self.db.execute("SELECT 1 FROM invoices WHERE address=?", (addr,)).fetchone():
                        break
                    idx += 1
                inv_id = secrets.token_urlsafe(18)
                now = int(time.time())
                self.db.execute(
                    "INSERT INTO invoices(id,wallet_id,idx,address,amount_sats,label,memo,fiat_note,status,created,expires)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (inv_id, wallet_id, idx, addr, amount_sats, label, memo, fiat_note, "pending",
                     now, now + expiry_min * 60))
                self.db.execute("UPDATE wallets SET next_index=? WHERE id=?", (idx + 1, wallet_id))
                self.db.execute("COMMIT")
                return inv_id
            except Exception:
                self.db.execute("ROLLBACK")
                raise


# =============================================================================
# 7. Network: Esplora API over direct HTTPS or SOCKS5 (Tor)
# =============================================================================

def _recvn(s, n):
    b = b""
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise IOError("proxy closed connection")
        b += c
    return b


def _socks5(proxy, host, port, timeout):
    ph, pp = proxy.rsplit(":", 1)
    s = socket.create_connection((ph, int(pp)), timeout)
    s.sendall(b"\x05\x01\x00")
    if _recvn(s, 2) != b"\x05\x00":
        raise IOError("SOCKS proxy refused (is Tor running?)")
    hb = host.encode("idna")
    s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack(">H", port))
    r = _recvn(s, 4)
    if r[1] != 0:
        raise IOError("SOCKS connect failed (code %d)" % r[1])
    _recvn(s, {1: 4, 4: 16}.get(r[3], 0) + (_recvn(s, 1)[0] if r[3] == 3 else 0) + 2)
    return s


def http_request(url, proxy="", method="GET", body=None, headers=None, timeout=25):
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("only http/https URLs")
    host, https = u.hostname, u.scheme == "https"
    port = u.port or (443 if https else 80)
    sock = _socks5(proxy, host, port, timeout) if proxy else socket.create_connection((host, port), timeout)
    if https:
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.sock = sock
    h = {"User-Agent": "keyless-till/" + VERSION, "Accept": "application/json", "Connection": "close"}
    h.update(headers or {})
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    conn.request(method, path, body=body, headers=h)
    r = conn.getresponse()
    data = r.read(4_000_000)
    conn.close()
    if r.status >= 400:
        raise IOError("HTTP %d from %s" % (r.status, host))
    return data


class Explorer:
    def __init__(self, store):
        self.store = store
        self.last_base = ""
        self.last_prices = {}

    def bases(self):
        out = []
        for k in ("api_base", "api_fallback"):
            b = self.store.setting(k).strip().rstrip("/")
            if b and b not in out:
                out.append(b)
        return out

    def _get(self, path):
        last = None
        proxy = self.store.setting("socks_proxy").strip()
        for base in self.bases():
            try:
                data = http_request(base + path, proxy)
                self.last_base = base
                return data
            except Exception as e:  # try the fallback
                last = e
        raise IOError("explorer unreachable: %s" % last)

    def get_from(self, base, path):
        return http_request(base.rstrip("/") + path, self.store.setting("socks_proxy").strip())

    def tip_from(self, base):
        return int(self.get_from(base, "/blocks/tip/height").decode().strip())

    def txs_from(self, base, addr):
        return json.loads(self.get_from(base, "/address/%s/txs" % addr))

    def tip(self):
        return int(self._get("/blocks/tip/height").decode().strip())

    def txs(self, addr):
        return json.loads(self._get("/address/%s/txs" % addr))

    def used(self, addr):
        st = json.loads(self._get("/address/%s" % addr))
        c, m = st.get("chain_stats", {}), st.get("mempool_stats", {})
        return (c.get("tx_count", 0) + m.get("tx_count", 0)) > 0

    def _price_from(self, name, fiat):
        proxy = self.store.setting("socks_proxy").strip()
        if not re.fullmatch(r"[A-Z]{3}", fiat):
            raise ValueError("currency must be three letters")
        if name == "mempool":
            base = next((b for b in self.bases() if "mempool" in b), "https://mempool.space/api")
            root = base[:-4] if base.endswith("/api") else base
            d = json.loads(http_request(root + "/api/v1/prices", proxy))
            if fiat not in d:
                raise IOError("no %s price" % fiat)
            return float(d[fiat])
        if name == "coinbase":
            d = json.loads(http_request("https://api.coinbase.com/v2/prices/BTC-%s/spot" % fiat, proxy))
            return float(d["data"]["amount"])
        if name == "kraken":
            d = json.loads(http_request("https://api.kraken.com/0/public/Ticker?pair=XBT%s" % fiat, proxy))
            if d.get("error"):
                raise IOError("; ".join(d["error"]))
            return float(next(iter(d["result"].values()))["c"][0])
        raise ValueError("unknown price source %r" % name)

    def price(self, fiat, sources=None):
        """2.0: the median of the price sources that answer. With two or more answers they must agree
        within price_tolerance (2%), so one broken or tampered feed can't set the price."""
        names = [n.strip() for n in (self.store.setting("price_sources") or "mempool").split(",") if n.strip()]
        got, errors = {}, []
        for n in names:
            try:
                v = (sources[n](fiat) if sources else self._price_from(n, fiat))
                if v > 0:
                    got[n] = float(v)
            except Exception as e:
                errors.append("%s: %s" % (n, e))
        if not got:
            raise IOError("no price source answered (%s)" % "; ".join(errors))
        vals = sorted(got.values())
        tol = float(self.store.setting("price_tolerance") or 0.02)
        if len(vals) >= 2 and vals[-1] / vals[0] - 1 > tol:
            raise IOError("price sources disagree by more than %.0f%%: %s" % (
                tol * 100, ", ".join("%s %s" % (k, "{:,.0f}".format(v)) for k, v in got.items())))
        mid = len(vals) // 2
        self.last_prices = got
        return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


# =============================================================================
# 8. Payment watcher (background thread)
# =============================================================================

class Watcher(threading.Thread):
    daemon = True

    def __init__(self, store):
        super().__init__()
        self.store, self.ex = store, Explorer(store)
        self.wake = threading.Event()
        self.last_run, self.last_error, self.tip_height = 0, "", 0
        self.webhook_error, self.last_note = "", ""

    def run(self):
        while True:
            try:
                self.check_all()
                self.last_error = ""
            except Exception as e:
                self.last_error = str(e)
            try:
                self.deliver_pending()
            except Exception as e:
                self.webhook_error = "webhook: %s" % e
            self.last_run = int(time.time())
            self.wake.wait(max(15, int(self.store.setting("poll_seconds") or 60)))
            self.wake.clear()

    def check_all(self):
        now = int(time.time())
        rows = self.store.q(
            "SELECT * FROM invoices WHERE status IN ('pending','seen','underpaid') "
            "OR (status='expired' AND expires > ?) OR (status='paid' AND paid_at > ? AND confirmations < 6)",
            (now - 7 * 86400, now - 86400))
        if not rows:
            return
        self.tip_height = self.ex.tip()
        for inv in rows:
            self.check_one(inv)
            time.sleep(self.pause)  # be polite to the free API

    pause = 1.2

    def need_for(self, inv):
        """Confirmations required; 2.0: more for large payments if large_sats is set."""
        need = max(0, int(self.store.setting("confirmations") or 1))
        large = int(self.store.setting("large_sats") or 0)
        if large and inv["amount_sats"] >= large:
            need = max(need, int(self.store.setting("confirmations_large") or 3))
        return need

    @staticmethod
    def tally(txs, address, tip):
        """(sats seen in total, [(sats, confirmations) per transaction], txids) for one address."""
        seen, per, ids = 0, [], []
        for tx in txs:
            val = sum(o.get("value", 0) for o in tx.get("vout", []) if o.get("scriptpubkey_address") == address)
            if not val:
                continue
            ids.append(tx["txid"])
            seen += val
            st = tx.get("status", {})
            per.append((val, (tip - st["block_height"] + 1) if st.get("confirmed") else 0))
        return seen, per, ids

    def second_opinion(self, inv, need, ok):
        """2.0: before an invoice first becomes "paid", the other explorer must agree."""
        others = [b for b in self.ex.bases() if b != self.ex.last_base]
        if not others:
            return True, ""
        base = others[0]
        try:
            seen, per, _ = self.tally(self.ex.txs_from(base, inv["address"]), inv["address"], self.ex.tip_from(base))
        except Exception as e:
            return False, "second explorer unreachable (%s): waiting before marking paid" % e
        if ok(sum(v for v, c in per if c >= need)):
            return True, ""
        return False, "second explorer doesn't see the payment confirmed yet"

    def check_one(self, inv, need=None):
        need = self.need_for(inv) if need is None else need
        txs = self.ex.txs(inv["address"])
        now = int(time.time())
        seen, per, ids = self.tally(txs, inv["address"], self.tip_height)
        conf = sum(v for v, c in per if c >= need)
        target = inv["amount_sats"]
        ok = (lambda v: v > 0) if target == 0 else (lambda v: v >= target)
        if ok(conf):
            status = "paid"
        elif ok(seen):
            status = "seen"
        elif seen > 0:
            status = "underpaid"
        elif now > inv["expires"]:
            status = "expired"
        else:
            status = "pending"
        if status == "paid" and inv["status"] != "paid" and self.store.setting("dual_check") == "1":
            agree, note = self.second_opinion(inv, need, ok)
            if not agree:
                status = "seen" if ok(seen) else ("underpaid" if seen > 0 else inv["status"])
                self.last_note = note
        if inv["status"] == "paid" and status != "paid":
            status = "reversed" if seen == 0 else "seen"      # 2.0: never a quiet downgrade
        late = 1 if (seen > 0 and inv["status"] == "expired") or inv["late"] else 0
        paid_at = inv["paid_at"] or (now if status == "paid" else None)
        confs = [c for _, c in per]
        self.store.q("UPDATE invoices SET status=?, seen_sats=?, received_sats=?, confirmations=?, txids=?, "
                     "last_checked=?, paid_at=?, late=? WHERE id=?",
                     (status, seen, conf, min(confs) if confs else 0, ",".join(ids), now, paid_at, late, inv["id"]))
        if status != inv["status"]:
            self.notify(inv["id"], status)

    def notify(self, inv_id, status):
        """2.0: queue the notice; deliver_pending() sends it, and retries until the shop answers OK."""
        if not self.store.setting("webhook_url").strip():
            return
        self.store.q("UPDATE invoices SET notified=0, notify_status=?, notify_attempts=0, notify_next=? WHERE id=?",
                     (status, int(time.time()), inv_id))

    def deliver_pending(self, limit=20):
        url = self.store.setting("webhook_url").strip()
        if not url:
            return 0
        now, sent = int(time.time()), 0
        rows = self.store.q("SELECT * FROM invoices WHERE notified=0 AND notify_status!='' AND notify_next<=? "
                            "ORDER BY notify_next LIMIT ?", (now, limit))
        for inv in rows:
            body = json.dumps({"invoice": inv["id"], "status": inv["notify_status"], "time": now,
                               "received_sats": inv["received_sats"], "seen_sats": inv["seen_sats"],
                               "confirmations": inv["confirmations"], "late": bool(inv["late"]),
                               "label": inv["label"] or ""}).encode()
            sig = hmac.new(self.store.setting("webhook_secret").encode(), body, hashlib.sha256).hexdigest()
            try:
                http_request(url, "", "POST", body, {"Content-Type": "application/json", "X-Till-Signature": sig},
                             timeout=15)
                self.store.q("UPDATE invoices SET notified=1 WHERE id=? AND notify_status=?",
                             (inv["id"], inv["notify_status"]))
                sent += 1
                self.webhook_error = ""
            except Exception as e:
                n = inv["notify_attempts"] + 1
                self.store.q("UPDATE invoices SET notify_attempts=?, notify_next=? WHERE id=?",
                             (n, now + min(3600, 30 * 2 ** min(n, 7)), inv["id"]))
                self.webhook_error = "webhook: %s (retrying)" % e
        return sent

    def scan_first_unused(self, src, gap=20, limit=2000):
        """Find the index after the last used address (stops after `gap` unused in a row)."""
        last_used, i, unused = -1, 0, 0
        while unused < gap and i < limit:
            if self.ex.used(src.address(i)):
                last_used, unused = i, 0
            else:
                unused += 1
            i += 1
            time.sleep(0.4)
        return last_used + 1


# =============================================================================
# 9. Presentation helpers
# =============================================================================

E = html.escape


def fmt_btc(sats):
    return ("%.8f" % (sats / 1e8)).rstrip("0").rstrip(".") if sats else "0"


def fmt_sats(sats):
    return "{:,}".format(sats).replace(",", " ")


def chunk(addr):
    return " ".join(addr[i:i + 4] for i in range(0, len(addr), 4))


def bip21(inv, store):
    q = {}
    if inv["amount_sats"]:
        q["amount"] = fmt_btc(inv["amount_sats"])
    lbl = (store.setting("store_name") + (" - " + inv["label"] if inv["label"] else ""))[:60]
    q["label"] = lbl
    uri = "bitcoin:" + (inv["address"].upper() if inv["address"].startswith(("bc1", "tb1")) else inv["address"])
    return uri + "?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


STATUS_TEXT = {
    "pending": ("Waiting for payment", "wait"),
    "seen": ("Payment received, waiting for confirmation", "seen"),
    "underpaid": ("Partial payment received", "warn"),
    "paid": ("Paid", "ok"),
    "expired": ("Expired", "dead"),
    "reversed": ("Payment reversed - please contact the shop", "dead"),
}

GUILLOCHE = """<svg class="rosette" viewBox="-100 -100 200 200" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width=".35">%s</g></svg>""" % "".join(
    '<ellipse rx="92" ry="%d" transform="rotate(%d)"/>' % (34 + (k % 3) * 9, k * 12) for k in range(15))

CSS = r"""
:root{--ink:#0f2e29;--ink2:#163d36;--line:#2c5a51;--paper:#e4ecdf;--mute:#9db5ab;--brass:#d2ab55;--brass2:#f0d48e;--seal:#c4513f;--ok:#7fcf9a;
--serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,serif;--sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--ink);color:var(--paper);font:16px/1.55 var(--sans);
background-image:repeating-linear-gradient(115deg,transparent 0 6px,rgba(210,171,85,.035) 6px 7px),repeating-linear-gradient(65deg,transparent 0 9px,rgba(228,236,223,.025) 9px 10px)}
a{color:var(--brass2)}h1,h2,h3{font-family:var(--serif);font-weight:600;letter-spacing:.01em;margin:0 0 .4em}
h1{font-size:2rem;line-height:1.15}h2{font-size:1.35rem}h3{font-size:1.05rem}
.wrap{max-width:1040px;margin:0 auto;padding:24px 18px 64px}
header.top{display:flex;align-items:center;gap:14px;border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:22px;flex-wrap:wrap}
.mark{width:42px;height:42px;color:var(--brass)}.brand{font-family:var(--serif);font-size:1.4rem}.brand small{display:block;font:13px var(--sans);color:var(--mute)}
nav{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}nav a{color:var(--paper);text-decoration:none;padding:7px 12px;border:1px solid var(--line);border-radius:999px;font-size:14px}
nav a:hover,nav a:focus-visible{border-color:var(--brass);color:var(--brass2)}
.grid+.panel,.panel+.panel{margin-top:18px}
.grid{display:grid;gap:18px;grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}
.panel{background:var(--ink2);border:1px solid var(--line);border-radius:6px;padding:18px}
.panel.lead{border-color:var(--brass);box-shadow:inset 0 0 0 3px var(--ink2),inset 0 0 0 4px rgba(210,171,85,.35)}
label{display:block;font-size:14px;color:var(--mute);margin:12px 0 4px}
input,select,textarea{width:100%;background:#0b2521;color:var(--paper);border:1px solid var(--line);border-radius:4px;padding:10px;font:15px var(--sans)}
textarea{font-family:var(--mono);font-size:13px;min-height:90px}
input:focus,select:focus,textarea:focus,button:focus-visible,a:focus-visible{outline:2px solid var(--brass2);outline-offset:2px}
button,.btn{display:inline-block;background:var(--brass);color:#1b1607;border:0;border-radius:4px;padding:10px 16px;font:600 15px var(--sans);cursor:pointer;text-decoration:none;margin-top:14px}
button.ghost,.btn.ghost{background:transparent;color:var(--paper);border:1px solid var(--line)}
button:hover{filter:brightness(1.08)}
table{width:100%;border-collapse:collapse;font-size:14px}th{text-align:left;color:var(--mute);font-weight:500;border-bottom:1px solid var(--line);padding:8px 6px}
td{border-bottom:1px solid rgba(44,90,81,.5);padding:9px 6px;vertical-align:top}.scroll{overflow-x:auto}
.mono{font-family:var(--mono);font-size:13px;word-break:break-all}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12.5px;border:1px solid}
.pill.wait{color:var(--mute)}.pill.seen{color:var(--brass2)}.pill.ok{color:var(--ok)}.pill.warn{color:#f0a070}.pill.dead{color:#7f958c}
.alert{border-left:4px solid var(--seal);background:rgba(196,81,63,.12);padding:12px 14px;border-radius:0 4px 4px 0;margin:0 0 18px}
.note{border-left:4px solid var(--brass);background:rgba(210,171,85,.08);padding:12px 14px;border-radius:0 4px 4px 0;margin:0 0 18px}
.muted{color:var(--mute);font-size:14px}.addrlist li{font-family:var(--mono);font-size:13px;margin:3px 0;word-break:break-all}
.check{display:flex;gap:8px;align-items:flex-start;margin-top:12px;color:var(--paper)}.check input{width:auto;margin-top:4px}
/* checkout: the note */
.note-wrap{max-width:560px;margin:4vh auto;padding:0 14px}
.bill{position:relative;background:var(--ink2);border:1px solid var(--brass);border-radius:10px;padding:26px 22px 22px;overflow:hidden;
box-shadow:inset 0 0 0 6px var(--ink2),inset 0 0 0 7px rgba(210,171,85,.45),0 20px 60px rgba(0,0,0,.35)}
.rosette{position:absolute;width:360px;height:360px;right:-120px;top:-120px;color:var(--brass);opacity:.3;pointer-events:none}
.bill .store{font-family:var(--serif);font-size:1.05rem;color:var(--brass2)}
.bill .amt{font-family:var(--serif);font-size:2.6rem;line-height:1.1;margin:6px 0 2px;font-variant-numeric:tabular-nums}
.bill .amt small{font-size:1rem;color:var(--mute);font-family:var(--sans)}
.qr{background:#f3f6ee;border-radius:8px;padding:6px;width:min(100%,300px);margin:18px auto;display:block}
.qr svg{display:block;width:100%;height:auto}
.addr{font-family:var(--mono);font-size:15px;text-align:center;letter-spacing:.02em;word-spacing:.25em;margin:8px 0;line-height:1.7}
.row{display:flex;gap:8px;flex-wrap:wrap;justify-content:center}.row button,.row .btn{margin-top:6px}
.status{display:flex;align-items:center;gap:10px;justify-content:center;margin-top:16px;font-size:15px}
.dot{width:10px;height:10px;border-radius:50%;background:var(--mute)}
.dot.seen{background:var(--brass2)}.dot.ok{background:var(--ok)}.dot.warn{background:#f0a070}.dot.dead{background:#55706a}
@media (prefers-reduced-motion:no-preference){.dot.wait{animation:pulse 1.8s ease-in-out infinite}}
@keyframes pulse{50%{opacity:.25}}
.stamp{display:none;position:absolute;left:50%;top:44%;transform:translate(-50%,-50%) rotate(-12deg);border:3px solid var(--ok);color:var(--ok);
font:700 2.4rem var(--serif);padding:4px 18px;border-radius:6px;background:rgba(15,46,41,.85)}
.paid .stamp{display:block}.paid .qr{opacity:.25}
.foot{text-align:center;color:var(--mute);font-size:13px;margin-top:14px}
@media (max-width:520px){h1{font-size:1.6rem}.bill .amt{font-size:2.1rem}}
"""

MARK = ('<svg class="mark" viewBox="0 0 48 48" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2">'
        '<rect x="5" y="14" width="38" height="28" rx="3"/><path d="M12 14V9h24v5M16 26h16M16 33h10"/>'
        '<circle cx="35" cy="33" r="3"/></g></svg>')


def page(title, body, nonce, admin=True, store_name=""):
    nav = ('<nav><a href="/">Invoices</a><a href="/wallets">Wallets</a><a href="/settings">Settings</a></nav>'
           if admin else "")
    head = ('<header class="top">%s<div class="brand">Keyless Till<small>%s</small></div>%s</header>'
            % (MARK, "Watch-only. No private keys on this machine." if admin else E(store_name), nav)) if admin else ""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="referrer" content="no-referrer"><title>%s</title>'
            '<style nonce="%s">%s</style></head><body>%s%s%s</body></html>'
            % (E(title), nonce, CSS, '<div class="wrap">' if admin else "", head + body, "</div>" if admin else ""))


COPY_JS = """document.querySelectorAll('[data-copy]').forEach(function(b){b.addEventListener('click',function(){
navigator.clipboard.writeText(b.getAttribute('data-copy')).then(function(){var t=b.textContent;b.textContent='Copied';
setTimeout(function(){b.textContent=t},1400)})})});"""


# =============================================================================
# 10. HTTP handlers
# =============================================================================

class Base(http.server.BaseHTTPRequestHandler):
    server_version = "KeylessTill"
    sys_version = ""
    app = None  # set at startup

    def log_message(self, fmt, *args):  # never log bodies or query strings
        sys.stderr.write("[%s] %s %s\n" % (time.strftime("%H:%M:%S"), self.command, self.path.split("?")[0][:60]))

    def send(self, code, body, ctype="text/html; charset=utf-8", nonce="", extra=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self' data:; connect-src 'self'; "
                         "style-src 'nonce-%s'; script-src 'nonce-%s'; form-action 'self'; "
                         "base-uri 'none'; frame-ancestors 'none'" % (nonce or "x", nonce or "x"))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def body_bytes(self, limit=64_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("request too large")
        return self.rfile.read(n) if n else b""

    def form(self):
        return {k: v[0] for k, v in urllib.parse.parse_qs(self.body_bytes().decode("utf-8", "replace"),
                                                          keep_blank_values=True).items()}


def render_checkout(inv, store, nonce, admin=False):
    st_text, st_cls = STATUS_TEXT.get(inv["status"], ("", "wait"))
    amt = inv["amount_sats"]
    big = ("%s <small>BTC</small>" % fmt_btc(amt)) if amt else "Any amount"
    sub = ("%s sats" % fmt_sats(amt)) if amt else "Send what you like"
    if inv["fiat_note"]:
        sub += " &nbsp;≈ %s" % E(inv["fiat_note"])
    uri = bip21(inv, store)
    left = max(0, inv["expires"] - int(time.time()))
    body = """
<main class="note-wrap"><div class="bill %s" id="bill">%s
<div class="store">%s</div>%s
<div class="amt">%s</div><div class="muted">%s</div>
<div class="qr" role="img" aria-label="QR code for the payment">%s</div><div class="stamp">Paid</div>
<div class="addr" id="addr">%s</div>
<div class="row"><button data-copy="%s">Copy address</button>%s
<a class="btn ghost" href="%s">Open in wallet</a></div>
<div class="status" aria-live="polite"><span class="dot %s" id="dot"></span><span id="st">%s</span></div>
<div class="foot"><span id="timer" data-left="%d"></span><br>Check the first and last four characters in your wallet before sending.
This address is for this payment only.</div></div></main>
<script nonce="%s">%s
(function(){var t=document.getElementById('timer'),left=+t.dataset.left;
function tick(){if(left<=0){t.textContent='';return}var m=Math.floor(left/60),s=left%%60;t.textContent='Expires in '+m+':'+(s<10?'0':'')+s;left--}
tick();setInterval(tick,1000);
function poll(){fetch('%s',{cache:'no-store'}).then(function(r){return r.json()}).then(function(d){
document.getElementById('st').textContent=d.text;document.getElementById('dot').className='dot '+d.cls;
if(d.status==='paid'){document.getElementById('bill').classList.add('paid')}}).catch(function(){})}
setInterval(poll,10000);})();</script>
""" % ("paid" if inv["status"] == "paid" else "", GUILLOCHE, E(store.setting("store_name")),
       ('<h1>%s</h1>' % E(inv["label"])) if inv["label"] else "",
       big, sub, qr_svg(uri), E(chunk(inv["address"])), E(inv["address"]),
       ('<button class="ghost" data-copy="%s">Copy amount</button>' % fmt_btc(amt)) if amt else "",
       E(uri), st_cls, E(st_text), left, nonce, COPY_JS,
       ("/invoice/%s/status.json" if admin else "/pay/%s/status.json") % inv["id"])
    return body


def status_json(inv):
    t, c = STATUS_TEXT.get(inv["status"], ("", "wait"))
    if inv["status"] == "seen":
        t = "Payment seen - %d confirmation(s)" % inv["confirmations"]
    return json.dumps({"status": inv["status"], "text": t, "cls": c, "confirmations": inv["confirmations"],
                       "received_sats": inv["received_sats"], "seen_sats": inv["seen_sats"]})


class CheckoutHandler(Base):
    """Public face: can only show existing invoices. Cannot create, list or change anything."""

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        store = self.app.store
        m = re.fullmatch(r"/pay/([A-Za-z0-9_-]{24})(/status\.json)?", self.path.split("?")[0])
        if self.path == "/health":
            return self.send(200, "ok", "text/plain")
        if not m:
            return self.send(404, "Not found", "text/plain")
        inv = store.one("SELECT * FROM invoices WHERE id=?", (m.group(1),))
        if not inv:
            return self.send(404, "Invoice not found", "text/plain")
        if m.group(2):
            return self.send(200, status_json(inv), "application/json")
        nonce = secrets.token_urlsafe(12)
        self.send(200, page("Pay " + store.setting("store_name"), render_checkout(inv, store, nonce), nonce,
                            admin=False, store_name=store.setting("store_name")), nonce=nonce)

    def do_POST(self):
        self.send(405, "Method not allowed", "text/plain")


class AdminHandler(Base):
    """Private face: bound to 127.0.0.1. Protected against CSRF and DNS rebinding."""

    def guard(self):
        host = (self.headers.get("Host") or "").lower()
        if host not in self.app.admin_hosts:
            self.send(403, "Forbidden host", "text/plain")
            return False
        return True

    def csrf_ok(self, f):
        return hmac.compare_digest(f.get("csrf", ""), self.app.csrf)

    def api_ok(self):
        a = self.headers.get("Authorization", "")
        return a.startswith("Bearer ") and hmac.compare_digest(a[7:].strip(), self.app.store.setting("api_token"))

    # ---------------- GET ----------------
    def do_GET(self):
        if not self.guard():
            return
        p = self.path.split("?")[0]
        try:
            if p == "/":
                return self.dash()
            if p == "/wallets":
                return self.wallets()
            if p == "/settings":
                return self.settings()
            m = re.fullmatch(r"/invoice/([A-Za-z0-9_-]{24})(/status\.json)?", p)
            if m:
                inv = self.app.store.one("SELECT * FROM invoices WHERE id=?", (m.group(1),))
                if not inv:
                    return self.send(404, "Not found", "text/plain")
                if m.group(2):
                    return self.send(200, status_json(inv), "application/json")
                return self.invoice_view(inv)
            if p == "/api/health":
                if not self.api_ok():
                    return self.send(401, '{"error":"bad token"}', "application/json")
                return self.send(200, json.dumps(self.api_health()), "application/json")
            m = re.fullmatch(r"/api/invoice/([A-Za-z0-9_-]{24})/qr\.svg", p)
            if m:
                if not self.api_ok():
                    return self.send(401, '{"error":"bad token"}', "application/json")
                inv = self.app.store.one("SELECT * FROM invoices WHERE id=?", (m.group(1),))
                if not inv:
                    return self.send(404, '{"error":"not found"}', "application/json")
                return self.send(200, qr_svg(bip21(inv, self.app.store)), "image/svg+xml")
            m = re.fullmatch(r"/api/invoice/([A-Za-z0-9_-]{24})", p)
            if m:
                if not self.api_ok():
                    return self.send(401, '{"error":"bad token"}', "application/json")
                inv = self.app.store.one("SELECT * FROM invoices WHERE id=?", (m.group(1),))
                if not inv:
                    return self.send(404, '{"error":"not found"}', "application/json")
                return self.send(200, json.dumps(self.api_inv(inv)), "application/json")
            self.send(404, "Not found", "text/plain")
        except Exception as e:
            self.send(500, "Error: %s" % E(str(e)), "text/plain")

    def shell(self, title, body, extra_js=""):
        n = secrets.token_urlsafe(12)
        js = '<script nonce="%s">%s%s</script>' % (n, COPY_JS, extra_js)
        self.send(200, page(title, body + js, n), nonce=n)

    def hidden(self):
        return '<input type="hidden" name="csrf" value="%s">' % self.app.csrf

    def dash(self, msg=""):
        s, w = self.app.store, self.app.watcher
        wallets = s.q("SELECT * FROM wallets WHERE archived=0 ORDER BY id")
        invs = s.q("SELECT i.*, w.name AS wname FROM invoices i JOIN wallets w ON w.id=i.wallet_id "
                   "ORDER BY created DESC LIMIT 200")
        alerts = ""
        if not wallets:
            alerts += '<div class="note">Add a wallet first. You only need its public key. <a href="/wallets">Add a wallet</a></div>'
        if w.last_error:
            alerts += '<div class="alert">Payment checking problem: %s</div>' % E(w.last_error)
        if w.webhook_error:
            alerts += '<div class="alert">%s</div>' % E(w.webhook_error)
        if w.last_note:
            alerts += '<div class="note">%s</div>' % E(w.last_note)
        for wr in wallets:  # gap-limit warning
            tail = s.q("SELECT status FROM invoices WHERE wallet_id=? ORDER BY idx DESC LIMIT 25", (wr["id"],))
            streak = 0
            for r in tail:
                if r["status"] in ("pending", "expired"):
                    streak += 1
                else:
                    break
            if streak >= 15:
                alerts += ('<div class="alert">%d unpaid addresses in a row on “%s”. Your wallet app normally stops '
                           'looking after 20 unused addresses. Raise its gap limit (Sparrow: wallet Settings, Advanced; '
                           'Electrum console: wallet.change_gap_limit(200)) so late payments still show up.</div>'
                           % (streak, E(wr["name"])))
        opts = "".join('<option value="%d">%s</option>' % (r["id"], E(r["name"])) for r in wallets)
        rows = "".join(
            '<tr><td>%s<br><span class="muted">%s</span></td><td>%s</td><td class="mono">%s<br><span class="muted">#%d %s</span></td>'
            '<td><span class="pill %s">%s</span>%s</td><td><a href="/invoice/%s">Open</a></td></tr>'
            % (time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"])), E(r["label"] or ""),
               (fmt_btc(r["amount_sats"]) + " BTC") if r["amount_sats"] else "any",
               E(r["address"]), r["idx"], E(r["wname"]), STATUS_TEXT[r["status"]][1],
               E(r["status"]), " late" if r["late"] else "", r["id"]) for r in invs)
        last = time.strftime("%H:%M:%S", time.localtime(w.last_run)) if w.last_run else "not yet"
        body = """%s%s
<div class="grid"><section class="panel lead"><h2>New payment request</h2>
<form method="post" action="/invoices/new">%s
<label for="w">Pay into</label><select id="w" name="wallet">%s</select>
<label for="amt">Amount</label><input id="amt" name="amount" placeholder="e.g. 0.0015 or 25000 sats or 40 CAD" autocomplete="off">
<label for="lbl">Customer or order (shown to the customer)</label><input id="lbl" name="label" maxlength="80">
<label for="memo">Private note (only you see this)</label><input id="memo" name="memo" maxlength="200">
<button type="submit">Create payment request</button></form></section>
<section class="panel"><h2>Status</h2><p class="muted">Last check %s · block height %s</p>
<form method="post" action="/refresh">%s<button class="ghost" type="submit">Check payments now</button></form>
<p class="muted">Amounts: plain numbers are BTC; add “sats” for satoshis or a currency code such as CAD or USD for a live conversion.</p></section></div>
<section class="panel"><h2>Payment requests</h2><div class="scroll"><table>
<tr><th>Created</th><th>Amount</th><th>Address</th><th>Status</th><th></th></tr>%s</table></div>
%s</section>""" % (msg, alerts, self.hidden(), opts, last, w.tip_height or "?", self.hidden(), rows,
                   "" if invs else '<p class="muted">No payment requests yet.</p>')
        self.shell("Keyless Till", body)

    def invoice_view(self, inv):
        s = self.app.store
        link = s.setting("public_base_url").rstrip("/") + "/pay/" + inv["id"]
        n = secrets.token_urlsafe(12)
        info = ('<div class="wrap"><section class="panel"><h2>Customer link</h2><p class="mono">%s</p>'
                '<button data-copy="%s">Copy customer link</button> <a class="btn ghost" href="/">Back</a>'
                '<p class="muted">Address index %d · seen %s sats · confirmed %s sats · %d conf · %s</p>'
                '<p class="muted">Private note: %s</p></section></div>'
                % (E(link), E(link), inv["idx"], fmt_sats(inv["seen_sats"]), fmt_sats(inv["received_sats"]),
                   inv["confirmations"], E(inv["txids"] or "no transactions yet"), E(inv["memo"] or "-")))
        body = render_checkout(inv, s, n, admin=True) + info
        self.send(200, page("Invoice", body, n, admin=False, store_name=s.setting("store_name")), nonce=n)

    def wallets(self, msg="", preview=""):
        s = self.app.store
        rows = "".join('<tr><td>%s</td><td>%s</td><td class="mono">%s</td><td>%d</td></tr>'
                       % (E(r["name"]), SCRIPT_NAMES.get(r["script"], r["script"]), E(r["descriptor"]), r["next_index"])
                       for r in s.q("SELECT * FROM wallets WHERE archived=0 ORDER BY id"))
        body = """%s<div class="grid"><section class="panel lead"><h2>Add a watch-only wallet</h2>
<div class="note">Paste the wallet's <b>public</b> key: a zpub, ypub, xpub or an output descriptor. Never paste recovery words or anything ending in “prv”. This app refuses them.</div>
<form method="post" action="/wallets/preview">%s
<label for="nm">Name</label><input id="nm" name="name" maxlength="60" placeholder="Shop wallet" required>
<label for="xp">Public key or descriptor</label><textarea id="xp" name="xpub" required spellcheck="false" autocapitalize="off"></textarea>
<label for="sc">Address type (only matters for a plain xpub)</label><select id="sc" name="script">
<option value="">Automatic</option><option value="wpkh">Native SegWit (bc1q…)</option><option value="tr">Taproot (bc1p…)</option>
<option value="sh-wpkh">Nested SegWit (3…)</option><option value="pkh">Legacy (1…)</option></select>
<button type="submit">Preview addresses</button></form></section>%s</div>
<section class="panel"><h2>Wallets</h2><div class="scroll"><table><tr><th>Name</th><th>Type</th><th>Descriptor</th><th>Next index</th></tr>%s</table></div></section>
""" % (msg, self.hidden(), preview, rows or '<tr><td colspan="4" class="muted">None yet.</td></tr>')
        self.shell("Wallets", body)

    def settings(self, msg=""):
        s = self.app.store
        f = lambda k, label, hint="": ('<label for="%s">%s</label><input id="%s" name="%s" value="%s">%s'
                                       % (k, label, k, k, E(s.setting(k)), '<p class="muted">%s</p>' % hint if hint else ""))
        body = """%s<div class="grid"><section class="panel"><h2>Settings</h2><form method="post" action="/settings">%s
%s%s%s%s%s%s%s%s%s<h3>Added in 2.0</h3>%s%s%s%s%s<button type="submit">Save settings</button></form></section>
<section class="panel"><h2>Connect your website</h2><p class="muted">Your site's server calls this machine to create payment requests.</p>
<label>API token</label><p class="mono">%s</p><button data-copy="%s">Copy token</button>
<label>Webhook signing secret</label><p class="mono">%s</p>
<pre class="mono">curl -X POST http://127.0.0.1:%d/api/invoice \\
 -H "Authorization: Bearer TOKEN" \\
 -d '{"amount":"0.001","label":"Order 42"}'</pre></section></div>""" % (
            msg, self.hidden(),
            f("store_name", "Store name"),
            f("public_base_url", "Public checkout address", "Where customers reach the checkout port, e.g. https://pay.example.com or your .onion"),
            f("api_base", "Block explorer API", "Esplora-compatible. Your own mempool server later, if you like."),
            f("api_fallback", "Fallback API"),
            f("socks_proxy", "Tor / SOCKS5 proxy", "127.0.0.1:9050 sends every lookup through Tor. Blank = direct."),
            f("confirmations", "Confirmations required"),
            f("expiry_minutes", "Payment window (minutes)"),
            f("poll_seconds", "Check every (seconds)"),
            f("webhook_url", "Webhook URL (optional)", "Receives a signed POST whenever a payment changes status. Retried until it answers OK."),
            f("dual_check", "Second explorer must agree before paid (1 = yes, 0 = no)"),
            f("large_sats", "A large payment is at least (sats, 0 = no tier)"),
            f("confirmations_large", "Confirmations for a large payment"),
            f("price_sources", "Price sources", "Any of mempool, coinbase, kraken, separated by commas. Two or more must agree."),
            f("price_tolerance", "Price sources must agree within", "0.02 = 2%"),
            E(s.setting("api_token")), E(s.setting("api_token")), E(s.setting("webhook_secret")), self.app.admin_port)
        self.shell("Settings", body)

    # ---------------- POST ----------------
    def do_POST(self):
        if not self.guard():
            return
        p = self.path.split("?")[0]
        try:
            if p == "/api/invoice":
                return self.api_create()
            f = self.form()
            if not self.csrf_ok(f):
                return self.send(403, "Form expired - reload the page", "text/plain")
            if p == "/invoices/new":
                return self.create(f)
            if p == "/wallets/preview":
                return self.preview(f)
            if p == "/wallets/add":
                return self.add_wallet(f)
            if p == "/refresh":
                self.app.watcher.wake.set()
                return self.redirect("/")
            if p == "/settings":
                return self.save_settings(f)
            self.send(404, "Not found", "text/plain")
        except Exception as e:
            self.send(500, "Error: %s" % E(str(e)), "text/plain")

    def redirect(self, to):
        self.send_response(303)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def parse_amount(self, text):
        t = (text or "").strip().replace(",", "").upper()
        if not t:
            return 0, ""
        m = re.fullmatch(r"([0-9]*\.?[0-9]+)\s*([A-Z]{3,4})?", t)
        if not m:
            raise ValueError("amount not understood")
        v, unit = m.group(1), m.group(2) or "BTC"
        if unit in ("SAT", "SATS"):
            return int(float(v)), ""
        if unit == "BTC":
            sats = int(round(float(v) * 1e8))
            if sats > 21_000_000 * 10 ** 8:
                raise ValueError("amount too large")
            return sats, ""
        price = self.app.watcher.ex.price(unit)
        sats = int(round(float(v) / price * 1e8))
        return sats, "%s %s (at %s %s/BTC)" % (v, unit, "{:,.0f}".format(price), unit)

    def create(self, f):
        sats, fiat = self.parse_amount(f.get("amount"))
        if sats and sats < 546:
            raise ValueError("amount below the dust limit (546 sats)")
        inv = self.app.store.new_invoice(int(f.get("wallet") or 0), sats, f.get("label", "")[:80],
                                         f.get("memo", "")[:200], fiat,
                                         int(self.app.store.setting("expiry_minutes") or 60))
        self.redirect("/invoice/" + inv)

    def api_inv(self, inv):
        s = self.app.store
        w = s.one("SELECT network FROM wallets WHERE id=?", (inv["wallet_id"],))
        return {"id": inv["id"], "address": inv["address"], "amount_sats": inv["amount_sats"],
                "status": inv["status"], "confirmations": inv["confirmations"],
                "received_sats": inv["received_sats"], "uri": bip21(inv, s),
                "checkout_url": s.setting("public_base_url").rstrip("/") + "/pay/" + inv["id"],
                "expires": inv["expires"],
                # 2.0
                "seen_sats": inv["seen_sats"], "late": bool(inv["late"]), "label": inv["label"] or "",
                "txids": [t for t in (inv["txids"] or "").split(",") if t], "fiat_note": inv["fiat_note"] or "",
                "created": inv["created"], "paid_at": inv["paid_at"], "network": w["network"] if w else "",
                "required_confirmations": self.app.watcher.need_for(inv)}

    def api_health(self):
        s, w = self.app.store, self.app.watcher
        poll = int(s.setting("poll_seconds") or 60)
        fresh = bool(w.last_run) and time.time() - w.last_run < max(180, 3 * poll)
        wallet = s.one("SELECT network FROM wallets WHERE archived=0 ORDER BY id")
        return {"version": VERSION, "running": bool(w.is_alive() and (fresh or not w.last_run)),
                "last_run": w.last_run, "last_error": w.last_error, "note": w.last_note,
                "tip_height": w.tip_height, "network": wallet["network"] if wallet else "",
                "wallets": s.one("SELECT COUNT(*) AS n FROM wallets WHERE archived=0")["n"],
                "open_invoices": s.one("SELECT COUNT(*) AS n FROM invoices WHERE status IN "
                                       "('pending','seen','underpaid')")["n"],
                "webhook": {"set": bool(s.setting("webhook_url").strip()), "error": w.webhook_error,
                            "waiting": s.one("SELECT COUNT(*) AS n FROM invoices WHERE notified=0 AND "
                                             "notify_status!=''")["n"]},
                "dual_check": s.setting("dual_check") == "1", "confirmations": int(s.setting("confirmations") or 1),
                "price_sources": s.setting("price_sources")}

    def api_create(self):
        if not self.api_ok():
            return self.send(401, '{"error":"bad token"}', "application/json")
        try:
            d = json.loads(self.body_bytes() or b"{}")
            s = self.app.store
            wid = d.get("wallet") or (s.one("SELECT id FROM wallets WHERE archived=0 ORDER BY id") or {"id": 0})["id"]
            sats, fiat = self.parse_amount(str(d.get("amount", "")))
            inv_id = s.new_invoice(int(wid), sats, str(d.get("label", ""))[:80], str(d.get("memo", ""))[:200],
                                   fiat, int(s.setting("expiry_minutes") or 60))
            self.send(201, json.dumps(self.api_inv(s.one("SELECT * FROM invoices WHERE id=?", (inv_id,)))),
                      "application/json")
        except Exception as e:
            self.send(400, json.dumps({"error": str(e)}), "application/json")

    def _src(self, f):
        return WalletSource(f.get("xpub", ""), f.get("script", ""))

    def preview(self, f):
        try:
            src = self._src(f)
        except PrivateMaterial as e:
            return self.wallets('<div class="alert"><b>Stopped: that was %s.</b> Nothing was saved. '
                                'Anyone who sees it can take your bitcoin. If you pasted it anywhere online or into a '
                                'shared machine, move your funds to a new wallet.</div>' % E(str(e)))
        except Exception as e:
            return self.wallets('<div class="alert">Could not read that key: %s</div>' % E(str(e)))
        addrs = "".join("<li>%d &nbsp; %s</li>" % (i, E(src.address(i))) for i in range(5))
        amb = ('<div class="note">A plain xpub doesn\'t say which address type it uses. I assumed %s. '
               'If the addresses below don\'t match your wallet, pick another type and preview again.</div>'
               % SCRIPT_NAMES[src.script]) if src.ambiguous else ""
        prev = """<section class="panel"><h2>Check these against your wallet</h2>%s
<p class="muted">%s · %s · key fingerprint %s</p><ol class="addrlist" start="0">%s</ol>
<form method="post" action="/wallets/add">%s<input type="hidden" name="name" value="%s">
<input type="hidden" name="xpub" value="%s"><input type="hidden" name="script" value="%s">
<label for="start">Start at address index</label><input id="start" name="start" value="0" inputmode="numeric">
<label class="check"><input type="checkbox" name="scan" value="1" checked> Skip addresses this wallet already used (looks them up on the block explorer)</label>
<label class="check"><input type="checkbox" name="confirm" value="1" required> Address 0 above matches the first receive address in my wallet app</label>
<button type="submit">Add wallet</button></form></section>""" % (
            amb, SCRIPT_NAMES[src.script], "mainnet" if src.network == "main" else "TESTNET",
            src.xpub.fingerprint(), addrs, self.hidden(), E(f.get("name", "")), E(f.get("xpub", "")), E(src.script))
        self.wallets(preview=prev)

    def add_wallet(self, f):
        if f.get("confirm") != "1":
            return self.wallets('<div class="alert">Confirm that the addresses match before adding.</div>')
        src = self._src(f)
        start = max(0, int(f.get("start") or 0))
        if f.get("scan") == "1":
            try:
                start = max(start, self.app.watcher.scan_first_unused(src))
            except Exception as e:
                return self.wallets('<div class="alert">Could not scan for used addresses (%s). '
                                    'Untick the scan box and enter a start index instead.</div>' % E(str(e)))
        try:
            self.app.store.add_wallet(f.get("name", "Wallet")[:60] or "Wallet", src, start)
        except sqlite3.IntegrityError:
            return self.wallets('<div class="alert">That wallet is already added.</div>')
        self.redirect("/wallets")

    def save_settings(self, f):
        s = self.app.store
        for k in DEFAULT_SETTINGS:
            if k in f:
                v = f[k].strip()
                if k in ("confirmations", "expiry_minutes", "poll_seconds", "large_sats", "confirmations_large") \
                        and not v.isdigit():
                    return self.settings('<div class="alert">%s must be a whole number.</div>' % k)
                if k in ("api_base", "api_fallback", "webhook_url", "public_base_url") and v and \
                        not re.match(r"^https?://", v):
                    return self.settings('<div class="alert">%s must start with http:// or https://</div>' % k)
                if k == "dual_check" and v not in ("0", "1"):
                    return self.settings('<div class="alert">dual_check must be 1 or 0.</div>')
                if k == "price_sources" and not re.fullmatch(r"(mempool|coinbase|kraken)(,(mempool|coinbase|kraken))*",
                                                           v.replace(" ", "")):
                    return self.settings('<div class="alert">Price sources: mempool, coinbase and/or kraken.</div>')
                if k == "price_tolerance":
                    try:
                        if not 0 < float(v) < 0.5:
                            raise ValueError
                    except ValueError:
                        return self.settings('<div class="alert">Price tolerance must be a fraction like 0.02.</div>')
                if k == "socks_proxy" and v and not re.fullmatch(r"[\w.\-]+:\d{2,5}", v):
                    return self.settings('<div class="alert">Proxy must look like 127.0.0.1:9050</div>')
                s.set_setting(k, v)
        self.app.watcher.wake.set()
        self.settings('<div class="note">Settings saved.</div>')


# =============================================================================
# 11. Self-test against published BIP test vectors
# =============================================================================

def selftest():
    ok = True

    def check(name, got, want):
        nonlocal ok
        good = got == want
        ok &= good
        print(("  PASS " if good else "  FAIL ") + name + ("" if good else "\n       got  %s\n       want %s" % (got, want)))

    # Every key and address below is a published test value, not a real wallet: the BIP44/49/84/86
    # vectors for the well-known "abandon ... about" test mnemonic, and a WIF for private key 1.
    print("Keyless Till self-test")
    check("ripemd160('')", _ripemd160_pure(b"").hex(), "9c1185a5c5e9fc54612808977ee8f548b2258d31")
    check("ripemd160('abc')", _ripemd160_pure(b"abc").hex(), "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc")
    v84 = "zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2oz2AGutZYs"
    s = WalletSource(v84)
    check("BIP84 receive 0", s.address(0), "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu")
    check("BIP84 receive 1", s.address(1), "bc1qnjg0jd8228aq7egyzacy8cys3knf9xvrerkf9g")
    v49 = "ypub6Ww3ibxVfGzLrAH1PNcjyAWenMTbbAosGNB6VvmSEgytSER9azLDWCxoJwW7Ke7icmizBMXrzBx9979FfaHxHcrArf3zbeJJJUZPf663zsP"
    check("BIP49 receive 0", WalletSource(v49).address(0), "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf")
    v44 = "xpub6BosfCnifzxcFwrSzQiqu2DBVTshkCXacvNsWGYJVVhhawA7d4R5WSWGFNbi8Aw6ZRc1brxMyWMzG3DSSSSoekkudhUd9yLb6qx39T9nMdj"
    check("BIP44 receive 0", WalletSource(v44, "pkh").address(0), "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA")
    v86 = "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ"
    check("BIP86 receive 0", WalletSource("tr([73c5da0a/86'/0'/0']%s/0/*)" % v86).address(0),
          "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr")
    check("descriptor <0;1>", WalletSource("wpkh([73c5da0a/84h/0h/0h]%s/<0;1>/*)#abcd" % v84).address(0),
          "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu")
    for bad in ("abandon " * 11 + "about",
                "xprv9s21ZrQH143K3GJpoapnV8SFfukcVBSfeCficPSGfubmSFDxo1kuHnLisriDvSnRRuL2Qrg5ggqHKNVpxR86QEC8w35uxmGoggxtQTPvfUu",
                "KwDiBf89QgGbjEhKnhXJuH7LrciVrZi3qYjgd9M7rFU73sVHnoWn"):
        try:
            WalletSource(bad)
            check("refuses private material", "accepted", "refused")
        except PrivateMaterial:
            check("refuses private material", "refused", "refused")
        except ValueError:
            check("refuses private material", "value error", "refused")
    m = qr_matrix("bitcoin:BC1QCR8TE4KR609GCAWUTMRZA0J4XV80JY8Z306FYU?amount=0.001")
    check("QR builds", len(m) in (21 + 4 * k for k in range(13)), True)
    print("ALL PASS" if ok else "SOME TESTS FAILED - do not use for real payments")
    return ok


# =============================================================================
# 11b. 2.0: offline tests of the watcher, webhooks, prices and the database upgrade
# =============================================================================

class _FakeExplorer:
    """Two pretend explorers, A and B, each with its own view of the chain."""

    def __init__(self):
        self.view = {"A": {"tip": 100, "txs": {}}, "B": {"tip": 100, "txs": {}}}
        self.last_base, self.last_prices = "A", {}

    def bases(self):
        return ["A", "B"]

    def tip(self):
        return self.view["A"]["tip"]

    def txs(self, addr):
        self.last_base = "A"
        return list(self.view["A"]["txs"].get(addr, []))

    def tip_from(self, base):
        return self.view[base]["tip"]

    def txs_from(self, base, addr):
        return list(self.view[base]["txs"].get(addr, []))

    def pay(self, addr, sats, height=None, where=("A", "B"), txid=None):
        tx = {"txid": txid or secrets.token_hex(32), "vout": [{"value": sats, "scriptpubkey_address": addr}],
              "status": {"confirmed": height is not None, "block_height": height or 0}}
        for w in where:
            self.view[w]["txs"].setdefault(addr, []).append(tx)
        return tx


def run_tests():
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("  PASS " if cond else "  FAIL ") + name)

    zpub = ("zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2"
            "oz2AGutZYs")
    tmp = tempfile.mkdtemp()

    # a version 1.0 database gains the 2.0 columns in place, keeping its rows
    old = os.path.join(tmp, "v1.db")
    db = sqlite3.connect(old)
    db.executescript("""CREATE TABLE invoices(id TEXT PRIMARY KEY, wallet_id INTEGER NOT NULL, idx INTEGER NOT NULL,
        address TEXT NOT NULL UNIQUE, amount_sats INTEGER NOT NULL, label TEXT, memo TEXT, fiat_note TEXT,
        status TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL, received_sats INTEGER NOT NULL DEFAULT 0,
        seen_sats INTEGER NOT NULL DEFAULT 0, confirmations INTEGER NOT NULL DEFAULT 0, txids TEXT NOT NULL DEFAULT '',
        last_checked INTEGER NOT NULL DEFAULT 0, paid_at INTEGER, late INTEGER NOT NULL DEFAULT 0,
        notified INTEGER NOT NULL DEFAULT 0);
        INSERT INTO invoices(id,wallet_id,idx,address,amount_sats,status,created,expires)
        VALUES('old', 1, 0, 'bc1qold', 1000, 'paid', 1, 2);""")
    db.commit()
    db.close()
    st_old = Store(old)
    cols = {r[1] for r in st_old.db.execute("PRAGMA table_info(invoices)").fetchall()}
    check("a 1.0 database is upgraded in place", {"notify_status", "notify_attempts", "notify_next"} <= cols
          and st_old.one("SELECT status FROM invoices WHERE id='old'")["status"] == "paid")

    store = Store(os.path.join(tmp, "till.db"))
    src = WalletSource(zpub)
    wid = store.add_wallet("test", src, 0)
    w = Watcher(store)
    w.ex, w.pause = _FakeExplorer(), 0
    fx = w.ex

    def inv(sats, minutes=60):
        i = store.new_invoice(wid, sats, "TEST", "", "", minutes)
        return store.one("SELECT * FROM invoices WHERE id=?", (i,))

    def status(i):
        return store.one("SELECT * FROM invoices WHERE id=?", (i["id"],))

    a = inv(50000)
    w.check_all()
    check("no payment yet: pending", status(a)["status"] == "pending")
    fx.pay(a["address"], 50000)
    w.check_all()
    check("payment in the mempool: seen", status(a)["status"] == "seen")
    tx = fx.view["A"]["txs"][a["address"]][0]
    tx["status"] = {"confirmed": True, "block_height": 100}
    fx.view["B"]["txs"][a["address"]] = []
    w.check_all()
    check("confirmed on one explorer only: still seen (second explorer must agree)", status(a)["status"] == "seen")
    fx.view["B"]["txs"][a["address"]] = [tx]
    w.check_all()
    check("both explorers agree: paid", status(a)["status"] == "paid")
    fx.view["A"]["txs"][a["address"]] = []
    w.check_all()
    check("a paid payment that disappears: reversed, not quietly downgraded", status(a)["status"] == "reversed")

    b = inv(50000)
    fx.pay(b["address"], 30000, height=100)
    w.check_all()
    check("too little: underpaid", status(b)["status"] == "underpaid")
    fx.pay(b["address"], 20000, height=100)
    w.check_all()
    check("the rest arrives: paid", status(b)["status"] == "paid" and status(b)["received_sats"] == 50000)

    c = inv(50000, minutes=0)
    store.q("UPDATE invoices SET expires=? WHERE id=?", (int(time.time()) - 10, c["id"]))
    w.check_all()
    check("nothing paid in time: expired", status(c)["status"] == "expired")
    fx.pay(c["address"], 50000, height=100)
    w.check_all()
    check("paid after expiry: marked late", status(c)["late"] == 1 and status(c)["status"] == "paid")

    store.set_setting("large_sats", "40000")
    store.set_setting("confirmations_large", "3")
    d = inv(60000)
    fx.pay(d["address"], 60000, height=100)
    w.check_all()
    check("a large payment with 1 confirmation: still seen", status(d)["status"] == "seen")
    fx.view["A"]["tip"] = fx.view["B"]["tip"] = 102
    w.check_all()
    check("a large payment with 3 confirmations: paid", status(d)["status"] == "paid")
    store.set_setting("large_sats", "0")

    # webhooks: queued, signed, retried until the shop answers OK
    got = []

    class Shop(http.server.BaseHTTPRequestHandler):
        fails = [1]

        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            got.append((body, self.headers.get("X-Till-Signature")))
            code = 500 if Shop.fails and Shop.fails.pop() else 200
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()
    srv = Threaded(("127.0.0.1", 0), Shop)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    store.set_setting("webhook_url", "http://127.0.0.1:%d/hook" % srv.server_address[1])
    e = inv(50000)
    fx.pay(e["address"], 50000)
    w.check_all()
    w.deliver_pending()
    row = status(e)
    check("the first webhook fails: kept for a retry later", row["notified"] == 0 and row["notify_attempts"] == 1
          and row["notify_next"] > int(time.time()))
    store.q("UPDATE invoices SET notify_next=0 WHERE id=?", (e["id"],))
    w.deliver_pending()
    body, sig = got[-1]
    good_sig = hmac.compare_digest(sig, hmac.new(store.setting("webhook_secret").encode(), body,
                                                 hashlib.sha256).hexdigest())
    check("the retry is delivered, signed, with amounts and a timestamp", status(e)["notified"] == 1 and good_sig
          and json.loads(body)["seen_sats"] == 50000 and json.loads(body)["time"] > 0)
    srv.shutdown()

    # prices: the median of the answers, which must agree
    ex = Explorer(store)
    check("prices that agree: the median is used",
          ex.price("CAD", {"mempool": lambda f: 140000.0, "coinbase": lambda f: 140600.0, "kraken": lambda f: 141100.0})
          == 140600.0)
    try:
        ex.price("CAD", {"mempool": lambda f: 140000.0, "coinbase": lambda f: 154000.0, "kraken": lambda f: 1 / 0})
        check("prices that disagree are refused", False)
    except IOError:
        check("prices that disagree are refused", True)

    def down(f):
        raise IOError("down")
    check("one source down: the others are enough",
          ex.price("CAD", {"mempool": down, "coinbase": lambda f: 140000.0, "kraken": lambda f: 140700.0}) == 140350.0)

    # the API's view of an invoice and of the watcher
    app = App()
    app.store, app.watcher, app.admin_port = store, w, 8088
    h = AdminHandler.__new__(AdminHandler)
    h.app = app
    j = h.api_inv(status(b))
    hl = h.api_health()
    check("the invoice API reports network, transactions and confirmations needed",
          j["network"] == "main" and len(j["txids"]) == 2 and j["required_confirmations"] == 1)
    check("the health API reports the watcher and webhooks", hl["version"] == VERSION and "webhook" in hl)
    check("the QR code is a valid SVG", qr_svg(j["uri"]).startswith("<svg"))
    print("ALL PASS" if ok else "SOME TESTS FAILED")
    return ok


def install_service(data_dir, remove=False):
    """2.0 (macOS): a LaunchAgent that starts Keyless Till when you log in and restarts it if it stops."""
    import plistlib
    label = "ca.earthlight.keylesstill"
    path = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % label)
    if remove:
        if os.path.exists(path):
            os.remove(path)
        print("Removed %s\nAlso run:  launchctl unload -w %s" % (path, path))
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        if getattr(sys, "frozen", False):   # packaged app: the executable is the program itself
            prog = [sys.executable, "--data-dir", data_dir]
        else:
            prog = [sys.executable, os.path.abspath(__file__), "--data-dir", data_dir]
        plistlib.dump({"Label": label, "ProgramArguments": prog,
                       "RunAtLoad": True, "KeepAlive": True,
                       "StandardOutPath": os.path.join(data_dir, "till.log"),
                       "StandardErrorPath": os.path.join(data_dir, "till.log")}, fh)
    print("Wrote %s\nStart it now (and at every login):\n  launchctl load -w %s" % (path, path))


# =============================================================================
# 12. Startup
# =============================================================================

class Threaded(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class App:
    pass


def main():
    ap = argparse.ArgumentParser(description="Keyless Till - watch-only Bitcoin payment server")
    ap.add_argument("--version", action="version", version="Keyless Till " + VERSION)
    ap.add_argument("--data-dir", default=os.path.expanduser("~/.keyless_till"))
    ap.add_argument("--admin-port", type=int, default=8088)
    ap.add_argument("--checkout-port", type=int, default=8089)
    ap.add_argument("--checkout-bind", default="127.0.0.1",
                    help="interface for the public checkout (keep 127.0.0.1 behind a reverse proxy or Tor)")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--test", action="store_true", help="2.0: offline tests of the watcher, webhooks and prices")
    ap.add_argument("--install-service", action="store_true", help="2.0 (macOS): start with your Mac")
    ap.add_argument("--uninstall-service", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    if a.test:
        sys.exit(0 if (selftest() and run_tests()) else 1)
    if a.install_service or a.uninstall_service:
        return install_service(a.data_dir, remove=a.uninstall_service)
    if not selftest():
        sys.exit("Self-test failed; refusing to start.")
    os.makedirs(a.data_dir, mode=0o700, exist_ok=True)
    os.chmod(a.data_dir, 0o700)
    app = App()
    app.store = Store(os.path.join(a.data_dir, "till.db"))
    app.watcher = Watcher(app.store)
    app.csrf = secrets.token_urlsafe(24)
    app.admin_port = a.admin_port
    app.admin_hosts = {"127.0.0.1:%d" % a.admin_port, "localhost:%d" % a.admin_port}
    AdminHandler.app = CheckoutHandler.app = app
    admin = Threaded(("127.0.0.1", a.admin_port), AdminHandler)  # admin is never exposed
    shop = Threaded((a.checkout_bind, a.checkout_port), CheckoutHandler)
    threading.Thread(target=shop.serve_forever, daemon=True).start()
    app.watcher.start()
    print("\nKeyless Till %s" % VERSION)
    print("  Admin (only on this computer): http://127.0.0.1:%d" % a.admin_port)
    print("  Customer checkout:             http://%s:%d/pay/<invoice>" % (a.checkout_bind, a.checkout_port))
    print("  Data: %s   (Ctrl+C to stop)\n" % a.data_dir)
    try:
        admin.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
