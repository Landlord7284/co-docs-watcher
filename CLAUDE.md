# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

`co-docs-watcher` monitors documents published on RAD/CVM (the Brazilian securities regulator's filing system) for a watch list of companies, downloads new deliveries, organizes them by delivery date, and maintains a local reading queue.

It is a **reading queue for people**: success is opening the day's folder and seeing what was published, not historical completeness. The focus is material facts, notices, and general filings; DFP and ITR are archived because they arrive in the same flow.

Out of scope: parsing document content, long-term preservation, and heuristic correlation between versions — the source provides supersession ready-made.

## Documentation

| File | Role |
|---|---|
| `CLAUDE.md` | this file — scope, conventions, architecture, invariants |
| `README.md` | the public front page: what the project is, install, the five commands, links |
| `CHANGELOG.md` | what each release changes for whoever runs it, incompatibilities and upgrade steps included; the one document that records history, and never a copy of the commit log |
| `docs/fonte-rad.md` | full observed contract of the RAD/ENETWeb source, with measurement dates and payload examples |
| `USAGE.md` | user-facing command reference and deployment guide, kept in step with the CLI and the container |

Where documentation and code diverge, the code wins and the document is corrected. Violating an invariant requires explicit declaration and justification here. Every claim about the source carries the date it was measured, because the CVM publishes no API contract.

User-facing documents (`README.md`, `USAGE.md`) state what to do, without design rationale.

## Language rule (strict)

All code, configuration, file names, database schema, log output, comments, docstrings, commit messages, and technical documentation are in **English**. `docs/fonte-rad.md` and day-to-day conversation may be in **pt-BR**. A concept discussed in Portuguese is translated when it becomes a name, never transliterated.

The only exception is data that is not ours: RAD wire-format names (`temErro`, `SolicitarCaptcha`, `numSequencia`, `numVersao`, `numProtocolo`) are quoted literally when describing the wire, and take English names as model attributes — `numSequencia` → `document_id`, `numVersao` → `version`, `numProtocolo` → `protocol`. `CNPJ` keeps its regulatory name.

## Commands

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                  # unit + contract + integration
.venv/bin/pytest -m live          # re-measures the real source (slow, needs network)
.venv/bin/ruff check src tests
```

Run a single test with `pytest path/to/test_file.py::test_name`. The `live` marker is deselected by default.

### CLI

The canonical mode is **one-shot**. There is no daemon inside the package.

```bash
python -m co_docs_watcher doctor                # config, roots, timezone, source
python -m co_docs_watcher add PETR4             # ticker, CNPJ, CVM code, or part of a name
python -m co_docs_watcher add --name vale       # a flag forces one search method
python -m co_docs_watcher run                   # the canonical mode: sweeps discovery.days
python -m co_docs_watcher run --monitor         # the frequent profile: sweeps discovery.monitor_days
```

Subcommands, in the two groups the help lists them in: `run [--monitor]`, `status`, `list [QUERY]`, `add QUERY`, `rm QUERY` for everyday use; `doctor`, `resolve QUERY`, `reconcile`, `purge` for setup and maintenance. Running without a subcommand prints the help and exits `2`. `run` takes a profile flag and never a number: retuning a window is a configuration edit. `doctor` and `status` print both discovery windows and which profile sweeps each.

| Exit code | Meaning |
|---:|---|
| `0` | clean |
| `1` | ran with isolated failures |
| `2` | invalid configuration or arguments |
| `3` | another instance holds the lock |
| `4` | the source demanded a captcha — reduce frequency |

Exit code `4` is not a transient failure: retrying makes it worse.

`run` ends by printing a table on stdout, one row per step. Its shape never varies: every counter is printed even when zero, a step not reached says `not reached`, and a run the source cut short says on its result row that the counters are partial. It is CLI output, not a log record. The bytes `fetch` reports are read off the placed files, not the responses.

Flag names are English. `--config` is valid before or after the subcommand. A flag whose destination differs from its option string needs an explicit `metavar`, or `argparse` leaks the internal name into the help.

Config discovery, in order: `--config` → `$CO_WATCHER_CONFIG` → `./config.toml` → `./co-docs-watcher.toml` → `~/.config/co-docs-watcher/config.toml` → built-in defaults, which **log a warning** because they point at `./var/…`. A path named by `--config` or `$CO_WATCHER_CONFIG` that does not exist refuses to start. Unknown sections and keys are rejected. Relative roots resolve against the **directory of the configuration file**, never the working directory, so the archive is the same by hand and from cron.

| Key | Default | Meaning |
|---|---|---|
| `paths.data_root` | `./var/data` (fallback only) — relative to the config file | private root: YAML, manifest, lock, FCA cache |
| `paths.documents_root` | `./var/documents` (fallback only) — relative to the config file | the shareable archive, and `.tmp/` |
| `paths.logs_root` | `./var/logs` (fallback only) — relative to the config file | holds `co-docs-watcher.log` |
| `logging.max_bytes` | `5242880` | bytes the log file reaches before it rotates |
| `logging.backups` | `5` | rotated log files kept |
| `retention.days` | `7` | `N`, retained dates **including today** |
| `discovery.days` | `retention.days` | dates swept by `run`, ending today; capped by retention |
| `discovery.monitor_days` | `2` | dates swept by `run --monitor`; capped by `discovery.days` |
| `files.directory_mode` | `0o755` | mode of every directory created under `documents_root` |
| `files.file_mode` | `0o644` | mode of every file placed under `documents_root` |
| `registry.max_age_days` | `7` | days a cached FCA package is used without re-downloading |
| `source.timezone` | `America/Sao_Paulo` | anchors dates, directory names, and log timestamps |
| `source.min_request_interval` | `15.0` | seconds between requests; the backend is fragile |
| `source.max_requests_per_run` | `200` | safety fuse for a single run |
| `source.max_listing_bytes` | `67108864` | what one listing answer may weigh, counted as it streams |
| `source.max_download_bytes` | `268435456` | what one download may weigh, counted as it streams |
| `source.max_extracted_bytes` | `1073741824` | what one container may inflate to, uncompressed |
| `source.retries` | `3` | attempts after a transient failure; `0` disables them |
| `source.backoff_initial` | `15.0` | first wait between attempts; refused below `min_request_interval` |
| `source.backoff_factor` | `4.0` | what the wait is multiplied by each attempt |
| `source.max_document_attempts` | `3` | failed downloads one document gets, counted across runs and never reset |
| `source.fre_reading_pdf` | `false` | whether a run asks the source to render the reading PDF an FRE container does not carry |
| `source.base_url` | `https://www.rad.cvm.gov.br/ENETWeb/` | overridden only to point a test server or a mirror |

`[prefix_overrides]` maps a CVM code to a folder name — `"003549" = "SCHLOSSER"`. Its keys are data, not schema, but each must still *read* as a CVM code. Keys and values are validated, never repaired.

## Deployment

Unattended operation is a container that schedules itself, beside the package: `Dockerfile`, `compose.yaml`, `docker/entrypoint.sh`, `docker/run-profile.sh`, `docker/config-timezone.py`, `.env.example` and the `docker-publish` workflow. Nothing under `src/` knows it exists, and the scheduler fires the same one-shot a shell runs.

- **The scheduler is in the image**: `supercronic`, pinned by version and verified by digest, with a crontab rendered from the environment at every start. No host cron, `docker exec`, or Docker socket: a scheduler outside has to reach in, and fails quietly when the socket is tightened or the running container is an old build.
- **The image is published, and compose pulls it.** `ghcr.io/landlord7284/co-docs-watcher`, for `linux/amd64` and `linux/arm64`, built by `.github/workflows/docker-publish.yml` only from a tree that passes the CI workflow. A push to `main` moves `latest`, a `v*` tag publishes the version and its major.minor, and every build carries `sha-<short>`. `IMAGE_TAG` in `.env` picks one; updating is `docker compose pull` **and** `docker compose up -d`. The git tag and `version` in `pyproject.toml` are one number.
- **Schedules live in the environment, windows in the configuration file.** The crontab carries a profile name and never a number. The shipped cadence is the monitor at midnight and hourly from 09:00 to 23:00, and the full sweep daily at 08:00: about 39 listing requests a day. Neither the image nor the entrypoint may push it closer to `source.min_request_interval` or `source.max_requests_per_run`.
- **Exit `3` is mapped to `0` on the scheduled path, and there alone**: a monitor firing during the daily sweep did nothing wrong. Every other code passes through; `4` must reach whoever watches the container. An ad-hoc `docker compose run --rm watcher …` reports `3` unchanged.
- **`RUN_ON_START` defaults to the full sweep**, because a start usually follows a gap the monitor's two days cannot see. A catch-up that fails is reported and never stops the scheduler.
- **`TZ` is derived from `source.timezone`**, by the entrypoint, after the privilege drop and before the ad-hoc branch, so `doctor` reports the scheduler's zone. Refused with exit `2`: a `CO_WATCHER_CONFIG` that is empty or not a file, a `[source]` without `timezone`, a zone the system zone database does not have (the scheduler would silently use UTC), and an environment `TZ` that contradicts the declaration. A `TZ` that agrees is accepted.
- **`PUID`/`PGID` are the identity, `[files]` the modes.** The entrypoint drops from root to that identity before anything else runs and never chowns a mount. The schedules, their `*_ENABLED` flags and `RUN_ON_START` are defaulted on unset and never on empty, and a container that would schedule nothing refuses to start.

**There is one configuration file, and the container mounts it** at `/watcher/config.toml`, with the three host directories at `/watcher/var/data`, `/watcher/var/documents` and `/watcher/var/logs`, where its relative roots resolve. `.env` answers where the directories are on the host and when each profile fires; `config.toml` answers how far back, how long, and with which modes.

The container filesystem is read-only apart from `/tmp` and those mounts, so an absolute root that lands elsewhere fails instead of archiving into the container's own layer. `data_root` must be local to the host, because SQLite locking over SMB/NFS is unreliable; `documents_root` is the one that goes on the share.

## Architecture

Python 3.12+. Dependency ceiling: `httpx`, `ruamel.yaml` (comments survive YAML rewrites), `tzdata` (a minimal Linux image ships no IANA database), and nothing else beyond the standard library.

```
src/co_docs_watcher/
├── cli.py            entry point, subcommands, exit codes
├── archive_modes.py  the declared creation modes, and the three ways they are applied
├── clock.py          source timezone, window, directory names
├── config.py         TOML discovery and loading
├── errors.py         exception hierarchy
├── lock.py           flock
├── logging_setup.py  formatTime anchored on the source timezone, and the log file
├── models.py         the neutral core: SourceDocument, LocalState, Delivery
├── run.py            orchestration of one run
├── summary.py        the run report, rendered as the table `run` prints when it ends
├── source.py         the Source protocol the pipeline depends on
├── text.py           identifier normalization and folder-safe names
├── cvm/              FCA registry: who the companies are, independently of what they publish
│   ├── registry.py   records, package parsing, the 1:1 guard
│   ├── cache.py      yearly packages, staleness, refresh that cannot poison the cache
│   ├── search.py     ticker -> CNPJ -> CD_CVM -> legal name
│   └── ticker.py     the root rule and the fallback chain
├── rad/              the source — nothing outside imports from here
│   ├── client.py     POST, backoff, temErro translation
│   ├── listing.py    window sweep -> list[SourceDocument]
│   ├── schema.py     the 12 fields -> SourceDocument
│   ├── download.py   GET, content sniffing, ZIP extraction
│   ├── reading_pdf.py the session-bound chain that renders what a container omits
│   └── vocabulary.py category table copied from cboDocumentos
├── manifest/         db.py (connection, pragmas, migrations) + repo.py (repositories)
├── scope/            the watch list: which companies this archive is about
│   ├── models.py     what an entry stores, and why it stores it
│   ├── store.py      round-trip YAML, hash guard, atomic rewrite
│   └── resolver.py   a query -> an entry
└── pipeline/         discover, fetch, reconcile, purge, inbox
```

**No module outside `rad/` imports `rad/`**, and an architecture test enforces it. The single exception is `run.py`, the composition root, which builds the adapter and hands it to the pipeline as a `Source`; test modules are exempt. The pipeline depends on the `Source` protocol in `source.py`, and the manifest stores `SourceDocument`, a neutral dataclass — never the source row.

### One run

1. **lock** — `flock` on `data_root`.
2. **reconcile** — intermediate states left by an interrupted run.
3. **registry** — refresh the FCA if stale, and settle the watch list against it: `prefix`, `prefix_source` and `legal_name` follow the registry, keyed on the CVM code. Failure here blocks new registrations, never monitoring.
4. **discover** — one sweep per day of the discovery window, **most recent day first**, filtered locally against the watched CVM codes. `Ativo` goes to the queue; `Inativo`/`Cancelado` remove what is already on disk, in the same run.
5. **fetch** — download to `.tmp/`, validate, extract if ZIP, atomic `rename`. The queue drains **most recent delivery date first**, publication order kept within a day.
6. **purge** — whatever aged out of the window.
7. **inbox** — regenerate the index of *every* day in the window, because a document can be deactivated days after it was filed. A past day is rewritten, never invented: the first run fabricates no indexes.

### SQLite

`PRAGMA journal_mode = WAL`, `synchronous = NORMAL`, `foreign_keys = ON`, `busy_timeout = 30000`. The journal mode is read back, and a manifest that did not open in WAL **refuses to open**. Migrations are versioned by `PRAGMA user_version`; a schema newer than the build **refuses to open**. No HTTP request happens inside an open transaction. Every write goes through an explicit `BEGIN IMMEDIATE` whose commit is guarded like its body, since a transaction left open would fail every write after it.

Four tables: `documents` (keyed `(document_id, version)`, with the source's `status` and our `local_state`), `document_files` (one row per file, with `sha256`, size, and the stability marker; cascades on delete), `download_attempts` (the lifetime retry budget per document, and the failure `status` reports verbatim), and `sync_state` (the watermark).

## Archive layout

Delivery date is the axis; within it, the company is the folder. No empty folders are created.

```
documents_root/
├── _inbox/
│   ├── 2026-08-24.md
│   └── 2026-08-21.md
├── 2026-08-24/
│   ├── PETR/
│   │   ├── Fato-Relevante_160310_V01.pdf
│   │   └── ITR/
│   │       ├── ITR_160282_V01.pdf
│   │       ├── 009512ITR30-06-2026v1.xml
│   │       └── ...
│   └── VALE/
│       └── Aviso-aos-Acionistas_160295_V01.pdf
└── .tmp/
```

**A subfolder is for structured packages only.** A delivery that is one filing lands as one named PDF in the company's folder, whether the source answered a bare PDF or a container the adapter unwrapped.

- **An IPE container is unwrapped at the boundary and never reaches the archive.** It is a ZIP with exactly two members: `InformacoesPeriodicasEventuais.xml`, an envelope, and the filing under an invented `.ipe` extension. The envelope is validated, read for the extension it declares, and discarded; the attachment becomes the delivery's single file. An envelope with any other number of attachments, or whose attachment is itself a container, is archived whole.
- **The generated PDF inside a structured ZIP is renamed** in the watcher's convention, because its original name carries the generation instant. Other members keep their origin names.
- **A reading copy the watcher asked for is filed exactly like one the container carried**: in the category subfolder, under the imposed name, marked unstable. A container that already carries one is never asked again.
- **A category subfolder carries identity in the PDF name, not the directory.** When two structured deliveries of one category would collide on a day, the subfolder gains a `_V{version}` suffix.
- **`.tmp/` lives under `documents_root`**, so `rename` stays atomic within one filesystem.

The inbox index includes the subject (listing field 11). It also mentions documents cancelled at the source, on the day observed, and documents the watcher could not fetch.

## Company identity

Folders are named by the ticker root from the FCA registry, with fallbacks. The root rule:

```
^([A-Z][A-Z0-9]{3,}?)(\d{1,2}[A-Z]?)$
```

Group 1 is the root and is **lazy**, handing every class digit to group 2 — `PETR4 → PETR`, `POMO3/POMO4 → POMO`, `EQMA3B → EQMA`, `B3SA3 → B3SA`, `KLBN11 → KLBN`, `GOLL54 → GOLL`. When a company carries more than one root (`SC303`/`SCL04`), **the shorter root wins**, ties break alphabetically, and `[prefix_overrides]` is where an operator disagrees. Measured on the 2026 FCA (2026-08-26): 346 of 675 companies carry a valid root, 2 carry more than one, no root collides between companies, and `CNPJ → CD_CVM` is strictly 1:1 in both directions.

`Codigo_Negociacao` is free text and often junk (`'NÃO HÁ'`, `'B3'`, bare numbers), so the resolver **validates the root against the rule** and falls back when it fails. Codes without a class digit that match `^[A-Z]{4,5}$` (`LMED`, `TEGA`) already are the root.

Fallback chain: **1)** validated ticker root (`PETR`) → **2)** reduced, sanitized legal name (`PLASCAR-PARTICIPACOES`) → **3)** zero-padded CVM code (`009512`).

