# co-docs-watcher — command reference

Monitors documents published on RAD/CVM for a watch list of companies, downloads new
deliveries, organizes them by delivery date, and maintains a local reading queue under
`documents_root/_inbox/`.

`run` does one complete pass and exits; there is no daemon. Schedule it with cron, launchd or
whatever you already use, or run the [container](#deployment), which schedules itself.

```bash
co-docs-watcher doctor          # check config, roots, timezone, windows, source
co-docs-watcher add PETR4
co-docs-watcher run             # the full sweep: discovery.days
co-docs-watcher run --monitor   # the frequent profile: discovery.monitor_days
```

`python -m co_docs_watcher …` is the same command. Run without a subcommand, it prints the
help.

Schedule both: a frequent `run --monitor` and one daily `run`. Only the full sweep sees
replacements and cancellations of documents older than `discovery.monitor_days`.

## Configuration

The configuration file is discovered in this order — first hit wins:

1. `--config PATH` (valid before or after the subcommand)
2. `$CO_WATCHER_CONFIG`
3. `./config.toml`
4. `./co-docs-watcher.toml`
5. `~/.config/co-docs-watcher/config.toml`
6. built-in defaults (logs a warning: the defaults point at `./var/…` relative to the
   current directory)

A path named by `--config` or `$CO_WATCHER_CONFIG` that does not exist refuses to start.
Unknown sections and unknown keys are rejected.

`data_root`, `documents_root` and `logs_root` may be absolute, or relative to the **directory
of the configuration file**, whatever directory you run from.

`config.example.toml` at the repository root is a commented copy of the file below:

```bash
cp config.example.toml config.toml
```

```toml
[paths]
data_root = "var/data"           # private: watch list, manifest, lock, cache
documents_root = "var/documents" # the shareable archive
logs_root = "var/logs"           # holds co-docs-watcher.log

[logging]
max_bytes = 5242880            # bytes before the log file rotates
backups = 5                    # rotations kept

[retention]
days = 7                       # retained dates, including today

[discovery]
days = 7                       # swept by `run`; defaults to retention.days, never exceeds it
monitor_days = 2               # swept by `run --monitor`; never exceeds discovery.days

[files]
directory_mode = 0o755         # every directory created under documents_root
file_mode = 0o644              # every document, member and inbox index placed there

[registry]
max_age_days = 7               # days a cached FCA package is used without re-downloading

[source]
timezone = "America/Sao_Paulo" # anchors dates, directory names, log timestamps
min_request_interval = 15.0    # seconds between requests; the backend is fragile
max_requests_per_run = 200     # safety fuse for a single run
max_listing_bytes = 67108864   # cap on one listing answer, read as it streams in
max_download_bytes = 268435456 # cap on one download, read as it streams in
max_extracted_bytes = 1073741824  # cap on what one container may inflate to
retries = 3                    # attempts after a transient failure
backoff_initial = 15.0         # first wait between attempts; never below min_request_interval
backoff_factor = 4.0           # the wait is multiplied by this each attempt
max_document_attempts = 3      # failed downloads one document gets, counted across runs
fre_reading_pdf = false        # ask the source to render the PDF an FRE package omits
base_url = "https://www.rad.cvm.gov.br/ENETWeb/"  # override only for a test server or mirror

[prefix_overrides]
# Folder names, keyed by CVM code, for when the resolver's pick is humanly wrong.
"003549" = "SCHLOSSER"
```

## Exit codes

| Code | Meaning |
|---:|---|
| `0` | clean |
| `1` | ran with isolated failures (a document, a company, the registry refresh), or a query that matched nothing or too much |
| `2` | invalid configuration or arguments (also: unreadable watch list, manifest newer than this build) |
| `3` | another instance holds the lock |
| `4` | the source demanded a captcha — do not retry; reduce frequency |

## Subcommands

### `doctor`

Checks everything a run depends on, one line per finding: configuration file, roots,
timezone, discovery windows, watch list, registry cache, and the source (one real request).
Exits `0` when everything passed, `1` when something failed, `4` when the source demanded a
captcha.

It also reports watched companies whose name or ticker changed in the registry. That is not a
failure: the next run updates them.

### `add QUERY`

Resolves a company against the FCA registry and appends it to the watch list. `QUERY` is
tried as ticker, CNPJ, CVM code, and part of the legal name, current then previous; the first
that matches wins. Quote a name with spaces.

```bash
co-docs-watcher add PETR4
co-docs-watcher add 33.000.167/0001-01
co-docs-watcher add "banco do brasil"
```

`--ticker`, `--cnpj`, `--cvm-code` and `--name` force one method: `add --name vale` searches
names only, although `VALE` is also a ticker.

When several companies match, `add` numbers them and asks which one you meant; Enter cancels
and writes nothing. Adding a company that is already watched changes nothing and says so.

```
$ co-docs-watcher add bradesco
'bradesco' matches 2 companies by legal_name:

  1  019640  BRADESCO LEASING S.A. ARREND MERCANTIL  (no trading code)
  2  000906  BCO BRADESCO S.A.  (BBDC3, BBDC4)

choose 1-2, or Enter to cancel: 2
added: 000906  BCO BRADESCO S.A.  -> BBDC/
```

With input or output redirected there is nobody to ask, so an ambiguous query is refused with
the candidates listed (exit `1`).

If the registry cannot be fetched or read, `add` fails (exit `1`); `run` is unaffected.

### `list [QUERY]`

Prints the watch list, ordered by prefix. `QUERY` narrows by prefix, ticker, or CVM code, and
by part of the legal name only when none of those match.

### `rm QUERY`

Removes one company from the watch list. `QUERY` is matched the way `list` matches it. A
prefix, ticker or CVM code removes the company directly; a match by part of the name asks for
confirmation, and several matches are numbered for you to choose. With input or output
redirected nothing is asked: a single match is removed and several are refused (exit `1`).

Files already in the archive are not touched. `add` puts the company back.

### `resolve QUERY` (same flags as `add`)

Shows exactly what `add` would write — CVM code, folder prefix and how it was chosen,
match stage, legal name — without writing anything.

### `run [--monitor]`

One complete pass: repairs what an interrupted run left, refreshes the registry if stale,
sweeps the discovery window, removes what was replaced or cancelled, downloads what is new,
purges what aged out, and rewrites the inbox. It ends with a summary of each step.

A company that changes its ticker or legal name is followed automatically. Folders already on
disk are not renamed, and a prefix set in `[prefix_overrides]` stays.

`--monitor` sweeps `discovery.monitor_days` instead of `discovery.days` and changes nothing
else. It warns when the last full sweep is older than the retention window.

### `reconcile`

Repairs what an interrupted run left: settles downloads in flight, applies pending removals,
empties `.tmp/`, and regenerates the inbox. `run` already does this.

### `purge`

Deletes the date directories and inbox indexes older than the retention window. `run` already
does this; use it to apply a shorter window without sweeping.

### `status`

Prints the configuration in use, the windows, the number of watched companies, the documents
per state, and the date of the last completed sweep. Changes nothing and uses no network.

Documents not on disk yet are listed with their last failure. Each one gets
`source.max_document_attempts` failed attempts (3 by default) and then stays `failed`.

## The watch list

`data_root/companies.yaml` can be edited by hand: order, comments and formatting are kept, and
an edit made while the watcher is writing wins.

- `cvm_code`: `009512`, or `00951-2` as the source prints it.
- `prefix`: the folder name, with letters, digits and hyphens, at most 24 characters.

Every run updates `prefix` and `legal_name` from the registry. To fix a folder name, use
`[prefix_overrides]`. An invalid entry stops the watcher with exit `2`.

## The archive

```
documents_root/
├── _inbox/2026-08-24.md       # the reading queue: regenerated every run, edits are lost
├── 2026-08-24/PETR/…          # delivery date, then company folder
└── .tmp/                      # download staging; emptied on every start
```

A day's index links to what each watched company delivered, and mentions documents that were
cancelled or could not be downloaded.

A Formulário de Referência arrives as XML, without a PDF. Set `source.fre_reading_pdf = true`
to have the source render one, at five extra requests and about half a minute per document.

## Deployment

A container that schedules both profiles itself.

```bash
cp config.example.toml config.toml         # windows, retention, modes
cp .env.example .env                       # the image tag, schedules, identity, the host paths
mkdir -p var/data var/documents var/logs   # otherwise Docker creates them as root
docker compose up -d
```

Copy `config.toml` before the first start; the container refuses to start without it. The
image is `ghcr.io/landlord7284/co-docs-watcher`, for `linux/amd64` and `linux/arm64`.

### Updating

```bash
docker compose pull
docker compose up -d
```

`IMAGE_TAG` in `.env` chooses the version: `latest` follows `main`, `0.2` follows the patches
of that minor, `0.2.0` never moves, and `sha-<short>` is a single build.

### Running commands

```bash
docker compose run --rm watcher doctor
docker compose run --rm watcher add PETR4
docker compose run --rm watcher status
docker compose run --rm watcher run --monitor
```

An alias in `~/.zshrc` or `~/.bashrc` makes them read like a local install:

```bash
alias co-docs-watcher='docker compose -f /path/to/compose.yaml run --rm watcher'
```

Exit `3` means a scheduled run is in progress; try again when it finishes.

### The environment

Set these in `.env` and apply them with `docker compose up -d`.

| Variable | Default | Meaning |
|---|---|---|
| `MONITOR_SCHEDULE` | `0 0,9-23 * * *` | when `run --monitor` fires |
| `MONITOR_ENABLED` | `true` | `false` turns the monitor off |
| `SWEEP_SCHEDULE` | `0 8 * * *` | when `run` fires |
| `SWEEP_ENABLED` | `true` | `false` turns the full sweep off; the monitor will warn that it is missing |
| `RUN_ON_START` | `sweep` | what a container start runs: `sweep`, `monitor` or `none` |
| `PUID` / `PGID` | `1000` | the user and group that own the files; cannot be root |
| `DATA_ROOT` | `./var/data` | host directory for private state; must be a **local** filesystem, not SMB/NFS |
| `DOCUMENTS_ROOT` | `./var/documents` | host directory for the archive; this is the one to share |
| `LOGS_ROOT` | `./var/logs` | host directory for the log file |

To use a default, comment the line out with `#`; do not leave the value empty. The container
refuses to start with both profiles disabled.

The three host directories must be writable by `PUID`/`PGID`; the container does not change
their owner. Keep the roots in `config.toml` relative: they resolve to the mounts under
`/watcher/var/`, and the rest of the container is read-only.
