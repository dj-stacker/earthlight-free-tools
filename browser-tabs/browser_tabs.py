#!/usr/bin/env python3
"""Browser Tabs 1.0.0

A page on your Mac that shows the tabs open in each browser, closes the ones you pick, and remembers where you were
reading so you can jump back to that spot. It also keeps each browser's last sessions so you can reopen them, and can
open your chosen start pages when a browser starts.

Free software from EarthLight (https://earthlight.ca), by Earthlight Media Productions. MIT licence: see LICENSE.

Requirements: macOS (it uses osascript and JavaScript for Automation to talk to the browsers) and Python 3.8 or newer.
Standard library only; nothing to install.

How to run: double-click Browser_Tabs.command (same folder), or run "python3 browser_tabs.py". It opens the page in
your default browser. Close the Terminal window (or press Ctrl-C) to stop it. "python3 browser_tabs.py --version"
prints the version. "--at-login" also opens your start pages in browsers that are not yet running.

Works with: Safari, Google Chrome, Brave, Microsoft Edge, Vivaldi, Opera, Chromium. Firefox and Tor Browser do not let
other programs see or close their tabs, so the page only says whether they are open.
The first time, macOS asks whether Terminal may control each browser and System Events: choose OK.
(To change it later: System Settings, Privacy and Security, Automation.)

Reading places:
  Every 30 seconds, while this runs, it notes the page you are looking at in the front browser window. When you close
  tabs here, it notes each one's place first. "Jump back" reopens the page (or brings its tab forward) and scrolls to
  the spot.
  The exact spot needs the browser setting "Allow JavaScript from Apple Events" (Safari: Settings, Advanced, show
  features for web developers, then Develop menu; Chrome: View, Developer). Without it, the page and time are still
  kept and Jump back opens the page at the top. Turning it on lets any program you allow to control the browser run
  code in your pages; it is your choice.
Start pages:
  Star (the star button) the pages you want each browser to open when it starts. When Safari or Chrome is started,
  this program opens that browser's starred pages and skips any already open. It never closes a tab by itself.
  For this to replace the old pages, turn off each browser's own "reopen last session" once:
    Safari: Settings, General, "Safari opens with": A new window.
    Chrome: Settings, On startup: Open the New Tab page.
    macOS: when you restart, untick "Reopen windows when logging back in".
  To have it work after a restart, add Browser_Tabs.command to System Settings, General, Login Items.
Last sessions:
  Every 30 seconds it also notes every tab open in each browser, window by window. When a browser quits or the Mac
  restarts, that becomes its last session, and the page can reopen all of it or the tabs you pick. The 10 newest
  sessions of each browser are kept. Sign-in, two-factor, payment and banking pages are never kept in a session.
Never recorded, and no code is ever run in them (the exceptions):
  1. sign-in, two-factor and password pages (by address; and any page showing a password or one-time-code box)
  2. payment and banking pages (by address; add your own banks to EXTRA_PRIVATE below)
  3. browser-internal pages (settings, extensions, about:, files on disk)
  4. this page itself and anything on this Mac (127.0.0.1, localhost)
  Nothing here reloads, changes or closes a tab you did not pick, so sign-in and two-factor steps are never blocked.
The record lives only on this Mac, outside iCloud: ~/Library/Application Support/Open Tabs/
(reading_places.json, sessions.json, start_pages.json).
Safety: the page is served only to this Mac (127.0.0.1) and needs a secret word made fresh each start, so no website
you visit can read your tabs or close them.
"""
import datetime
import http.server
import json
import os
import re
import secrets
import socketserver
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import urlparse, parse_qs

VERSION = "1.0.0"
PORT = 8765
TOKEN = secrets.token_urlsafe(16)
POLL_SECONDS = 30
KEEP = 150
CHROMIUM = ["Google Chrome", "Brave Browser", "Microsoft Edge", "Vivaldi", "Opera", "Chromium"]
SAFARI = ["Safari", "Safari Technology Preview"]
NO_ACCESS = ["Firefox", "Tor Browser", "Arc"]
STORE_DIR = os.path.expanduser("~/Library/Application Support/Open Tabs")
STORE = os.path.join(STORE_DIR, "reading_places.json")
START_STORE = os.path.join(STORE_DIR, "start_pages.json")
SESSION_STORE = os.path.join(STORE_DIR, "sessions.json")
KEEP_SESSIONS = 10
CHECK_RUNNING_SECONDS = 5
EXTRA_PRIVATE = []  # add your own, e.g. "mybank.example"

PRIVATE_HOSTS = ["accounts.google.com", "appleid.apple.com", "idmsa.apple.com", "account.apple.com",
                 "login.microsoftonline.com", "login.live.com", "auth0.com", "okta.com", "stripe.com", "paypal.com",
                 "1password.com", "bitwarden.com", "lastpass.com", "proton.me/login", "account.proton.me"]
PRIVATE_WORDS = re.compile(r"log[-_]?in|sign[-_]?in|signin|sign[-_]?up|auth|oauth|sso|2fa|mfa|otp|totp|two[-_]?factor|"
                           r"verif|password|passwd|reset|recover|challenge|captcha|session|checkout|payment|billing|"
                           r"/pay\b|bank|wallet|/credit/|stripe|paypal", re.I)