The folder name is a **snapshot of what the company is called now, not identity**: it is re-derived on every run, and a directory already written is never renamed. Identity lives in the manifest and in `(id, version)` inside the file name. After a rename, old days keep the old folder, and one day may hold both.

Registry search resolves **ticker → CNPJ → CVM code**, then a normalized substring of `Nome_Empresarial`, then of `Nome_Empresarial_Anterior` — 495 of the 675 companies in the 2026 FCA have a previous name (2026-08-24).

### The registry (condensed contract)

The FCA (*Formulário Cadastral*) is the annual registration form, published as CVM open data at `https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{year}.zip` — public, unauthenticated, one ZIP per year of ISO-8859-1 CSVs delimited by `;`. Measured 2026-08-24: the 2026 package is 359 387 bytes and holds 675 companies.

- **Two members are read**: `fca_cia_aberta_geral_{year}.csv` for identity (`CNPJ_Companhia`, `Codigo_CVM`, `Nome_Empresarial`, `Nome_Empresarial_Anterior`, `Situacao_Registro_CVM`) and `fca_cia_aberta_valor_mobiliario_{year}.csv` for trading codes. A missing member or column aborts the parse.
- **Two years are always read**, the previous as the base and the current on top, because a yearly package holds only companies that filed that year. A year not published yet (every January) is expected.
- **The latest version per company is re-derived** from `(Versao, ID_Documento)`, and trading codes are joined on that version's `ID_Documento`. The published member already arrives reduced, but nobody promised it.
- **Only codes with an empty `Data_Fim_Negociacao` are active** (55 of 963 rows carried an end date on 2026-08-24). `Codigo_Negociacao` also arrives in lower case (`tgma3`) or empty.
- **A trading code a company stops using disappears** from the newer package, with no `Data_Fim_Negociacao` (measured 2026-08-27 on the Odontoprev → Bradsaúde rename): the registry carries a previous legal name and never a previous trading code.
- **The cache is under `data_root/cvm-cache/`**, one file per year, refreshed when older than `registry.max_age_days`. A download that fails, arrives corrupt, or exceeds the size cap **never replaces the cached snapshot**. Only the absence of any usable snapshot raises, and that blocks `add`, never `run`.

