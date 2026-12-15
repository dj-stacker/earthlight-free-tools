# Sunny Sound Fixer

Version 1.0.0

Sunny Sound Fixer makes spoken recordings easier to listen to. Open a sound file, press **Auto-fix**, listen to the original and the fixed version side by side, then save a fixed copy. Your original file is never changed.

## What it does

- Measures your recording and explains, in plain words, what is good and what needs work: loudness, background noise, harsh "s" sounds, honky or ringing tones, rumble and volume swings.
- **Auto-fix** sets every slider for you and lists what it changed and why.
- Brings the volume to the level you choose (in LUFS, the podcast and video standard) with a true-peak limiter, so nothing clips.
- Makes voices clearer: clarity, de-esser, squawk and ring suppression.
- Tone control, a 5-band equalizer and a rumble cut.
- Noise removal with a built-in cleaner, or an optional AI engine (DeepFilterNet) that runs entirely on your computer.
- A volume evener and compressor so quiet and loud passages sit together.
- Compare Original and Fixed with volume-matched playback.
- Saves a 24-bit or 16-bit WAV, plus FLAC, MP3 (320 kbps) and, on macOS, Apple Lossless if you like.

## Who it is for

Podcasters, interviewers, teachers, musicians and anyone with a voice recording that is too quiet, too noisy or hard to understand. No audio knowledge is needed.

## Requirements

- macOS, Windows or Linux
- Python 3.9 or newer (for the script version)
- Python packages: PySide6, sounddevice, soundfile, numpy, scipy
- Optional: deepfilternet-rs for AI noise removal
- On Linux, playback needs the PortAudio library (often a package called `libportaudio2`). Fixing and saving still work without it.
- On macOS, the built-in `afconvert` tool adds Apple Lossless output and M4A/AAC input. Nothing to install.

## How to run the script

```
python3 sunny_sound_fixer.py
```

You can also give it a file to open: `python3 sunny_sound_fixer.py interview.wav`

When run as a script, it installs any missing packages for you the first time. To install them yourself:

```
pip install PySide6 sounddevice soundfile numpy scipy
```

Options:

- `--framed` uses a normal window title bar
- `--solid` makes the window opaque instead of see-through
- `--version` prints the version

The downloadable apps already include everything they need. The optional AI engine can only be added to the script version; the apps use the built-in cleaner.

## Privacy

Your recordings never leave your computer. All measuring and fixing happens locally. The only internet use is when the script version installs its packages, or when you press "Install AI engine", which downloads the package from the Python Package Index.

## Third-party software

- PySide6 (Qt for Python): LGPL-3.0
- numpy: BSD-3-Clause
- scipy: BSD-3-Clause
- soundfile: BSD-3-Clause (uses libsndfile, LGPL-2.1)
- sounddevice: MIT (uses PortAudio, MIT-style licence)
- deepfilternet-rs (optional): based on DeepFilterNet, which is MIT or Apache-2.0; check the package's own licence

## Licence

Free software, MIT licence, from EarthLight (earthlight.ca). Check your download is EarthLight's exact file at earthlight.ca/verify/

Copyright (c) 2026 Earthlight Media Productions. See LICENSE.