def is_private(url):
    """The exceptions: True means never record this page and never run code in it."""
    if not url or not url.startswith(("http://", "https://")):
        return True                                     # browser-internal pages, files on disk
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") or host.endswith(".local"):
        return True                                     # this page and anything on this Mac
    if any(h in (host + u.path).lower() for h in PRIVATE_HOSTS + EXTRA_PRIVATE):
        return True
    return bool(PRIVATE_WORDS.search(host + u.path + "?" + (u.query or "")))


# --------------------------------------------------------------------------- talking to the browsers (JavaScript for Automation)
COMMON_JXA = r'''
const CHROMIUM = %s, SAFARI = %s, NO_ACCESS = %s;
const isRunning = n => { try { return Application(n).running(); } catch (e) { return false; } };
const isSafari = n => SAFARI.includes(n);
function findTab(app, n, t) {
  const w = app.windows.byId(t.window);
  return isSafari(n) ? w.tabs[t.index - 1] : w.tabs.byId(t.id);
}
function runJS(app, n, tab, code) {
  return isSafari(n) ? app.doJavaScript(code, {in: tab}) : tab.execute({javascript: code});
}
'''

LIST_JXA = COMMON_JXA + r'''
function run(argv) {
  const out = [];
  for (const n of CHROMIUM.concat(SAFARI)) {
    if (!isRunning(n)) continue;
    const b = {browser: n, windows: [], error: ""};
    try {
      const app = Application(n);
      for (const w of app.windows()) {
        let tabs;
        try { tabs = w.tabs(); } catch (e) { continue; }
        const win = {id: w.id(), tabs: []};
        tabs.forEach((t, i) => {
          let id = null; try { id = t.id(); } catch (e) {}
          win.tabs.push({id: id, index: i + 1, url: t.url() || "", title: (isSafari(n) ? t.name() : t.title()) || ""});
        });
        if (win.tabs.length) b.windows.push(win);
      }
    } catch (e) { b.error = String(e); }
    out.push(b);
  }
  for (const n of NO_ACCESS) if (isRunning(n)) out.push({browser: n, windows: [], error: "no-access"});
  return JSON.stringify(out);
}
'''

ACTIVE_JXA = COMMON_JXA + r'''
function run(argv) {
  let front = "";
  try { front = Application("System Events").processes.whose({frontmost: true})[0].name(); } catch (e) { return "null"; }
  if (!CHROMIUM.concat(SAFARI).includes(front)) return "null";
  const app = Application(front);
  const w = app.windows[0];
  let tab, index = null, id = null;
  if (isSafari(front)) { tab = w.currentTab(); index = tab.index(); }
  else { tab = w.activeTab(); id = tab.id(); index = w.activeTabIndex(); }
  return JSON.stringify({browser: front, window: w.id(), id: id, index: index, url: tab.url() || "",
                         title: (isSafari(front) ? tab.name() : tab.title()) || ""});
}
'''

# Read-only: how far down the page is, and the first words at that spot. Gives nothing back on a page that shows a
# password or one-time-code box (exception 1, second safety).
READ_POS_CODE = ("(function(){try{if(document.querySelector('input[type=password],input[autocomplete=\"one-time-code\"]'))"
                 "return JSON.stringify({skip:1});var d=document.documentElement,b=document.body;"
                 "var h=Math.max(d.scrollHeight,b?b.scrollHeight:0)-innerHeight;"
                 "var el=document.elementFromPoint(innerWidth/2,Math.min(120,innerHeight/3)),s='';"
                 "while(el&&!s){s=(el.innerText||'').trim();el=el.parentElement}"
                 "return JSON.stringify({y:Math.round(scrollY),frac:h>0?Math.min(1,scrollY/h):0,"
                 "snippet:s.replace(/\\s+/g,' ').slice(0,100)})}catch(e){return JSON.stringify({skip:1})}})()")

READ_POS_JXA = COMMON_JXA + r'''
function run(argv) {
  const t = JSON.parse(argv[0]);
  const app = Application(t.browser);
  try {
    const tab = findTab(app, t.browser, t);
    if ((tab.url() || "") !== t.url) return JSON.stringify({error: "changed"});
    return runJS(app, t.browser, tab, argv[1]) || "{}";
  } catch (e) {
    const s = String(e);
    return JSON.stringify({error: /JavaScript|Apple ?Events|AppleScript/i.test(s) ? "js-off" : s.slice(0, 120)});
  }
}
'''

CLOSE_JXA = COMMON_JXA + r'''
function run(argv) {
  const req = JSON.parse(argv[0]);
  const app = Application(req.browser);
  const done = [], skipped = [];
  // close the highest tab numbers first, so Safari's numbers do not shift under us
  const items = req.tabs.slice().sort((a, b) => (b.index || 0) - (a.index || 0));
  for (const t of items) {
    try {
      const tab = findTab(app, req.browser, t);
      if ((tab.url() || "") !== t.url) { skipped.push(t.url + " (it changed since the list was made)"); continue; }
      tab.close();
      done.push(t.url);
    } catch (e) { skipped.push(t.url + " (" + String(e).slice(0, 80) + ")"); }
  }
  return JSON.stringify({closed: done, skipped: skipped});
}
'''