### The watch list

`data_root/companies.yaml` belongs to the operator. The watcher appends entries, removes them, and re-derives `prefix`, `prefix_source` and `legal_name` on every run; `matched_by` records how the company was *found* and never changes. One key, `companies`, one entry per company:

```yaml
companies:
  - cvm_code: '009512'      # what the sweep is filtered against
    prefix: PETR            # the folder name — follows the registry; folders on disk never move
    prefix_source: ticker   # override | ticker | legal_name | cvm_code
    matched_by: ticker      # ticker | cnpj | cvm_code | legal_name | previous_legal_name
    legal_name: PETROLEO BRASILEIRO S.A. PETROBRAS
```

Entries are **appended, never sorted**. An entry that fails to parse aborts the load: skipping it would stop monitoring a company in silence. `cvm_code` and `prefix` are checked for shape on every load and never repaired, because digits distilled out of free text name another company, and `prefix` is joined to `documents_root` (it satisfies the same `PREFIX_RULE` as `[prefix_overrides]`). `00951-2` is an accepted spelling of a code.

`add` never chooses between candidates itself: with a terminal on both stdin and stdout it numbers them and asks, and an empty answer cancels; otherwise the query is refused with the candidates. `resolve` asks the same way. A typed flag restricts the search to its own stage, so `--name vale` searches names although `VALE` is a ticker root.

