# EarthLight free programs

Free programs from [EarthLight](https://earthlight.ca), by Earthlight Media Productions, a British Columbia company. Each one is open source under the MIT licence.

| Program | Version | Runs on | What it does |
|---|---|---|---|
| [Sunny Recorder](sunny-recorder/) | 1.0.0 | Mac, Windows, Linux | Records your microphone with no processing to a crash-safe file, then makes FLAC, ALAC or MP3 copies and checks the lossless ones match exactly |
| [Sunny Sound Fixer](sunny-sound-fixer/) | 1.0.0 | Mac, Windows, Linux | Cleans up recordings (loudness, peak limiter, de-esser, EQ, noise removal, Auto-fix) without ever changing the original |
| [Open OCR](open-ocr/) | 2.0.0 | Mac, Windows, Linux | Reads the words in pictures and scanned PDFs on your own computer, and saves text, searchable PDF or audio |
| [Photo Privacy](photo-privacy/) | 1.0.0 | Mac, Windows, Linux | Takes hidden information (GPS location, camera serial numbers, dates) out of photos, videos and recordings before you share them, without lowering their quality |
| [Keyless Till](keyless-till/) | 2.0 | Mac, Windows, Linux | A self-hosted Bitcoin checkout: a fresh address for every payment from your wallet's public key, never holding a private key |
| [FlowLang](flowlang/) | 0.1.0 | Mac, Windows, Linux | A small programming language that reads like plain English, for step-by-step workflows |
| [Browser Tabs](browser-tabs/) | 1.0.0 | Mac | Shows and closes the tabs in all your browsers from one page, remembers reading spots and restores past sessions |

## Downloading

Ready-made downloads for Mac (.dmg), Windows (.exe) and Linux (.tar.gz) are on EarthLight's Downloads page and under this repository's Releases. You can also run each program from its Python script: see its README.

**Check your download.** Every release lists each file's SHA-256 fingerprint in SHA256SUMS.txt. You can also drop the file on https://earthlight.ca/verify/ to confirm it is exactly EarthLight's.

**Why your computer may warn you.** These programs are not yet signed with an Apple or Microsoft developer certificate. On a Mac, if it says it can't verify the developer: open System Settings, Privacy & Security, and choose Open Anyway. On Windows, if SmartScreen appears: More info, then Run anyway. Check the file at earthlight.ca/verify/ first if you want to be sure.

## Building

`python build.py SLUG` packages one program for the computer it runs on (it needs PyInstaller). The GitHub workflow in `.github/workflows/build.yml` builds them all for Mac, Windows and Linux and publishes a release when a tag such as `2026.12.14` is pushed.

## Help

support@earthlight.ca