JUMP_JXA = COMMON_JXA + r'''
function run(argv) {
  const p = JSON.parse(argv[0]);
  let n = p.browser;
  if (!CHROMIUM.concat(SAFARI).includes(n)) n = "Safari";
  const app = Application(n);
  app.activate();
  delay(0.4);
  // an already open tab with the same address is brought forward instead of opening another
  let found = null;
  for (const w of app.windows()) {
    let tabs; try { tabs = w.tabs(); } catch (e) { continue; }
    for (let i = 0; i < tabs.length; i++) if ((tabs[i].url() || "") === p.url) { found = {w: w, i: i, tab: tabs[i]}; break; }
    if (found) break;
  }
  let tab, w;
  if (found) {
    w = found.w; tab = found.tab;
    if (isSafari(n)) w.currentTab = tab; else w.activeTabIndex = found.i + 1;
    w.index = 1;
  } else {
    if (app.windows.length === 0) { app.Document().make(); delay(0.5); }
    w = app.windows[0];
    w.tabs.push(app.Tab({url: p.url}));
    tab = w.tabs[w.tabs.length - 1];
    if (isSafari(n)) w.currentTab = tab; else w.activeTabIndex = w.tabs.length;
  }
  if (p.y == null && p.frac == null) return JSON.stringify({opened: true, scrolled: false});
  const code = "(function(){var d=document.documentElement,b=document.body;var h=Math.max(d.scrollHeight,b?b.scrollHeight:0)-innerHeight;"
             + "var y=" + Number(p.y || 0) + ",f=" + Number(p.frac || 0) + ";if(y>h&&f>0)y=Math.round(f*h);window.scrollTo(0,y);return document.readyState})()";
  for (let i = 0; i < 30; i++) {
    try {
      const state = runJS(app, n, tab, "document.readyState");
      if (state === "complete" || (state === "interactive" && i > 6)) {
        delay(0.6);
        runJS(app, n, tab, code);
        return JSON.stringify({opened: true, scrolled: true});
      }
    } catch (e) {
      if (/JavaScript|Apple ?Events|AppleScript/i.test(String(e))) return JSON.stringify({opened: true, scrolled: false, error: "js-off"});
    }
    delay(0.5);
  }
  return JSON.stringify({opened: true, scrolled: false, error: "the page took too long to load"});
}
'''


RUNNING_JXA = COMMON_JXA + r'''
function run(argv) { return JSON.stringify(CHROMIUM.concat(SAFARI).filter(isRunning)); }
'''

OPEN_JXA = COMMON_JXA + r'''
function run(argv) {
  const p = JSON.parse(argv[0]);
  const app = Application(p.browser);
  if (!app.running()) { app.activate(); delay(2); }
  for (let i = 0; i < 20 && !app.running(); i++) delay(0.5);
  const open = new Set();
  for (const w of app.windows()) { try { for (const t of w.tabs()) open.add(t.url() || ""); } catch (e) {} }
  if (app.windows.length === 0 || p.newWindow) {
    if (isSafari(p.browser)) app.Document().make(); else app.Window().make();
    delay(0.6);
  }
  const w = app.windows[0];
  const added = [];
  for (const u of p.urls) {
    if (open.has(u)) continue;
    // a fresh window's single empty tab is reused for the first page
    let tabs = w.tabs();
    const blank = tabs.length === 1 && /^(|about:blank|chrome:\/\/newtab\/?|favorites:\/\/.*|topsites:\/\/.*)$/.test(tabs[0].url() || "");
    if (blank && added.length === 0) tabs[0].url = u; else w.tabs.push(app.Tab({url: u}));
    added.push(u); open.add(u);
  }
  return JSON.stringify({opened: added});
}
'''


def jxa(script, *args, timeout=60):
    prefix = json.dumps(CHROMIUM), json.dumps(SAFARI), json.dumps(NO_ACCESS)
    p = subprocess.run(["osascript", "-l", "JavaScript", "-e", script % prefix, *args], capture_output=True, text=True,
                       timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[-300:])
    out = p.stdout.strip()
    return json.loads(out) if out and out != "null" else None


# --------------------------------------------------------------------------- the reading record
lock = threading.Lock()
state = {"js": "unknown"}  # "on", "off" or "unknown"


def load_places():
    try:
        return json.load(open(STORE))
    except (OSError, ValueError):
        return []


def save_places(places):
    os.makedirs(STORE_DIR, exist_ok=True)
    tmp = STORE + ".tmp"
    json.dump(places[:KEEP], open(tmp, "w"), indent=0)
    os.chmod(tmp, 0o600)
    os.replace(tmp, STORE)