`rm` and `list` match against the watch list, and an identifier outranks a name: prefix, CVM code, ticker root, and only then a substring of the legal name. `rm` acts at once on an identifier, numbers several matches, and confirms a single match by name (`PETR` is also inside PETRORECÔNCAVO). Without a terminal nothing is asked: one match is removed, several are refused.

The prompt lives in `cli.py` alone — the resolver takes a `Chooser` and nothing below the CLI ever reads from stdin.

## Document identity and states

Publication identity is `(num_sequencia, num_versao)`. It is not lineage identity: **every resubmission gets a new `num_sequencia`**, so "same id, higher version" never fires. The source marks one `Ativo` per lineage and demotes the rest to `Inativo`, so supersession is a column, not a heuristic. Lineage, when needed, comes from `(cvm_code, category, reference_date)`, confirmed by `num_protocolo`.

`num_protocolo` is **persisted**: it is a required download argument.

| State | Meaning |
|---|---|
| `discovered` | Seen in the listing as `Ativo`, not yet downloaded. |
| `downloading` | In flight. Reconciled on the next start. |
| `available` | On disk, validated. |
| `skipped` | Seen, but outside current criteria. Re-evaluated every run. |
| `failed` | Spent `source.max_document_attempts` failed attempts, counted across runs and never reset. Does not block the batch, and rediscovery does not bring it back. |
| `deactivated` | Was `available`, went back to `Inativo`: file removed, row stays. |
| `cancelled` | Went `Cancelado`: file removed, and the day's inbox mentions it. |
| `purged` | Aged out of the window. Nothing more. |

