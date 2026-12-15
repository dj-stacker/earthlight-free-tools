# Changes

## 0.1.0 (14 Dec 2026)

First public release.

Changes from the internal version:

- New header: program name, version, plain description, EarthLight credit, MIT licence, requirements and how to run.
- Added a `VERSION = "0.1.0"` constant and a `--version` option.
- Fixed: `*` and `/` caused a parse error even though the interpreter could already calculate them. Multiplication and division now work, with the usual precedence over `+` and `-`.
- Fixed: `sort(items, by="field")` crashed on an empty list. It now returns an empty list.
- Fixed: `read_json`, `read_lines` and `read_csv` now read files as UTF-8, so they behave the same on Windows as on macOS and Linux.
- The program no longer crashes on consoles that cannot display characters such as the arrow in its output; those characters are replaced instead.
- Replaced em dashes in comments and messages; tidied a few comments.
- examples.fl: added an EarthLight licence line; replaced real people's names in the named-entity example with fictional ones; renamed the "sort scores descending" step to describe what it does (keeps the lowest three).
- Added README.md, LICENSE, CHANGES.md and build.json.
