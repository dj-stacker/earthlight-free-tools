# Photo Privacy

Photo Privacy takes hidden information out of your photos, videos and voice recordings before you share them. It does this without re-compressing anything, so the picture and sound stay exactly as they were.

## What it removes

- GPS location
- Camera or phone make, model and serial number
- Dates and times
- Software names
- Embedded thumbnails (these can show the uncropped original)
- XMP and IPTC records, comments and text tags
- The hidden extra pictures in iPhone portrait photos
- Location tags and data tracks in videos and voice memos

## What it keeps

- The picture or sound itself, byte for byte where the format allows
- The rotation flag, so photos are not shown sideways
- The colour profile, so colours do not shift
- The author and copyright notice in JPEGs, only if you ask with `--keep-rights`

## Who it is for

Anyone who posts photos online, sends pictures to strangers, sells things with photos, or shares recordings, and does not want to give away where they live or what device they use.

## Supported files

- Photos: JPEG, PNG, WebP, GIF, TIFF, HEIC, HEIF, AVIF
- Video and audio: MP4, M4V, MOV, 3GP, M4A, MKV, WebM, MKA, AAC, MP3, WAV, OGG, Opus, FLAC

## Requirements

- macOS, Windows or Linux
- Python 3.8 or newer
- Pillow (`pip install Pillow`)
- For video and audio: ffmpeg and ffprobe
- For HEIC, HEIF and AVIF: macOS (which has `sips` built in), or exiftool on any system

JPEG, PNG, WebP, GIF and TIFF need only Python and Pillow.

## How to run

```
python3 photo_privacy.py photo.jpg
```

This writes `photo_clean.jpg` next to the original. The original is not touched.

More examples:

```
python3 photo_privacy.py Pictures/ --out Cleaned/     # every supported file in a folder
python3 photo_privacy.py Pictures/ -r --out Cleaned/  # include subfolders
python3 photo_privacy.py photo.jpg --dry-run          # only report what would be removed
python3 photo_privacy.py photo.jpg --in-place         # overwrite the original (cannot be undone)
python3 photo_privacy.py --help
```

Other options:

- `--keep-rights` keeps the author and copyright notice in JPEGs
- `--keep-heic` keeps HEIC, HEIF and AVIF in their own format (needs exiftool) instead of converting them to JPEG

For each file, the program prints what it found and removed. If a file has nothing hidden in it, no copy is written. If a file cannot be cleaned, the original is left as it was and the program says why.

After cleaning a JPEG, the program decodes both versions and checks that the picture is exactly the same. After cleaning a video or recording, it checks that the tracks and length match the original.

## Privacy

Nothing leaves your computer. The program does not use the network. Video and audio are read by ffmpeg with network access and file-reference formats switched off, so a file cannot make it fetch anything else.

## Third-party software

- Pillow: MIT-CMU (HPND) licence
- ffmpeg and ffprobe (optional, separate programs): LGPL-2.1 or GPL, depending on the build
- exiftool (optional, separate program): Perl Artistic licence or GPL
- sips: part of macOS

## Licence

Free software, MIT licence, from EarthLight (earthlight.ca). See LICENSE.

Check your download is EarthLight's exact file at earthlight.ca/verify/