`purged` means "aged out" and nothing else, which is why `deactivated` and `cancelled` exist separately.

**Content hash**: structured ZIPs are generated on demand, so two downloads of the same ITR differ in the generated PDF; standalone PDFs are stable. The hash is recorded **per file, with a stability marker**, for integrity and auditing — never for deduplication.

## The source (condensed contract)

Full contract, with measurement dates and payload examples, in `docs/fonte-rad.md`. The operational facts:

- **One PageMethod for search**: `POST …/frmConsultaExternaCVM.aspx/ListarDocumentos`, JSON in, no session, cookies, or `__VIEWSTATE`; the download is stateless too. `empresa` is a comma-separated list of six-digit CVM codes **with a leading comma**; empty means the whole market. `dataDe`/`dataAte` (`dd/MM/yyyy`, inclusive, only read with `periodo: "2"`) filter by **delivery date**.
- **Discovery is a global sweep**: one request per day of the window with `empresa` empty, filtered locally by the CVM code in field 0. No pagination or truncation observed. There are no per-company queries. Reference volume: ~450 documents/day market-wide.
- **The envelope is JSON, the content is not**: rows come in a single string, `$&&*` between rows, `$&` between fields, no escaping. The trailing row separator leaves an empty last element to discard. **Validate exactly 12 fields per row and abort the collection on divergence.** Eight of the twelve also refuse a value that is not theirs, and the four that carry prose — legal name, category, type, subject — are checked for the markers of the others, `<spanOrder>` and the download call. An exact swap of two prose fields is undetectable, as `rad/schema.py` states.
- **HTTP is always 200.** Business errors and backend failures arrive as `temErro: true` with text in `msgErro`: a retryable `TransientSourceError`, never an empty result.
- **Fields to parse**: 0 CVM code (`00951-2`), 1 legal name, 2 category, 3 type, 4 species, 5 reference date, 6 delivery date, 7 status (`Ativo`/`Inativo`/`Cancelado`), 8 version, 9 modality (`AP`/`RE`/`RC`, the third observed 2026-08-25), 10 action-icons HTML (carries the download arguments), 11 **subject**. Fields 4–6 embed a normalized sort key in `<spanOrder>` tags (`20260804`): parse that, not the display format.
- **Download** is a single GET (`frmDownloadDocumento.aspx?Tela=ext&numSequencia=…&numVersao=…&numProtocolo=…&descTipo=&CodigoInstituicao=1`) for every category. The arguments come from `OpenDownloadDocumentos(...)` in field 10. Category does not determine whether a PDF or a ZIP arrives, not even for eventual filings (measured 2026-08-24 and 2026-08-25); only the content signature decides.
- **An FRE container, unlike an ITR package, carries no reading copy, and the source can be asked for one** (measured 2026-08-28 on `161120` v3 and `161107` v4). It is what field 10's `OpenPopUpVer('frmGerenciaPaginaFRE.aspx?…')` opens, and costs five requests: the listing page, the viewer shell, the generator shell, then `CarregarMenuRelatorios` and `GerarRelatorio` (continued by `ContinuarLeituraRelatorio` until finished). The session is the credential, so every hop is walked in order and names the one before it. The answer is a fixed 16 MiB buffer padded with NUL; `BytesLidos` and `TamanhoTotal` do not give the length, so the end is the last `%%EOF`. Measured 2026-08-28: ~38 s for a 463-page, 11.1 MB PDF. `source.fre_reading_pdf` is off by default.
- **The reading copy is captcha-gated by a switch the source owns**: `hdnHabilitaCaptcha` in the viewer shell, or `V2: true` from `GerarRelatorio`. Both mean what `SolicitarCaptcha: "S"` means: stop, exit `4`, reduce frequency.
- **`Content-Type` always lies** (`text/html` for PDFs and ZIPs alike) and `Content-Disposition` names are useless. The type comes from the content signature (`%PDF-`, `PK\x03\x04`); the watcher builds the on-disk name.
- **Status and modality are not server filters**: the API always returns `Ativo`, `Inativo`, and `Cancelado` together, and the watcher filters.
- **Category filtering on the server is a trap**: a wrong code returns zero rows with no error. The watcher always requests `EST_-1,IPE_-1_-1_-1` (everything) and filters locally. If server-side filtering is ever added, copy the code table from `cboDocumentos` (in `rad/vocabulary.py`), never deduce it.
- **`SolicitarCaptcha: "S"` ends the run** with exit code `4`: no backoff, no workaround. The field is `"S"` or `"N"`; a third spelling is contract divergence, never a quiet no.
- **The backend is fragile**: it drops under load (observed after ~a dozen calls in a few minutes, staying down for about an hour). Hence exponential backoff, a per-run request cap, and a minimum interval of **15 s**, which sits *at* the estimated spacing of that failure, not beyond it. `max_requests_per_run` is a fuse, never a working figure: a run sweeps the window in 7 requests and downloads one per new document.
- **The wire format is young** (live since 06/07/2026): when the field count or the envelope changes, fail loudly, never degrade silently.