def note_place(tab):
    """Record where the reader is in this tab, unless it is one of the exceptions."""
    if not tab or is_private(tab.get("url", "")):
        return None
    pos = {}
    try:
        res = jxa(READ_POS_JXA, json.dumps(tab), READ_POS_CODE, timeout=20) or {}
        if res.get("skip"):
            return None                                  # a password or one-time-code box: never recorded
        if res.get("error") == "js-off":
            state["js"] = "off"
        elif "y" in res:
            state["js"] = "on"
            pos = {"y": res["y"], "frac": round(res.get("frac", 0), 4), "snippet": res.get("snippet", "")}
    except Exception:
        pass
    entry = {"url": tab["url"], "title": tab.get("title", ""), "browser": tab["browser"],
             "time": datetime.datetime.now().isoformat(timespec="seconds"), **pos}
    with lock:
        places = [p for p in load_places() if p["url"] != entry["url"]]
        places.insert(0, entry)
        save_places(places)
    return entry


def load_start():
    try:
        s = json.load(open(START_STORE))
        return {"auto": bool(s.get("auto", True)), "pages": s.get("pages", {})}
    except (OSError, ValueError):
        return {"auto": True, "pages": {}}


def save_start(s):
    os.makedirs(STORE_DIR, exist_ok=True)
    tmp = START_STORE + ".tmp"
    json.dump(s, open(tmp, "w"), indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, START_STORE)


