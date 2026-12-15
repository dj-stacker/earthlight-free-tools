# Sunny Recorder

Version 1.0.0

Sunny Recorder records your microphone exactly as it arrives from the sound card. There is no gain, EQ, noise gate or resampling. Each take is saved as a 24-bit WAV "master" that is written to disk every two seconds, so a crash or power cut loses at most a moment of sound.

After each take it can also make:

- **FLAC** (lossless, about half the size of the WAV)
- **Apple Lossless (.m4a)** for the Music app and iPhone (macOS only)
- **MP3 at 320 kbps** for playing anywhere

For the lossless copies it reads them back and checks they are sample-for-sample identical to the master, and tells you the result.

The window is a see-through animated California sky. The sun swells as your sound gets louder, and a level meter shows peak, clipping and dropouts.

## Who it is for

Musicians, podcasters, voice actors and anyone who wants a clean, untouched recording with no fuss and no settings to get wrong.

## Requirements

- macOS, Windows or Linux
- Python 3.9 or newer
- Python packages: PySide6, sounddevice, soundfile, numpy
- Apple Lossless export uses `afconvert`, which comes with macOS. On other systems that option is greyed out.
- MP3 export needs libsndfile 1.1.0 or newer (included with current soundfile wheels).

The packaged apps already contain everything they need.

## How to run from the script

```
pip install PySide6 sounddevice soundfile numpy
python3 sunny_recorder.py
```

If the packages are missing, the script offers to install them with pip the first time it runs.

Options:

- `--framed` uses the normal window title bar (see-through may not work with it)
- `--solid` gives an opaque window with no see-through
- `--version` prints the version and quits

Recordings go to `Music/Sunny Recorder` in your home folder unless you choose another folder.

On macOS, allow microphone access when asked. If you only hear silence, open System Settings > Privacy & Security > Microphone and allow the app (or your Terminal), then restart it.

## Privacy

Nothing leaves your computer. Sunny Recorder makes no network connections. Your recordings and settings stay on your own machine.

## Third-party packages

- PySide6 (Qt for Python): LGPL-3.0
- sounddevice: MIT (uses PortAudio, MIT-style licence)
- soundfile: BSD-3-Clause (uses libsndfile, LGPL-2.1)
- numpy: BSD-3-Clause

## Licence

Free software, MIT licence, from EarthLight (earthlight.ca). See LICENSE.

Check your download is EarthLight's exact file at earthlight.ca/verify/

Questions: support@earthlight.ca
