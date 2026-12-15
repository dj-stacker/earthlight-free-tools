# Changes

## 2.0, 14 Dec 2026

First public release.

Changes from the internal version:

- Renamed the file to `keyless_till.py` and rewrote the top header: name, version, plain description, EarthLight free-software and MIT licence line, requirements, how to run, and a short safety note.
- Added a `--version` flag.
- Added a comment in the self-test saying that every key and address in it is a published BIP test value, not a real wallet.
- Renamed an internal invoice label used only by the offline tests to a neutral "TEST".
- `--install-service` now works from a packaged app: when running as a frozen executable it registers the executable itself instead of a script path that does not exist inside the app.
- Added README.md, LICENSE (MIT), CHANGES.md and build.json.

Nothing else was changed. The payment logic, database format, settings and API are the same as the internal 2.0, and an existing 1.0 or 2.0 database carries on unchanged.
