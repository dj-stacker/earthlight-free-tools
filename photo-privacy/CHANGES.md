# Changes

## 1.0.0, 14 Dec 2026

First public release.

Changes from the internal version (a module inside EarthLight's website add-on):

- Now a standalone command-line program: `photo_privacy.py FILE_OR_FOLDER [...]` with `--out`, `--dry-run`, `--in-place`, `--recursive`, `--keep-rights`, `--keep-heic` and `--version`.
- Cleaned copies are written as `NAME_clean.EXT` (or into the `--out` folder). Originals are never overwritten unless `--in-place` is given, and `--out` pointing at the original's own folder still cannot overwrite it.
- Files are written through a temporary file and then moved into place, so a failed run never leaves a half-written file.
- One file that cannot be cleaned no longer stops the rest; the exit code is 1 if any file failed.
- New header with name, version, description, licence, requirements and how to run; added a `VERSION` constant.
- Removed website-specific wording and internal fix labels from comments. The ffmpeg safety rules themselves are unchanged.
- All scrubbing functions are unchanged. No website code is imported.
