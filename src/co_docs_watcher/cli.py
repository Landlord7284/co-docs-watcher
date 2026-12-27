"""The command-line surface: subcommands, flags, and the exit-code contract.

The canonical mode is one-shot: ``run`` does one complete pass and exits. There is no daemon
in the package — a periodic mode, if it ever exists, is built on top of the one-shot, outside
of it. Everything here is glue: parsing flags, loading the configuration, and translating the
exception hierarchy into the documented exit codes. Decisions live in the modules the
subcommands call.

``--config`` is accepted before or after the subcommand, because both spellings are natural
and refusing one of them is a papercut nobody needs. Every flag whose destination differs
from its option string carries an explicit ``metavar`` — without one, ``argparse`` leaks the
internal attribute name into the help text.

This is also the only layer that talks to a human mid-command: ``add`` numbers the candidates
of an ambiguous query and asks which one. The prompt is offered only when both streams are a
terminal — with input redirected, from cron, or in a pipeline there is nobody to answer, and
the ambiguity is refused with the list. ``resolve`` and ``rm`` ask in the same way. Nothing
below the CLI ever prompts.

A query that cannot be settled is an answer to whoever typed it, not an event of the archive:
it is printed as a plain ``error:`` line on stderr and is not a log record.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from co_docs_watcher import __version__
from co_docs_watcher.clock import Clock, window_ending
from co_docs_watcher.config import Config, load_config
from co_docs_watcher.cvm.cache import RegistryCache
from co_docs_watcher.cvm.registry import Registry, RegistryRecord
from co_docs_watcher.cvm.search import MatchKind, SearchResult
from co_docs_watcher.cvm.ticker import PrefixSource, company_prefix, ticker_root
from co_docs_watcher.errors import (
    AmbiguousQueryError,
    CaptchaRequiredError,
    CompanyError,
    ConfigError,
    ExitCode,
    RegistryError,
    SourceError,
    WatcherError,
    exit_code_for,
)
from co_docs_watcher.lock import RunLock
from co_docs_watcher.logging_setup import configure_logging
from co_docs_watcher.manifest.db import open_manifest
from co_docs_watcher.manifest.repo import Manifest
from co_docs_watcher.models import LocalState
from co_docs_watcher.pipeline import purge, reconcile, regenerate
from co_docs_watcher.run import execute_run, probe_source
from co_docs_watcher.scope.models import WatchedCompany
from co_docs_watcher.scope.resolver import Chooser, describe, resolve
from co_docs_watcher.scope.store import WatchList
from co_docs_watcher.summary import summary_lines
from co_docs_watcher.text import CVM_CODE_RULE, normalize_cvm_code, normalize_key

__all__ = ["build_parser", "main"]

logger = logging.getLogger(__name__)

#: The typed query flags of ``add`` and ``resolve``, and the match stages each one searches.
#: The bare query is the ordinary spelling; a flag forces one method and consults no other.
_QUERY_FLAGS: tuple[tuple[str, tuple[MatchKind, ...]], ...] = (
    ("ticker", (MatchKind.TICKER,)),
    ("cvm_code", (MatchKind.CVM_CODE,)),
    ("cnpj", (MatchKind.CNPJ,)),
    ("name", (MatchKind.LEGAL_NAME, MatchKind.PREVIOUS_LEGAL_NAME)),
)


#: The commands as the help lists them: by how often they are typed, one line each.
_COMMAND_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Everyday",
        (
            ("run", "one complete pass (--monitor: the narrower, frequent one)"),
            ("status", "what the archive holds, and what it still owes"),
            ("list", "show the watch list"),
            ("add", "watch a company"),
            ("rm", "stop watching a company"),
        ),
    ),
    (
        "Setup and maintenance",
        (
            ("doctor", "check config, roots, timezone, source"),
            ("resolve", "show what `add` would write, without writing"),
            ("reconcile", "repair what an interrupted run left"),
            ("purge", "delete what aged out of the window"),
        ),
    ),
)

_COMMAND_HELP = {name: text for _, commands in _COMMAND_GROUPS for name, text in commands}

_EXAMPLES = """\
Examples:
  co-docs-watcher add PETR4
  co-docs-watcher add "banco do brasil"
  co-docs-watcher rm PETR

