# Open OCR

Open OCR reads the words in pictures and scanned PDFs, on your own computer.

## What it does

- Reads photos, screenshots and scans (PNG, JPG, HEIC, TIFF, BMP, WEBP, GIF) and PDFs, many files at once.
- Fixes each picture before reading it: turns sideways or upside-down pages upright, straightens tilted pages, evens out shadows, enlarges small text, cleans speckles and handles light text on a dark background.
- Shows how sure it is about each page. Pages it is less sure about are shaded so you know what to check.
- Lets you edit the text, join lines broken by the page width, and copy it all.
- Saves as a text file, a searchable PDF (the scanned pages with words you can search and copy), a plain PDF of your edited text, or spoken audio.
- Never overwrites a file. A new name is chosen if one already exists.
- Optional: tidies the reading with a local AI model through Ollama, if you have it installed.
- Adds more reading languages (37 to choose from) when you ask for them.

## Who it is for

Anyone who needs the text out of a picture, a photographed page or a scanned PDF: students, writers, office work, family papers, receipts. It also suits people who want to hear a page read aloud.

## Requirements

- macOS, Windows or Linux.
- Python 3.9 or newer, with Tkinter (included with the python.org installers; on Ubuntu: `sudo apt install python3-tk`).
- Tesseract, the free reading engine. Install it once:
  - **macOS:** install Homebrew from brew.sh, then run `brew install tesseract`
  - **Windows:** download and run the installer from github.com/UB-Mannheim/tesseract/wiki. Keep the default folder (`C:\Program Files\Tesseract-OCR`) so Open OCR finds it.
  - **Ubuntu or Debian:** `sudo apt install tesseract-ocr`
  - **Fedora:** `sudo dnf install tesseract`
- Python packages: Pillow (11.1 or newer), pytesseract, pypdfium2, reportlab, and pyttsx3 on Windows and Linux. When you run the script, any that are missing are installed for you on first run. The packaged apps already include them.
- Optional: `pip install pillow-heif` to read HEIC photos from iPhones.
- Optional: Ollama (ollama.com) with a model, for the "Tidy with local AI" button.

## How to run it from the script

```
python3 open_ocr.py                    opens the window
python3 open_ocr.py --read FILE...     prints the text of each file, no window
python3 open_ocr.py --version          prints the version
```

Settings are kept in an "EarthLight Tools" folder in your user settings (Application Support on macOS, AppData on Windows, ~/.config on Linux).

## Privacy

Your pictures and text never leave your computer. The only time Open OCR uses the internet is when you choose "More languages": it then downloads that language file from Tesseract's official collection on GitHub. The local AI tidy talks only to Ollama on your own computer (127.0.0.1).

## Third-party software

- Tesseract: Apache-2.0
- pytesseract: Apache-2.0
- Pillow: MIT-CMU (HPND)
- pypdfium2: Apache-2.0 or BSD-3-Clause (PDFium: BSD-3-Clause)
- reportlab: BSD
- pyttsx3: MPL-2.0
- pillow-heif (optional): BSD-3-Clause
- Tesseract language files (tessdata_fast): Apache-2.0

## Licence

Free software, MIT licence, from EarthLight (earthlight.ca). Check your download is EarthLight's exact file at earthlight.ca/verify/
