# Browser Tabs

Browser Tabs is a small page on your Mac that shows every tab open in each of your browsers, side by side. From that page you can:

- close the tabs you pick, one by one, a window at a time, or all duplicates at once
- jump back to where you were reading on a page, even after you closed it
- reopen a browser's last session, all of it or only the tabs you choose
- star "start pages" that open by themselves when a browser starts

## Who it is for

Anyone on a Mac who ends up with too many tabs in too many browsers and wants to tidy them without losing their place.

## Requirements

- macOS (it talks to the browsers through macOS automation, so it does not run on Windows or Linux)
- Python 3.8 or newer (standard library only; nothing to install)
- Works with Safari, Google Chrome, Brave, Microsoft Edge, Vivaldi, Opera and Chromium. Firefox and Tor Browser do not let other programs see their tabs, so the page only says whether they are open.

## How to run

1. Keep `browser_tabs.py` and `Browser_Tabs.command` in the same folder.
2. Double-click `Browser_Tabs.command`, or run `python3 browser_tabs.py` in Terminal.
3. The page opens in your default browser. Close the Terminal window (or press Ctrl-C) to stop it.

The first time, macOS asks whether Terminal may control each browser and System Events. Choose OK. You can change this later in System Settings, Privacy and Security, Automation.

To find your exact spot on a page, turn on the browser setting "Allow JavaScript from Apple Events" (Safari: Develop menu; Chrome: View, Developer). Without it, Jump back still opens the page, at the top.

To have start pages open after a restart, add `Browser_Tabs.command` to System Settings, General, Login Items.

`python3 browser_tabs.py --version` prints the version.

## Privacy

Nothing leaves your computer. The page is served only to your own Mac (127.0.0.1) and needs a secret word made fresh at each start, so no website can read or close your tabs. The record of places and sessions stays in `~/Library/Application Support/Open Tabs/`, outside iCloud. Sign-in, two-factor, password, payment and banking pages are never recorded, and no code is ever run in them.

## Licence and third-party software

Free software, MIT licence, from EarthLight (earthlight.ca). Check your download is EarthLight's exact file at earthlight.ca/verify/

It uses only Python's standard library (PSF licence) and the `osascript` tool built into macOS. No third-party packages.