## Invariants

Violating any of these requires explicit, justified declaration in this document.

**Identity and windows**

- Identity/dedupe key is `(document_id, version)`; the content hash never dedupes.
- A rediscovered document updates mutable fields and never triggers a new download. `status` in the manifest means "last state observed within the window".
- `N` is the number of retained dates including today: `first_retained_date = today - (N-1)`. Purge, the inbox, and the retention frontier share this window. Retention is one global sliding window.
- Every run queries its whole discovery window; there is no incremental interval. The window ends today and spans `discovery.days` under `run`, `discovery.monitor_days` under `run --monitor`. It may be narrower than retention, never wider: wider would re-download what purge deletes, and is refused at configuration load.
- The window is swept and the queue drained **most recent day first**, so a run that is cut short has covered the days a reader opens first. Order belongs to the sweep and the queue, never to the window.
- The watermark records completed progress and raises alerts, never feeds the interval. Only a sweep that covered the retention window advances it; a narrower one reads it and may warn. Staleness is compared against the **retention** frontier, so without the full sweep the warning fires every day, by design.
- Date directories are `yyyy-mm-dd`, zero-padded, keyed on **delivery date**.

**Content**

- The written extension is decided by the content, never by the name it arrived under. For a **response** the signature is the only rule: an unrecognized body is refused, and no header travels past the transport. Inside a **container** the envelope's `ExtensaoArquivo` is a second hint: signature first, declaration after, validated before it names a file. An attachment that satisfies neither keeps its origin name and its container.
- Validate content; a successful parse is not enough. Reject HTML bodies even when well-formed, reject empty ZIPs or entries containing `../`, require a plausible XML root, disable external entity resolution, cap response sizes.
- An XML member is parsed under the encoding it declares and, failing that, under ISO-8859-1 before it may be refused; the error reported is the first one. The delivered bytes are stored unchanged.

