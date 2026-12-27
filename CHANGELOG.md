# Changelog

What changes for whoever runs `co-docs-watcher`. Versions follow
[Semantic Versioning](https://semver.org/); before 1.0.0, any release may change behavior.

## [Unreleased]

## [0.2.1] - 2026-12-27

### Added
- `rm` accepts a ticker (`rm PETR4`), and so does `list`.
- `rm` numbers the candidates when several companies match, and confirms a match by part of the name. Without a terminal nothing is asked.
- `resolve` offers the same choice as `add` when a query is ambiguous.

### Changed
- `list` and `rm` match a prefix, ticker or CVM code before part of a name: `rm PETR` no longer collides with PETRORECÔNCAVO.
- Query errors are plain `error:` lines on stderr and are no longer written to the log file.
- Shorter `USAGE.md`: what to do, without the design rationale.
- The help groups commands by everyday use and maintenance, with examples. Running without a subcommand prints it; the exit code is still `2`.

### Fixed
- `add --name` and the other typed flags search only the field they name. `add --name vale` used to be refused because `VALE` is also a ticker.
- Digits inside a `list` or `rm` query are no longer read as a CVM code.

### Upgrading
- No configuration or data changes. `run`, `run --monitor`, every flag and every exit code stay the same.
- Scripts that parse query errors, or that rely on `list X` or `rm X` mixing prefix and name matches, need a look. In scripts, name a company by its CVM code.

## [0.2.0] - 2026-12-27

### Added
- Optional reading PDF for FRE filings (`source.fre_reading_pdf`, off by default; five extra requests per document).
- `run` ends with a summary table of what each step did.
- The watch list follows the registry: a new ticker or legal name is picked up by the next run. Folders already written are not renamed.
- `doctor` reports differences between the watch list and the registry.
- New `[source]` keys for size limits, retry and backoff policy, and attempts per document.

### Changed
- `list` prints a header and sorts by prefix.
- Default schedules: monitor at midnight and hourly from 09:00 to 23:00, full sweep at 08:00.
- Deployment quickstart creates the three data directories before the first start.

### Fixed
- Ticker roots no longer keep a class digit (`KLBN1` is now `KLBN`).
- A full disk or unwritable archive no longer spends a document's retry budget.
- A failed removal keeps its manifest rows, and one bad row or index no longer stops the run.
- A container never overwrites a directory it cannot identify as its own.
- Corrupt containers, corrupt manifests, malformed registry files and unwritable caches are reported as errors instead of tracebacks.

### Upgrading
- `cvm_code` and `prefix` in `companies.yaml` and in `[prefix_overrides]` are strictly validated. Prefixes are limited to 24 characters (previously 32 in the configuration).
- Watched companies may move to a new folder name on the first run.
- Schedules already set in `.env` are unchanged.

## [0.1.0] - 2026-08-27

First release: a watch list resolved against the FCA registry, a daily sweep of RAD/CVM
filtered locally, downloads validated by content signature, a sliding retention window, a
per-day inbox index, and a container that schedules itself.

[Unreleased]: https://github.com/Landlord7284/co-docs-watcher/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/Landlord7284/co-docs-watcher/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Landlord7284/co-docs-watcher/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Landlord7284/co-docs-watcher/releases/tag/v0.1.0