`COMMAND --help` describes one command. Full reference: USAGE.md
"""

_QUERY_EXAMPLES = """\
Examples:
  co-docs-watcher {command} PETR4
  co-docs-watcher {command} 33.000.167/0001-01
  co-docs-watcher {command} "banco do brasil"
  co-docs-watcher {command} --name vale
"""


class _Cancelled(Exception):
    """The human was asked which company they meant and declined to say.

    Not a failure: nothing was going to be written, and the operator who typed Enter knows
    exactly what happened. It exists so that declining is distinguishable from a caller that
    was never able to choose — that one still gets the refusal and the candidate list.
    """


def main(argv: Sequence[str] | None = None) -> int:
    """Parse, dispatch, and map whatever went wrong to the documented exit code."""
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error(_unexpected_arguments(args, extra))
    if args.command is None:
        parser.print_help(sys.stderr)
        return int(ExitCode.INVALID_CONFIG)
    try:
        config = load_config(args.config)
    except ConfigError as error:
        # Logging is configured after the config loads (it needs the timezone), so this one
        # failure mode speaks plainly to stderr instead.
        print(f"error: {error}", file=sys.stderr)
        return int(ExitCode.INVALID_CONFIG)

    configure_logging(
        log_path=config.log_path,
        max_bytes=config.log_max_bytes,
        backups=config.log_backups,
    )
    try:
        return int(args.handler(config, args))
    except CompanyError as error:
        print(f"error: {error}", file=sys.stderr)
        if isinstance(error, AmbiguousQueryError):
            for candidate in error.candidates:
                print(f"  {candidate}", file=sys.stderr)
        return int(exit_code_for(error))
    except WatcherError as error:
        logger.log(error.severity, "%s", error)
        return int(exit_code_for(error))


def _unexpected_arguments(args: argparse.Namespace, extra: Sequence[str]) -> str:
    """Say what to do about leftover words, which are nearly always an unquoted name."""
    if "query" not in args or any(word.startswith("-") for word in extra):
        return f"unrecognized arguments: {' '.join(extra)}"
    first, _ = _typed_query(args)
    name = " ".join([first, *extra])
    return f'one company at a time; quote a name with spaces: {args.command} "{name}"'


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="co-docs-watcher",
        usage="%(prog)s [-h] [--version] [--config PATH] COMMAND ...",
        description=_overview(),
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=__version__)
    _config_flag(parser, default=None)
    # The overview already lists the commands, grouped; argparse can only list them flat.
    commands = parser.add_subparsers(
        dest="command", prog=parser.prog, metavar="COMMAND", help=argparse.SUPPRESS
    )

    run = _command(commands, "run", _cmd_run)
    # A profile, never a number: the cron line carries which profile sweeps, and retuning a
    # window is a configuration edit, not a crontab edit.
    run.add_argument(
        "--monitor",
        action="store_true",
        help="sweep the narrow discovery.monitor_days window instead of discovery.days",
    )
    _command(commands, "status", _cmd_status)

    listing = _command(commands, "list", _cmd_list)
    listing.add_argument(
        "query",
        nargs="?",
        metavar="QUERY",
        help="narrow by prefix, ticker, CVM code, or part of the name",
    )

    _query_arguments(_command(commands, "add", _cmd_add))

    rm = _command(commands, "rm", _cmd_rm)
    rm.add_argument(
        "query", metavar="QUERY", help="prefix, ticker, CVM code, or part of the name"
    )

    _command(commands, "doctor", _cmd_doctor)
    _query_arguments(_command(commands, "resolve", _cmd_resolve))
    _command(commands, "reconcile", _cmd_reconcile)
    _command(commands, "purge", _cmd_purge)
    return parser


def _overview() -> str:
    """The description of the program and its commands, grouped by how often they are typed."""
    width = max(map(len, _COMMAND_HELP))
    lines = ["Reading queue for documents published on RAD/CVM by watched companies."]
    for title, commands in _COMMAND_GROUPS:
        lines += ["", f"{title}:"]
        lines += [f"  {name:<{width}}  {text}" for name, text in commands]
    return "\n".join(lines)


def _command(commands, name: str, handler) -> argparse.ArgumentParser:
    subparser = commands.add_parser(
        name,
        description=_COMMAND_HELP[name],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # SUPPRESS keeps a trailing `--config` from erasing one given before the subcommand.
    _config_flag(subparser, default=argparse.SUPPRESS)
    subparser.set_defaults(handler=handler)
    return subparser


def _config_flag(parser: argparse.ArgumentParser, *, default: object) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=default,
        metavar="PATH",
        help="configuration file; also $CO_WATCHER_CONFIG",
    )


def _query_arguments(parser: argparse.ArgumentParser) -> None:
    """One query: a bare positional tried every way, or a flag forcing a single method."""
    command = parser.prog.split()[-1]
    parser.usage = (
        "%(prog)s [-h] [--config PATH]\n"
        "       (QUERY | --ticker TICKER | --cvm-code CODE | --cnpj CNPJ | --name TEXT)"
    )
    parser.epilog = _QUERY_EXAMPLES.format(command=command)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "query",
        nargs="?",
        metavar="QUERY",
        help="ticker, CNPJ, CVM code, or part of a legal name",
    )
    group.add_argument("--ticker", metavar="TICKER", help="search tickers only")
    group.add_argument("--cvm-code", metavar="CODE", help="search CVM codes only")
    group.add_argument("--cnpj", metavar="CNPJ", help="search CNPJs only")
    group.add_argument(
        "--name", metavar="TEXT", help="search legal names only, current and previous"
    )


# --- Subcommand handlers. Each returns the exit code; errors travel as exceptions. ---


def _cmd_doctor(config: Config, args: argparse.Namespace) -> ExitCode:
    """Check everything a run depends on, and say what was found — all of it, always."""
    findings: list[tuple[bool, str]] = []
    origin = config.origin if config.origin is not None else "built-in defaults (warned above)"
    findings.append((True, f"config: {origin}"))
    findings.append(_root_finding("data root", config.data_root))
    findings.append(_root_finding("documents root", config.documents_root))
    findings.append(_root_finding("logs root", config.logs_root))
    findings.append((True, f"timezone: {config.timezone_name}"))
    findings.append(_process_zone_finding(config))
    for finding in _window_findings(config):
        findings.append((True, finding))
    findings.append((True, f"reading copies: {_reading_copy_finding(config)}"))

    watched: tuple[WatchedCompany, ...] | None = None
    try:
        watched = WatchList.load(config.watch_list_path).companies
    except WatcherError as error:
        findings.append((False, f"watch list: {error}"))
    else:
        findings.append((True, f"watch list: {len(watched)} company(ies)"))

    now = Clock.installed().now()
    cache = RegistryCache(config.registry_cache_root, max_age_days=config.registry_max_age_days)
    ages = ", ".join(
        f"{year} {'fresh' if cache.is_fresh(year, now=now) else 'stale or absent'}"
        for year in (now.year - 1, now.year)
    )
    findings.append((True, f"registry cache: {ages} (refreshed by `run` and `add`)"))
    if watched is not None:
        findings.extend(_drift_findings(config, watched, cache, now))

    captcha = False
    try:
        findings.append((True, f"source: {probe_source(config)}"))
    except CaptchaRequiredError as error:
        captcha = True
        findings.append((False, f"source: demanded a captcha ({error}); reduce frequency"))
    except (SourceError, OSError) as error:
        findings.append((False, f"source: {error}"))

    for good, finding in findings:
        print(f"{'ok  ' if good else 'FAIL'}  {finding}")
    if captcha:
        return ExitCode.CAPTCHA_REQUIRED
    if all(good for good, _ in findings):
        return ExitCode.CLEAN
    return ExitCode.PARTIAL_FAILURE


def _reading_copy_finding(config: Config) -> str:
    """Whether a run will ask the source to render the PDF an FRE container does not carry.

    Printed either way. A line that appeared only when the setting was on would turn "this
    archive files FREs as XML" into something nobody was told, and the first time it is
    noticed is a folder of markup somebody expected to be able to read.
    """
    if not config.fre_reading_pdf:
        return "off (an FRE is archived as the XML the container carries)"
    return "on for FRE (5 extra requests per document; source.fre_reading_pdf)"


def _window_findings(config: Config) -> list[str]:
    """The two discovery windows, resolved against today, each named after its profile.

    Printed so that which days each of ``run`` and ``run --monitor`` sweeps is verifiable
    without spending a sweep on it.
    """
    today = Clock.installed().today()
    lines = []
    for label, days, command in (
        ("discovery window", config.discovery_days, "run"),
        ("monitor window", config.monitor_days, "run --monitor"),
    ):
        window = window_ending(today, days)
        lines.append(
            f"{label}: {window.first} .. {window.last} "
            f"({window.days} dates), swept by `{command}`"
        )
    return lines


def _drift_findings(
    config: Config,
    watched: tuple[WatchedCompany, ...],
    cache: RegistryCache,
    now: datetime,
) -> list[tuple[bool, str]]:
    """Every watched company whose stored entry differs from the cached registry.

    Read with ``refresh=False``: ``doctor`` diagnoses without going to the network, and a
    run right after it would refresh anyway. Drift never fails the command — the next run
    settles it, and a finding that turned a rename into a red line would train its reader
    to ignore red lines. Silence when everything agrees would be the wrong answer too, so
    agreement is a line of its own.
    """
    label = "watch list vs registry"
    if not watched:
        return [(True, f"{label}: nothing is watched, nothing to compare")]
    try:
        registry = cache.load(now=now, refresh=False)
    except RegistryError as error:
        return [(True, f"{label}: not compared ({error})")]

    lines: list[tuple[bool, str]] = []
    for company in watched:
        record = registry.by_cvm_code(company.cvm_code)
        if record is None:
            lines.append(
                (
                    True,
                    f"{label}: {company.cvm_code} is not in the cached registry (left "
                    "alone; a yearly package only holds companies that filed that year)",
                )
            )
            continue
        expected = company_prefix(record, overrides=config.prefix_overrides)
        if expected.value == company.prefix and record.legal_name == company.legal_name:
            continue
        derived = company_prefix(record)
        finding = (
            f"{label}: {company.cvm_code} stored as {company.prefix}/{company.legal_name}, "
            f"registry says {derived.value}/{record.legal_name}"
        )
        if expected.source is PrefixSource.OVERRIDE:
            finding += f"; [prefix_overrides] names the prefix {expected.value}"
        if expected.value != company.prefix:
            finding += (
                f" (the next run moves the prefix; {company.prefix}/ keeps the days "
                "already written)"
            )
        else:
            finding += f" (the next run updates the entry; the folder stays {company.prefix}/)"
        lines.append((True, finding))
    if not lines:
        return [(True, f"{label}: {len(watched)} stored entry(ies) agree with the cached registry")]
    return lines


def _process_zone_finding(config: Config) -> tuple[bool, str]:
    """Compare ``$TZ`` against ``source.timezone``, which is what the schedule fires in.

    Reported here because that is where the derivation becomes verifiable: the container
    exports ``TZ`` from ``source.timezone``, and a run that disagrees with it would fire the
    schedule in one zone while writing the archive in another. Nothing in the package reads
    ``TZ``, so an absent one costs nothing and says so.
    """
    process_zone = os.environ.get("TZ", "").strip()
    if not process_zone:
        return True, "process TZ: unset (nothing here reads it; a scheduler would use UTC)"
    if process_zone == config.timezone_name:
        return True, f"process TZ: {process_zone} (matches source.timezone)"
    return False, (
        f"process TZ: {process_zone} contradicts source.timezone={config.timezone_name}: "
        f"a schedule read from TZ fires in {process_zone} while the archive is written in "
        f"{config.timezone_name}"
    )


def _root_finding(label: str, root: Path) -> tuple[bool, str]:
    """A root exists (or is created now) and accepts a write. Probing is the only real test."""
    probe = root / ".doctor-probe"
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as error:
        return False, f"{label}: {root} is not writable: {error}"
    return True, f"{label}: {root} (writable)"


def _cmd_add(config: Config, args: argparse.Namespace) -> ExitCode:
    try:
        entry = _resolve_query(config, args, choose=_ask_which_company)
    except _Cancelled:
        print("cancelled: nothing was added")
        return ExitCode.CLEAN
    watch_list = WatchList.load(config.watch_list_path)
    if not watch_list.add(entry):
        print(f"already watched: {entry.cvm_code}  {entry.legal_name}")
        return ExitCode.CLEAN
    watch_list.save()
    print(f"added: {entry.cvm_code}  {entry.legal_name}  -> {entry.prefix}/")
    return ExitCode.CLEAN


def _cmd_resolve(config: Config, args: argparse.Namespace) -> ExitCode:
    try:
        entry = _resolve_query(config, args, choose=_ask_which_company)
    except _Cancelled:
        print("cancelled")
        return ExitCode.CLEAN
    for key, value in entry.to_mapping().items():
        print(f"{key}: {value}")
    return ExitCode.CLEAN


def _cmd_list(config: Config, args: argparse.Namespace) -> ExitCode:
    watched = WatchList.load(config.watch_list_path).companies
    if not watched:
        print(_EMPTY_WATCH_LIST)
        return ExitCode.CLEAN
    companies = watched
    if args.query:
        companies, _ = _watch_list_matches(watched, args.query)
    if not companies:
        print(f"nothing in the watch list matches {args.query!r} ({len(watched)} watched)")
        return ExitCode.CLEAN
    for line in _watch_list_table(companies):
        print(line)
    return ExitCode.CLEAN


_EMPTY_WATCH_LIST = "the watch list is empty; add a company with `co-docs-watcher add PETR4`"


#: The columns ``list`` prints, each with the value it reads off an entry.
_LIST_COLUMNS: tuple[tuple[str, Callable[[WatchedCompany], str]], ...] = (
    ("prefix", lambda company: company.prefix),
    ("cvm code", lambda company: company.cvm_code),
    ("legal name", lambda company: company.legal_name),
)


def _watch_list_table(companies: Sequence[WatchedCompany]) -> tuple[str, ...]:
    """The watch list as a header and one aligned row per company, ordered by prefix.

    The file's order is the human's and is never rearranged; this is a reading of it, and
    a reader looking for one company scans the folder names alphabetically rather than in
    the order the companies happened to be added. Ties break on the CVM code, which is
    unique, so two runs of the same watch list print the same rows in the same order.

    Columns are sized from the header and the rows together: a heading wider than every
    value under it still has to leave the column standing.
    """
    ordered = sorted(companies, key=lambda company: (company.prefix, company.cvm_code))
    rows = [tuple(read(company) for _, read in _LIST_COLUMNS) for company in ordered]
    headers = tuple(label for label, _ in _LIST_COLUMNS)
    widths = [max(len(cell) for cell in column) for column in zip(headers, *rows, strict=True)]
    return tuple(_list_row(cells, widths) for cells in (headers, *rows))


def _list_row(cells: Sequence[str], widths: Sequence[int]) -> str:
    """One row, padded except on the last column, which nothing follows."""
    padded = [f"{cell:<{width}}" for cell, width in zip(cells[:-1], widths, strict=False)]
    return "  ".join([*padded, cells[-1]])


def _cmd_rm(config: Config, args: argparse.Namespace) -> ExitCode:
    watch_list = WatchList.load(config.watch_list_path)
    try:
        company = _which_to_remove(watch_list.companies, args.query)
    except _Cancelled:
        print("cancelled: nothing was removed")
        return ExitCode.CLEAN
    removed = watch_list.remove(company.cvm_code)
    watch_list.save()
    assert removed is not None
    print(f"removed: {removed.cvm_code}  {removed.legal_name}")
    return ExitCode.CLEAN


def _which_to_remove(companies: Sequence[WatchedCompany], query: str) -> WatchedCompany:
    """The one entry a query names, asking whenever the query leaves room for doubt.

    An identifier settles it. Part of a name does not, even when it matches a single entry:
    ``PETR`` is inside PETRORECÔNCAVO, and once Petrobras is gone from the list that is what
    it finds. A company removed by mistake stops being monitored in silence.
    """
    if not companies:
        raise CompanyError(_EMPTY_WATCH_LIST)
    matches, by_name = _watch_list_matches(companies, query)
    if not matches:
        raise CompanyError(
            f"nothing in the watch list matches {query!r} "
            f"({len(companies)} watched; see `co-docs-watcher list`)"
        )
    if len(matches) > 1:
        candidates = [_describe_entry(company) for company in matches]
        if not _has_a_human():
            raise AmbiguousQueryError(
                f"{query!r} matches {len(matches)} watched companies; "
                "narrow it down with the CVM code",
                candidates=candidates,
            )
        heading = f"{query!r} matches {len(matches)} watched companies:"
        return matches[_ask_number(heading, candidates)]
    if by_name and _has_a_human():
        print(f"{query!r} matches by name: {_describe_entry(matches[0])}")
        if _ask("remove it? [y/N]: ").lower() not in ("y", "yes"):
            raise _Cancelled
    return matches[0]


def _describe_entry(company: WatchedCompany) -> str:
    return f"{company.cvm_code}  {company.prefix}  {company.legal_name}"


def _cmd_run(config: Config, args: argparse.Namespace) -> ExitCode:
    """One pass, and then the run consolidated into a table on stdout.

    The summary is printed for every run, scheduled ones included: it is the answer to "what
    did this run do?", and a recap only a terminal gets is one the container's log would have
    to be reconstructed from.
    """
    report = execute_run(config, monitor=args.monitor)
    for line in summary_lines(report):
        print(line)
    return report.exit_code


def _cmd_reconcile(config: Config, args: argparse.Namespace) -> ExitCode:
    with RunLock(config.lock_path):
        connection = open_manifest(config.manifest_path)
        try:
            manifest = Manifest.over(connection, Clock.installed())
            outcome = reconcile(
                manifest,
                documents_root=config.documents_root,
                staging_root=config.staging_root,
                max_attempts=config.max_document_attempts,
            )
            window = Clock.installed().window(config.retention_days)
            regenerate(
                manifest,
                inbox_root=config.inbox_root,
                window=window,
                modes=config.archive_modes,
            )
        finally:
            connection.close()
    return ExitCode.PARTIAL_FAILURE if outcome.failed else ExitCode.CLEAN


def _cmd_purge(config: Config, args: argparse.Namespace) -> ExitCode:
    with RunLock(config.lock_path):
        connection = open_manifest(config.manifest_path)
        try:
            manifest = Manifest.over(connection, Clock.installed())
            window = Clock.installed().window(config.retention_days)
            purge(
                manifest,
                documents_root=config.documents_root,
                inbox_root=config.inbox_root,
                window=window,
            )
            regenerate(
                manifest,
                inbox_root=config.inbox_root,
                window=window,
                modes=config.archive_modes,
            )
        finally:
            connection.close()
    return ExitCode.CLEAN


def _cmd_status(config: Config, args: argparse.Namespace) -> ExitCode:
    """What the archive holds — and, for whatever it still owes, why it owes it.

    A count of documents left in a non-terminal state answers "is anything missing?" and
    nothing else; the reason is one join away in the manifest, and requiring an operator to
    open SQLite to read it is what makes a stuck document look like a quiet market.
    """
    print(f"config: {config.origin if config.origin is not None else 'built-in defaults'}")
    print(f"data root: {config.data_root}")
    print(f"documents root: {config.documents_root}")
    print(f"log file: {config.log_path}")
    print(f"timezone: {config.timezone_name}")
    window = Clock.installed().window(config.retention_days)
    print(f"retention window: {window.first} .. {window.last} ({window.days} dates)")
    for line in _window_findings(config):
        print(line)
    print(f"watched companies: {len(WatchList.load(config.watch_list_path).companies)}")

    if not config.manifest_path.exists():
        print("manifest: none yet — no run has completed")
        return ExitCode.CLEAN
    connection = open_manifest(config.manifest_path)
    try:
        manifest = Manifest.over(connection, Clock.installed())
        counts = manifest.documents.count_by_state()
        total = sum(counts.values())
        states = ", ".join(
            f"{count} {state}" for state, count in counts.items() if count
        )
        print(f"documents: {total}" + (f" ({states})" if states else ""))
        _print_pending(manifest)
        watermark = manifest.state.watermark()
        print(f"last completed sweep: {watermark if watermark is not None else 'never'}")
    finally:
        connection.close()
    return ExitCode.CLEAN


#: What the archive still owes: queued or waiting to be retried, interrupted mid-download, or
#: given up on. Every other state is settled, and settled states have nothing to explain.
_PENDING_STATES = (LocalState.DISCOVERED, LocalState.DOWNLOADING, LocalState.FAILED)


def _print_pending(manifest: Manifest) -> None:
    """List what is not on disk yet, each with the last failure recorded against it."""
    pending = manifest.documents.in_state(*_PENDING_STATES)
    if not pending:
        return
    print(f"pending ({len(pending)}):")
    for record in pending:
        document = record.document
        print(
            f"  ({document.document_id}, {document.version}) {record.local_state} "
            f"{document.cvm_code} {document.category} delivered {document.delivery_date}"
        )
        print(f"    {_last_failure(manifest, record.identity)}")


def _last_failure(manifest: Manifest, identity: tuple[int, int]) -> str:
    """The reason, in the words of the exception that produced it.

    Kept verbatim and untruncated: a message that has been shortened to fit is one an
    operator has to go and read in full anyway, which is the trip this line exists to save.
    """
    failure = manifest.attempts.last_failure(identity)
    if failure is None:
        return "not attempted yet"
    attempts = manifest.attempts.lifetime_failures(identity)
    when = failure.at.isoformat(sep=" ", timespec="seconds")
    return (
        f"{attempts} failed attempt(s), last {when}: "
        f"{failure.detail or 'no detail was recorded'}"
    )


# --- Query plumbing shared by add, resolve and rm. ---


def _resolve_query(
    config: Config, args: argparse.Namespace, *, choose: Chooser
) -> WatchedCompany:
    """Resolve the query against the registry, by the method the flag forces if there is one."""
    query, kinds = _typed_query(args)
    return resolve(
        _registry(config),
        query,
        overrides=config.prefix_overrides,
        choose=choose if _has_a_human() else None,
        kinds=kinds,
    )


def _ask_which_company(query: str, result: SearchResult) -> RegistryRecord:
    """Number the candidates and let the human settle it."""
    candidates = result.matches
    heading = f"{query!r} matches {len(candidates)} companies by {result.kind}:"
    return candidates[_ask_number(heading, [describe(record) for record in candidates])]


def _ask_number(heading: str, lines: Sequence[str]) -> int:
    """The index of the line a human picks. Cancelling is one of the answers.

    Only reachable with a terminal on both ends, so it may read from stdin and loop until the
    answer is one of the offered numbers. A typo is re-asked rather than resolved generously:
    the whole point of asking is that guessing here acts on the wrong company.
    """
    print(f"{heading}\n")
    width = len(str(len(lines)))
    for number, line in enumerate(lines, start=1):
        print(f"  {number:>{width}}  {line}")
    print()

    while True:
        answer = _ask(f"choose 1-{len(lines)}, or Enter to cancel: ")
        if not answer:
            raise _Cancelled
        if answer.isdigit() and 1 <= int(answer) <= len(lines):
            return int(answer) - 1
        print(f"  {answer!r} is not one of the choices")


def _ask(prompt: str) -> str:
    """One answer from the terminal. Ctrl-D and Ctrl-C cancel."""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise _Cancelled from None


def _has_a_human() -> bool:
    """Whether there is somebody at the other end to answer a question.

    Both streams, because the prompt is only useful if it can be both read and answered: a
    ``co-docs-watcher add ... | tee log`` still has a terminal on stdin, and a prompt nobody
    sees is a command that hangs. Cron and pipelines get the refusal instead, which is the
    behaviour every non-interactive caller already relies on.
    """
    try:
        return sys.stdin is not None and sys.stdin.isatty() and sys.stdout.isatty()
    except ValueError:  # a closed stream — no terminal, by any definition
        return False


def _typed_query(args: argparse.Namespace) -> tuple[str, tuple[MatchKind, ...] | None]:
    for attribute, kinds in _QUERY_FLAGS:
        value = getattr(args, attribute, None)
        if value:
            return value, kinds
    return args.query, None


def _registry(config: Config) -> Registry:
    """The merged registry, refreshed if stale. Failure here blocks `add` and only `add`."""
    cache = RegistryCache(config.registry_cache_root, max_age_days=config.registry_max_age_days)
    return cache.load(now=Clock.installed().now())


def _watch_list_matches(
    companies: Sequence[WatchedCompany], query: str
) -> tuple[tuple[WatchedCompany, ...], bool]:
    """What a query names among the *watched* entries, and whether only by part of a name.

    ``rm`` and ``list`` resolve against the watch list rather than the registry: what is being
    named is an entry this archive already has, and the registry may not even be cached. As in
    the registry's chain, an identifier outranks a name: prefix, CVM code, the root of a
    ticker, and only then a substring of the legal name.
    """
    prefix = query.strip().upper()
    code = normalize_cvm_code(prefix) if CVM_CODE_RULE.match(prefix) else None
    root = ticker_root(prefix)
    identifiers: tuple[Callable[[WatchedCompany], bool], ...] = (
        lambda company: company.prefix.upper() == prefix,
        lambda company: company.cvm_code == code,
        # Only a prefix that stands for a ticker can be reached through one.
        lambda company: (
            company.prefix.upper() == root
            and company.prefix_source in (PrefixSource.TICKER, PrefixSource.OVERRIDE)
        ),
    )
    for names in identifiers:
        matches = tuple(company for company in companies if names(company))
        if matches:
            return matches, False
    key = normalize_key(query)
    return (
        tuple(c for c in companies if key and key in normalize_key(c.legal_name)),
        True,
    )