**Filesystem and state**

- Archive modes are **declared, never inherited**: `files.directory_mode` and `files.file_mode` apply to every directory, document, container member, and inbox index. An explicit `chmod` follows every creation, because of the umask, `parents=True`, and `exist_ok=True`; a directory is re-stamped on every placement into it. Modes are set on the staging file or tree **before** the `os.replace` that places it. Applied in the pipeline, never in `rad/`.
- Three roots: `data_root` (private — YAML, SQLite manifest, lock, FCA cache; on a filesystem local to the process), `documents_root` (the shareable archive), and `logs_root` (the log file). All are absolute by the time anything downstream sees them. Download temporaries (`.part`) go in `documents_root/.tmp/`.
- The lock is `flock`, not a pidfile: the kernel releases it when the owner dies.
- Download state machine `discovered → downloading → available`, with startup reconciliation. Filesystem and SQLite are not one transaction: idempotency rests on the manifest plus reconciliation, never on file existence.
- YAML writes: atomic temp file + `rename`, **and** a hash comparison of the on-disk content against what was loaded. If it changed, do not overwrite; record a visible conflict and preserve the human's edit. `mtime` is not enough. Comments must survive.

**Time**

- **`source.timezone` is the only declaration of a timezone in the project**, never the host's or the container's. It governs "today", directory names, the retention frontier, the index, the watermark, and **log timestamps** (stdlib `logging` would use libc localtime). Installed once at config load; an invalid name refuses to start.
- The container's `TZ` is exported from it, and refused rather than guessed at (see Deployment). The CLI supplies `America/Sao_Paulo` for an absent key; the shell carries no default. `doctor` prints the process zone beside `source.timezone` and fails on a contradiction.

