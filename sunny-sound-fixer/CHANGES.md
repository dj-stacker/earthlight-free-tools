# Changes

## 1.0.0 (14 Dec 2026)

First public release.

Changes from the internal version:

- New header: program name, version, plain description, licence, requirements and how to run.
- Added a `VERSION = "1.0.0"` constant and a `--version` option.
- First-run package install is skipped when running as a packaged app (.app or .exe).
- The "Install AI engine" button is hidden in packaged apps, which cannot install packages into themselves; the built-in cleaner is used there.
- The file report now uses a plain hyphen instead of an em dash between a value and its verdict.
- A code comment example path was made neutral.
- Added README.md, LICENSE (MIT) and build.json.

No change to how sound is measured, processed or saved.