def load_sessions():
    try:
        return json.load(open(SESSION_STORE))
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    os.makedirs(STORE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    json.dump(data, open(tmp, "w"), indent=0)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


session_started = {}   # browser -> when this program first saw it running this time


def snapshot(listing):
    """Keep each running browser's tabs as its current session (exceptions left out)."""
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with lock:
        sessions = load_sessions()
        for b in listing or []:
            if b.get("error"):
                continue
            wins = [[{"url": t["url"], "title": t["title"]} for t in w["tabs"] if not is_private(t["url"])]
                    for w in b["windows"]]
            wins = [w for w in wins if w]
            if not wins:
                continue
            start_key = session_started.setdefault(b["browser"], now)
            lst = [x for x in sessions.get(b["browser"], []) if x["started"] != start_key]
            lst.insert(0, {"started": start_key, "last_seen": now, "windows": wins})
            sessions[b["browser"]] = lst[:KEEP_SESSIONS]
        save_json(SESSION_STORE, sessions)


def open_urls(browser, urls, new_window=False):
    if browser not in CHROMIUM + SAFARI or not urls:
        return {"opened": []}
    return jxa(OPEN_JXA, json.dumps({"browser": browser, "urls": urls, "newWindow": new_window}), timeout=90) or {"opened": []}


def open_start(browser):
    with lock:
        urls = [p["url"] for p in load_start()["pages"].get(browser, [])]
    if not urls:
        return {"opened": []}
    return jxa(OPEN_JXA, json.dumps({"browser": browser, "urls": urls}), timeout=60) or {"opened": []}


def watcher():
    """Every few seconds: open starred pages in a browser that has just started. Every 30 seconds: note the reading place."""
    was_running = None
    last_place = 0
    while True:
        try:
            running = set(jxa(RUNNING_JXA, timeout=15) or [])
            for b in (was_running or set()) - running:
                session_started.pop(b, None)            # it quit: its session is now the last one
            if was_running is not None and load_start()["auto"]:
                for b in running - was_running:
                    time.sleep(3)                       # let the browser finish its own start first
                    open_start(b)
            was_running = running
        except Exception:
            pass
        if time.time() - last_place >= POLL_SECONDS:
            last_place = time.time()
            try:
                snapshot(jxa(LIST_JXA, timeout=30))
            except Exception:
                pass
            try:
                tab = jxa(ACTIVE_JXA, timeout=20)
                if tab and not is_private(tab["url"]):
                    note_place(tab)
            except Exception:
                pass
        time.sleep(CHECK_RUNNING_SECONDS)


# --------------------------------------------------------------------------- the page
PAGE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Open Tabs</title>
<style>
:root{--bg:#f3f5f4;--surface:#fff;--fg:#1a2420;--muted:#5d6b65;--line:#d8dfdc;--accent:#2f6d5a;--accent-soft:#e1efe9;--warn:#9b3a2f;--warn-soft:#f6e3df;--mark:#fff3c4}
@media (prefers-color-scheme:dark){:root{--bg:#121816;--surface:#19211e;--fg:#e2e9e6;--muted:#97a69f;--line:#2b3632;--accent:#79c2a8;--accent-soft:#1c3129;--warn:#f0a397;--warn-soft:#3b221e;--mark:#3d3613;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 -apple-system,"SF Pro Text","Helvetica Neue",sans-serif;padding:20px 16px 90px}
.wrap{max-width:980px;margin:0 auto;display:grid;gap:16px}header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
h1{font:700 24px/1.2 -apple-system,"SF Pro Display",sans-serif;margin:0}h2{font:700 16px -apple-system,sans-serif;margin:0}.meta{color:var(--muted);font-size:13px}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center}input[type=search]{flex:1;min-width:200px;font:15px inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--surface);color:var(--fg)}
button{font:600 14px -apple-system,sans-serif;padding:8px 12px;border-radius:8px;border:1px solid var(--line);background:var(--surface);color:var(--fg);cursor:pointer}
button.go{background:var(--accent);border-color:var(--accent);color:#fff}button.primary{background:var(--warn);border-color:var(--warn);color:#fff}button:disabled{opacity:.45;cursor:default}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:14px;display:grid;gap:8px}
.last{border-left:4px solid var(--accent)}.row{display:flex;gap:10px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}.row .t{flex:1;min-width:0}
details summary{cursor:pointer;font-weight:600}.places{list-style:none;margin:6px 0 0;padding:0;display:grid}.places li{display:flex;gap:8px;align-items:center;justify-content:space-between;padding:6px 0;border-top:1px solid var(--line)}
.places li .t{min-width:0;flex:1}.places button{padding:4px 9px;font-size:12.5px}
section.browser{background:var(--surface);border:1px solid var(--line);border-radius:12px;overflow:hidden}
section.browser>h2{padding:10px 14px;display:flex;justify-content:space-between;gap:8px;border-bottom:1px solid var(--line)}
.win{border-top:1px solid var(--line)}.win:first-of-type{border-top:0}.winhead{display:flex;justify-content:space-between;align-items:center;padding:6px 14px;background:var(--bg);font-size:13px;color:var(--muted)}
.winhead button{padding:3px 8px;font-size:12px}ul.tabs{list-style:none;margin:0;padding:0}ul.tabs li{display:flex;gap:10px;align-items:flex-start;padding:7px 14px;border-top:1px solid var(--line)}
ul.tabs li:first-child{border-top:0}li.dup{background:var(--mark)}li.self{opacity:.55}label{display:flex;gap:10px;align-items:flex-start;min-width:0;flex:1;cursor:pointer}
input[type=checkbox]{margin-top:3px;width:17px;height:17px;flex:none}.t{min-width:0}.title{font-weight:600;overflow-wrap:anywhere}.url{color:var(--muted);font-size:12.5px;overflow-wrap:anywhere}
.snip{font-style:italic;color:var(--muted);font-size:13px;overflow-wrap:anywhere}.note{padding:10px 14px;color:var(--muted)}
.bar{position:fixed;left:0;right:0;bottom:0;background:var(--surface);border-top:1px solid var(--line);padding:10px 16px calc(10px + env(safe-area-inset-bottom,0px))}
.bar .in{max-width:980px;margin:0 auto;display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}.confirm{display:flex;gap:8px;align-items:center}
.star{border:0;background:none;padding:0 4px;font-size:18px;line-height:1;color:var(--muted);cursor:pointer}.star.on{color:#c58b00}
.sp{list-style:none;margin:4px 0 0;padding:0;display:grid;gap:2px}.sp li{display:flex;justify-content:space-between;gap:8px;align-items:center}
.msg{font-size:13.5px}.err{color:var(--warn)}:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
</style></head><body><div class="wrap">
<header><div><h1>Open Tabs</h1><div class="meta" id="summary">Reading your browsers…</div></div>
<div class="tools"><button id="refresh">Refresh</button></div></header>
<div class="card last" id="lastcard"><h2>Where you were reading</h2><div id="last" class="meta">Nothing recorded yet. Read a page for half a minute and it appears here.</div>
<details id="hist"><summary>Earlier places</summary><ul class="places" id="places"></ul></details>
<div class="meta" id="jsnote"></div></div>
<div class="card"><h2>Last sessions</h2><div id="sessions" class="meta">Nothing kept yet. Sessions are noted every 30 seconds while this runs.</div></div>
<div class="card"><div class="row"><h2>Start pages</h2>
<label class="meta" style="flex:none"><input type="checkbox" id="auto"> Open these when a browser starts</label></div>
<div id="start" class="meta">No start pages yet. Press ☆ next to a tab to add it.</div>
<details><summary class="meta">How to stop the old pages coming back</summary><ol class="meta">
<li>Safari: Settings, General, "Safari opens with": A new window.</li><li>Chrome: Settings, On startup: Open the New Tab page.</li>
<li>When you restart the Mac, untick "Reopen windows when logging back in".</li>
<li>For after a restart: System Settings, General, Login Items: add Browser_Tabs.command.</li></ol></details></div>
<div class="tools"><input type="search" id="q" placeholder="Filter by title or address" aria-label="Filter tabs">
<button id="dups">Select duplicates</button><button id="none">Select none</button></div>
<div id="list"></div></div>
<div class="bar"><div class="in"><span class="msg" id="msg">Nothing selected.</span>
<span class="confirm"><button class="primary" id="close" disabled>Close selected</button><button id="cancel" hidden>Cancel</button></span></div></div>
<script>
const TOKEN="__TOKEN__", SELF=location.origin+"/";
let data=[], armed=false, start={auto:true,pages:{}};
async function loadSessions(){
  const j=await api("/api/sessions"), S=j.sessions||{}, cur=j.current||{}; let html="";
  for(const b in S){const past=S[b].filter(x=>x.started!==cur[b]); if(!past.length)continue;
    html+=`<div><b>${esc(b)}</b>`+past.slice(0,10).map((x,i)=>{const n=x.windows.reduce((a,w)=>a+w.length,0);
      return `<div class="row" style="padding:6px 0;border-top:1px solid var(--line)"><span class="t">${i==0?"Last session":"Earlier"} · ended about ${when(x.last_seen)} · ${n} tab${n==1?"":"s"} in ${x.windows.length} window${x.windows.length==1?"":"s"}</span>
      <span><button class="go" data-reopen='${JSON.stringify({b:b,s:x.started}).replace(/'/g,"&#39;")}'>Reopen all</button> <button data-pick='${JSON.stringify({b:b,s:x.started}).replace(/'/g,"&#39;")}'>Choose</button></span></div><div class="pick" hidden></div>`}).join("")+`</div>`;}
  $("sessions").innerHTML=html||"Nothing kept yet. Sessions are noted every 30 seconds while this runs; a browser's session becomes \"last\" when it quits.";
  const find=k=>S[k.b].find(x=>x.started===k.s);
  document.querySelectorAll("[data-reopen]").forEach(btn=>btn.onclick=async()=>{const k=JSON.parse(btn.dataset.reopen),x=find(k);let n=0;
    for(const w of x.windows){const r=await api("/api/sessions/open",{browser:k.b,urls:w.map(t=>t.url),newWindow:true});n+=(r.opened||[]).length}
    $("msg").textContent="Reopened "+n+" tab(s); any already open were skipped.";load();});
  document.querySelectorAll("[data-pick]").forEach(btn=>btn.onclick=()=>{const k=JSON.parse(btn.dataset.pick),x=find(k),box=btn.closest(".row").nextElementSibling;
    if(!box.hidden){box.hidden=true;return}
    box.innerHTML=x.windows.map((w,wi)=>`<div class="meta">Window ${wi+1}</div>`+w.map(t=>`<label><input type="checkbox" checked data-u="${esc(t.url)}"><span class="t"><span class="title">${esc(t.title||t.url)}</span><br><span class="url">${esc(t.url)}</span></span></label>`).join("")).join("")+`<button class="go" data-openpicked>Open selected</button>`;
    box.hidden=false;
    box.querySelector("[data-openpicked]").onclick=async()=>{const urls=[...box.querySelectorAll("input:checked")].map(c=>c.dataset.u);
      const r=await api("/api/sessions/open",{browser:k.b,urls:urls,newWindow:true});$("msg").textContent="Opened "+((r.opened||[]).length)+" tab(s).";box.hidden=true;load();};});
}
const starred=(b,u)=>(start.pages[b]||[]).some(p=>p.url===u);
async function loadStart(){start=await api("/api/start");$("auto").checked=start.auto;
  const bs=Object.keys(start.pages).filter(b=>start.pages[b].length);
  $("start").innerHTML=bs.length?bs.map(b=>`<div><b>${esc(b)}</b> <button data-open="${esc(b)}">Open now</button><ul class="sp">`+
    start.pages[b].map(p=>`<li><span class="t">${esc(p.title||p.url)}</span><button class="star on" title="Remove" data-unstar='${JSON.stringify({b:b,u:p.url}).replace(/'/g,"&#39;")}'>★</button></li>`).join("")+`</ul></div>`).join("")
    :"No start pages yet. Press ☆ next to a tab to add it.";
  document.querySelectorAll("[data-unstar]").forEach(x=>x.onclick=async()=>{const k=JSON.parse(x.dataset.unstar);await api("/api/start/set",{browser:k.b,url:k.u,on:false});await loadStart();draw();});
  document.querySelectorAll("[data-open]").forEach(x=>x.onclick=async()=>{const r=await api("/api/start/open",{browser:x.dataset.open});$("msg").textContent="Opened "+((r.opened||[]).length)+" page(s); the rest were already open.";});
}
const $=id=>document.getElementById(id);
const api=(p,body)=>fetch(p+(p.includes("?")?"&":"?")+"t="+TOKEN,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{}).then(r=>r.json());
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
function when(t){const d=new Date(t),m=Math.round((Date.now()-d)/60000);return m<1?"just now":m<60?m+" min ago":m<1440?Math.round(m/60)+" h ago":d.toLocaleDateString()}
function pos(p){return p.frac!=null?Math.round(p.frac*100)+"% down":"page only"}
async function loadPlaces(){
  const j=await api("/api/places"); const ps=j.places||[];
  $("jsnote").textContent=j.js==="off"?"Exact spots are off: the browser setting \"Allow JavaScript from Apple Events\" is not on, so Jump back opens the page at the top.":"";
  if(!ps.length){$("last").textContent="Nothing recorded yet. Read a page for half a minute and it appears here.";$("places").innerHTML="";return}
  const p=ps[0];
  $("last").innerHTML=`<div class="row"><div class="t"><div class="title">${esc(p.title||p.url)}</div><div class="url">${esc(p.url)}</div>
    <div class="meta">${esc(p.browser)} · ${when(p.time)} · ${pos(p)}</div>${p.snippet?`<div class="snip">“${esc(p.snippet)}”</div>`:""}</div>
    <button class="go" data-jump="0">Jump back</button></div>`;
  $("places").innerHTML=ps.slice(1,40).map((p,i)=>`<li><span class="t"><span class="title">${esc(p.title||p.url)}</span><br><span class="meta">${when(p.time)} · ${pos(p)}</span></span>
    <span><button data-jump="${i+1}">Jump</button> <button data-forget="${esc(p.url)}">Forget</button></span></li>`).join("");
  document.querySelectorAll("[data-jump]").forEach(b=>b.onclick=async()=>{const r=await api("/api/jump",ps[+b.dataset.jump]);
    $("msg").textContent=r.error&&r.error!=="js-off"?"Could not jump: "+r.error:r.scrolled?"Opened at your place.":"Opened the page (at the top).";});
  document.querySelectorAll("[data-forget]").forEach(b=>b.onclick=async()=>{await api("/api/forget",{url:b.dataset.forget});loadPlaces()});
}
async function load(){
  $("summary").textContent="Reading your browsers…";
  try{const j=await api("/api/tabs");if(j.error)throw new Error(j.error);data=j;draw();}
  catch(e){$("summary").innerHTML='<span class="err">Could not read the browsers: '+esc(e.message)+'</span>';}
  loadPlaces(); loadSessions(); await loadStart(); draw();
}
function draw(){
  const q=$("q").value.trim().toLowerCase(), seen={}, list=$("list"); list.innerHTML="";
  let tabs=0, wins=0;
  data.forEach(b=>b.windows.forEach(w=>w.tabs.forEach(t=>{seen[t.url]=(seen[t.url]||0)+1})));
  data.forEach(b=>{
    const s=document.createElement("section");s.className="browser";
    const n=b.windows.reduce((a,w)=>a+w.tabs.length,0);
    s.innerHTML=`<h2><span>${esc(b.browser)}</span><span class="meta">${b.error==="no-access"?"open":n+" tab"+(n==1?"":"s")+" in "+b.windows.length+" window"+(b.windows.length==1?"":"s")}</span></h2>`;
    if(b.error==="no-access"){s.innerHTML+=`<div class="note">${esc(b.browser)} does not let other programs see or close its tabs.</div>`;}
    else if(b.error){s.innerHTML+=`<div class="note err">${esc(b.error)}</div>`;}
    b.windows.forEach((w,wi)=>{
      const shown=w.tabs.filter(t=>!q||t.title.toLowerCase().includes(q)||t.url.toLowerCase().includes(q));
      if(!shown.length)return; wins++;
      const d=document.createElement("div");d.className="win";
      d.innerHTML=`<div class="winhead"><span>Window ${wi+1} · ${w.tabs.length} tabs</span><button data-all>Select this window</button></div>`;
      const ul=document.createElement("ul");ul.className="tabs";
      shown.forEach(t=>{tabs++;
        const li=document.createElement("li"), self=t.url.startsWith(SELF);
        if(seen[t.url]>1)li.className="dup"; if(self)li.className="self";
        const key=JSON.stringify({b:b.browser,w:w.id,id:t.id,i:t.index,u:t.url,title:t.title});
        li.innerHTML=`<button class="star ${starred(b.browser,t.url)?"on":""}" title="Open at start" data-star='${JSON.stringify({b:b.browser,u:t.url,title:t.title}).replace(/'/g,"&#39;")}' ${self?"disabled":""}>${starred(b.browser,t.url)?"★":"☆"}</button><label><input type="checkbox" ${self?"disabled":""} data-key='${key.replace(/'/g,"&#39;")}'><span class="t"><span class="title">${esc(t.title||"(no title)")}</span><br><span class="url">${esc(t.url)}${self?" · this page":""}${seen[t.url]>1?" · open "+seen[t.url]+" times":""}</span></span></label>`;
        ul.appendChild(li);});
      d.appendChild(ul);d.querySelector("[data-all]").onclick=()=>{ul.querySelectorAll("input:not(:disabled)").forEach(c=>c.checked=true);update();};
      s.appendChild(d);});
    list.appendChild(s);});
  if(!data.length)list.innerHTML='<div class="note">No supported browser is open.</div>';
  $("summary").textContent=`${tabs} tabs shown in ${wins} windows · ${new Date().toLocaleTimeString()}`;
  list.querySelectorAll("input[type=checkbox]").forEach(c=>c.onchange=update);update();
  list.querySelectorAll("[data-star]").forEach(x=>x.onclick=async()=>{const k=JSON.parse(x.dataset.star);
    await api("/api/start/set",{browser:k.b,url:k.u,title:k.title,on:!starred(k.b,k.u)});await loadStart();draw();});
}
function picked(){return [...document.querySelectorAll("input[data-key]:checked")].map(c=>JSON.parse(c.dataset.key))}
function update(){const n=picked().length;disarm();$("close").disabled=!n;$("msg").textContent=n?n+" tab"+(n==1?"":"s")+" selected.":"Nothing selected.";}
function disarm(){armed=false;$("close").textContent="Close selected";$("cancel").hidden=true;}
$("close").onclick=async()=>{
  const p=picked(); if(!p.length)return;
  if(!armed){armed=true;$("close").textContent="Yes, close "+p.length;$("cancel").hidden=false;$("msg").textContent="Close "+p.length+" tab"+(p.length==1?"":"s")+"? Your place in each is saved first (except sign-in and payment pages).";return;}
  disarm();$("msg").textContent="Saving places and closing…";
  const by={};p.forEach(x=>{(by[x.b]=by[x.b]||[]).push({window:x.w,id:x.id,index:x.i,url:x.u,title:x.title})});
  let closed=0, skipped=[];
  for(const b in by){try{const j=await api("/api/close",{browser:b,tabs:by[b]}); if(j.error)throw new Error(j.error); closed+=j.closed.length; skipped=skipped.concat(j.skipped);}catch(e){skipped.push(b+": "+e.message)}}
  await load(); $("msg").textContent="Closed "+closed+"."+(skipped.length?" Left open: "+skipped.join("; "):"");
};
$("auto").onchange=()=>api("/api/start/auto",{on:$("auto").checked});
$("cancel").onclick=update;$("refresh").onclick=load;$("q").oninput=draw;
$("none").onclick=()=>{document.querySelectorAll("input[data-key]").forEach(c=>c.checked=false);update();};
$("dups").onclick=()=>{const first={};document.querySelectorAll("input[data-key]:not(:disabled)").forEach(c=>{const u=JSON.parse(c.dataset.key).u;if(first[u])c.checked=true;else first[u]=1;});update();};
load(); setInterval(loadPlaces, 30000);
</script></body></html>'''


def close_tabs(req):
    if req.get("browser") not in CHROMIUM + SAFARI:
        return {"closed": [], "skipped": []}
    tabs = [t for t in req.get("tabs", []) if not t.get("url", "").startswith(f"http://127.0.0.1:{PORT}/")]
    for t in tabs:                                      # save each place first; the exceptions are skipped inside
        note_place({**t, "browser": req["browser"]})
    if not tabs:
        return {"closed": [], "skipped": []}
    return jxa(CLOSE_JXA, json.dumps({"browser": req["browser"], "tabs": tabs})) or {"closed": [], "skipped": []}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def ok_request(self):
        q = parse_qs(urlparse(self.path).query)
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        good_host = host in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        good_origin = origin in (None, f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}")
        return good_host and good_origin and secrets.compare_digest(q.get("t", [""])[0], TOKEN)

    def send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if not self.ok_request():
            return self.send(403, "Open the page from Browser_Tabs.command; this address needs its fresh secret word.", "text/plain")
        try:
            if path == "/":
                return self.send(200, PAGE.replace("__TOKEN__", TOKEN), "text/html")
            if path == "/api/tabs":
                return self.send(200, json.dumps(jxa(LIST_JXA) or []))
            if path == "/api/sessions":
                with lock:
                    return self.send(200, json.dumps({"sessions": load_sessions(), "current": session_started}))
            if path == "/api/start":
                with lock:
                    return self.send(200, json.dumps(load_start()))
            if path == "/api/places":
                with lock:
                    return self.send(200, json.dumps({"places": load_places(), "js": state["js"]}))
        except Exception as e:
            return self.send(200, json.dumps({"error": str(e)[:300]}))
        self.send(404, "{}")

    def do_POST(self):
        path = urlparse(self.path).path
        if not self.ok_request():
            return self.send(403, "{}")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}")
            if path == "/api/close":
                return self.send(200, json.dumps(close_tabs(req)))
            if path == "/api/jump":
                if is_private(req.get("url", "")):
                    return self.send(200, json.dumps({"error": "that kind of page is never reopened from here"}))
                place = {k: req.get(k) for k in ("url", "browser", "y", "frac")}
                return self.send(200, json.dumps(jxa(JUMP_JXA, json.dumps(place), timeout=40) or {}))
            if path == "/api/start/set":
                with lock:
                    st = load_start()
                    lst = [p for p in st["pages"].get(req["browser"], []) if p["url"] != req["url"]]
                    if req.get("on"):
                        lst.append({"url": req["url"], "title": req.get("title", "")})
                    st["pages"][req["browser"]] = lst
                    save_start(st)
                return self.send(200, "{}")
            if path == "/api/start/auto":
                with lock:
                    st = load_start()
                    st["auto"] = bool(req.get("on"))
                    save_start(st)
                return self.send(200, "{}")
            if path == "/api/sessions/open":
                urls = [u for u in req.get("urls", []) if isinstance(u, str) and not is_private(u)]
                return self.send(200, json.dumps(open_urls(req.get("browser", ""), urls, bool(req.get("newWindow")))))
            if path == "/api/start/open":
                return self.send(200, json.dumps(open_start(req.get("browser", ""))))
            if path == "/api/forget":
                with lock:
                    save_places([p for p in load_places() if p["url"] != req.get("url")])
                return self.send(200, "{}")
        except Exception as e:
            return self.send(200, json.dumps({"error": str(e)[:300]}))
        self.send(404, "{}")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    if "--version" in sys.argv:
        print("Browser Tabs " + VERSION)
        return
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"Port {PORT} is busy: Open Tabs may already be running in another Terminal window. Close that one first.")
        sys.exit(1)
    threading.Thread(target=watcher, daemon=True).start()
    if "--at-login" in sys.argv:
        def start_browsers():
            st = load_start()
            if not st["auto"]:
                return
            running = set(jxa(RUNNING_JXA, timeout=15) or [])
            for b, pages in st["pages"].items():
                if pages and b not in running:
                    try:
                        open_start(b)
                    except Exception:
                        pass
        threading.Thread(target=start_browsers, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print("Open Tabs is running. Its page:\n  " + url + "\nIt notes where you are reading every %d seconds." % POLL_SECONDS
          + "\nClose this window (or press Ctrl-C) to stop it.")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