**Operation**

- Portability: nothing depends on Docker, systemd, cron, or any orchestrator; running once from a shell with a config file must work. No embedded paths, CVM codes, or personal preferences. No credentials: the source is public.
- Logging goes to the streams and to one file, always both: progress on stdout, `WARNING` and above on stderr, and every line of both to `logs_root/co-docs-watcher.log`, rotated by size. A log file that cannot be opened is reported on stderr and never costs the run. A query that matches nothing or too much is not a log record: it is a plain `error:` line on stderr.
- An isolated failure never kills the batch: a bad company or document is recorded and skipped. Severity ladder: `WARNING` transient and retryable, `ERROR` needs human action, `CRITICAL` the source contract probably changed.

## Tests

- **unit** — pure, no network, no disk beyond `tmp_path`.
- **contract** — pins the source wire format against recorded samples; this is what detects the CVM changing something.
- **integration** — the full flow against a fake server.
- **live** — marked, deselected by default; re-measures the real source.
- **shell** — the container's entrypoint and its exit-code mapping, run against stubbed binaries on `PATH`, without building an image.

An architecture test guarantees that nothing outside `rad/` imports `rad/`.

## Deferred

Per-category retention (the FRE is resubmitted several times per quarter at 8 MB each), alerts for publications by unwatched companies (the global sweep already sees them for free), and server-side category filtering — only after the MVP is validated by manual runs.
