# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# vinsynlib is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# vinsynlib is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
# FITNESS FOR A PARTICULAR PURPOSE.  See the GNU General Public License for
# more details.
#
# Moved from tg500ed's tg500/libraryingest.py (GPL-2.0-or-later).

"""An ingest: staged files into parsed units, then into the store.

The ingest is split in two because the two halves need different
threading rules.  :func:`parse_staged` touches files only -- staging
has already extracted archive members, and parsing reads those
files -- so it is safe in a worker thread.  :func:`commit_units`
touches the store, so it runs where the caller's threading rules
allow.  Between the two halves, a UI can ask "N usable record(s)
and M issue(s). Import the valid subset?" and commit only the valid
subset.  :func:`import_path` does staging, parsing and committing
in one thread, with the staging directory open until the commit is
done.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from .staging import (
    ArchiveLimits,
    ImportFile,
    StagedImport,
    stage_import_source,
)
from .syxdb import (
    Ask,
    DuplicatePolicy,
    HiddenSounds,
    Insert,
    SyxMatch,
    apply_policy,
)

__all__ = [
    "IngestIssue",
    "IngestStore",
    "IngestSummary",
    "ParsedBatch",
    "ParsedRecord",
    "ParsedUnit",
    "combine",
    "commit_units",
    "import_path",
    "parse_staged",
]


# --- data shapes ------------------------------------------------------------


@dataclass(frozen=True)
class ParsedRecord:
    """One record a unit parsed: kind, payload, and optional placement."""

    kind: str
    record: bytes
    name: str | None = None
    slot: int | None = None
    label: str = ""


@dataclass(frozen=True)
class ParsedUnit:
    """One parsed unit: the records of one group of files."""

    label: str
    provenance: tuple[str, ...]
    container: str
    records: tuple[ParsedRecord, ...]
    note: str = ""


@dataclass(frozen=True)
class IngestIssue:
    """One thing found during ingest that could not be imported."""

    path: str
    reason: str
    unsupported_archive: bool = False


@dataclass(frozen=True)
class ParsedBatch:
    """The outcome of the parse half of an ingest."""

    units: tuple[ParsedUnit, ...]
    issues: tuple[IngestIssue, ...]
    scanned: int
    cancelled: bool = False
    files_failed: int = 0

    @property
    def usable_records(self) -> int:
        """The total number of records over all units."""
        return sum(len(unit.records) for unit in self.units)


@dataclass(frozen=True)
class IngestSummary:
    """The outcome of one ingest half, or of both halves combined."""

    scanned: int = 0
    imported: int = 0
    skipped: int = 0
    hidden_skipped: int = 0
    files_failed: int = 0
    units_rolled_back: int = 0
    issues: tuple[IngestIssue, ...] = ()
    cancelled: bool = False
    extra: Mapping[str, int] = field(default_factory=dict)

    @property
    def partial(self) -> bool:
        """Whether anything is pending, failed or rolled back.

        Cancelling alone is not partial.
        """
        return (
            bool(self.issues)
            or self.files_failed > 0
            or self.units_rolled_back > 0
        )


# --- the parse half: staged issues and remaining files -------------------


def _scan_issues(staged: StagedImport) -> list[IngestIssue]:
    """The ingest issues from staging, in staging order.

    Every staging issue becomes one ingest issue with the same path,
    reason and unsupported flag.
    """
    return [
        IngestIssue(
            path=scan.path,
            reason=scan.reason,
            unsupported_archive=scan.unsupported_archive,
        )
        for scan in staged.issues
    ]


def _remaining_files(
    staged: StagedImport,
    skip_file: Callable[[ImportFile], bool] | None,
) -> list[ImportFile]:
    """The staged files that are not skipped.

    A file for which ``skip_file`` says True is dropped, with no
    unit, no issue and no progress.
    """
    if skip_file is None:
        return list(staged.files)
    return [item for item in staged.files if not skip_file(item)]


# --- the parse half: units of files --------------------------------------


def _unit_groups(
    remaining: Sequence[ImportFile],
    group: (
        Callable[
            [Sequence[ImportFile]],
            tuple[Sequence[Sequence[ImportFile]], Sequence[IngestIssue]],
        ]
        | None
    ) = None,
) -> tuple[list[tuple[ImportFile, ...]], list[IngestIssue]]:
    """The units of the remaining files, in order, and the group issues.

    Without ``group`` every file is its own unit.  With ``group`` the
    groups it returns are kept in order as tuples, empty groups are
    dropped, and its issues are returned.
    """
    groups: list[tuple[ImportFile, ...]] = []
    issues: list[IngestIssue] = []
    if group is None:
        for item in remaining:
            groups.append((item,))
        return groups, issues
    grouped, group_issues = group(tuple(remaining))
    issues.extend(group_issues)
    for member_group in grouped:
        if not member_group:
            continue
        groups.append(tuple(member_group))
    return groups, issues


# --- the parse half: the groups' parse -----------------------------------


def _parse_groups(
    groups: Sequence[tuple[ImportFile, ...]],
    parse: Callable[[Sequence[ImportFile]], ParsedUnit | None],
    parse_errors: tuple[type[BaseException], ...],
    progress: Callable[[int, int, str], None] | None,
    cancel: Callable[[], bool] | None,
) -> tuple[list[ParsedUnit], list[IngestIssue], int, bool]:
    """Parse the groups in order.

    Returns the units, the parse issues, the files_failed count for
    them, and whether ``cancel`` stopped the loop before a group.
    """
    units: list[ParsedUnit] = []
    issues: list[IngestIssue] = []
    files_failed = 0
    cancelled = False
    total = len(groups)
    for number, group_files in enumerate(groups, start=1):
        if cancel is not None and cancel():
            cancelled = True
            break
        try:
            unit = parse(group_files)
        except parse_errors as exc:
            reason = str(exc) or type(exc).__name__
            issues.append(
                IngestIssue(
                    path=group_files[0].display_path,
                    reason=reason,
                )
            )
            files_failed += 1
        else:
            if unit is not None:
                units.append(unit)
        if progress is not None:
            progress(number, total, group_files[0].display_path)
    return units, issues, files_failed, cancelled


# --- the parse half --------------------------------------------------------


def parse_staged(  # noqa: PLR0913 -- the ingest options are the contract
    staged: StagedImport,
    *,
    parse: Callable[[Sequence[ImportFile]], ParsedUnit | None],
    group: (
        Callable[
            [Sequence[ImportFile]],
            tuple[Sequence[Sequence[ImportFile]], Sequence[IngestIssue]],
        ]
        | None
    ) = None,
    skip_file: Callable[[ImportFile], bool] | None = None,
    parse_errors: tuple[type[BaseException], ...] = (OSError, ValueError),
    progress: Callable[[int, int, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ParsedBatch:
    """Parse the staged files into units, without touching the store.

    ``parse`` is called once per group with the group's files as a
    tuple (one file by default) and returns the group's
    :class:`ParsedUnit`, or ``None`` to skip the group quietly.
    ``parse`` may raise the types named in ``parse_errors``; those
    become :class:`IngestIssue` entries and count in ``files_failed``,
    while any other exception propagates.  ``group``, when given,
    splits the remaining files into units; its groups and issues are
    kept in order.  ``skip_file`` drops files from the units without
    an issue.  ``cancel`` stops the loop before the group's parse;
    that group is not parsed and gets no progress call.
    """
    issues: list[IngestIssue] = _scan_issues(staged)
    remaining = _remaining_files(staged, skip_file)
    groups, group_issues = _unit_groups(remaining, group)
    issues.extend(group_issues)
    units, parse_issues, parse_failed, cancelled = _parse_groups(
        groups, parse, parse_errors, progress, cancel
    )
    issues.extend(parse_issues)
    # Each staged issue is one scanned and one failed file, and
    # each staged file is one scanned file, skipped or not.
    scanned = len(staged.issues) + len(staged.files)
    return ParsedBatch(
        units=tuple(units),
        issues=tuple(issues),
        scanned=scanned,
        cancelled=cancelled,
        files_failed=len(staged.issues) + parse_failed,
    )


# --- combining the two halves -----------------------------------------------


def combine(batch: ParsedBatch, summary: IngestSummary) -> IngestSummary:
    """Add the parse half to a commit summary.

    The counts and the issues of the commit summary are kept; the
    parse half's ``scanned`` and ``files_failed`` are added to the
    commit summary's own counts.  ``extra`` is copied, so later
    edits of the copy do not touch the summary it came from.
    """
    return IngestSummary(
        scanned=batch.scanned + summary.scanned,
        imported=summary.imported,
        skipped=summary.skipped,
        hidden_skipped=summary.hidden_skipped,
        files_failed=batch.files_failed + summary.files_failed,
        units_rolled_back=summary.units_rolled_back,
        issues=batch.issues + summary.issues,
        cancelled=batch.cancelled or summary.cancelled,
        extra=dict(summary.extra),
    )


class IngestStore(Protocol):
    """What :func:`commit_units` needs from a library.

    :class:`vinsynlib.syxdb.SyxLibrary` and the projects' wrappers
    satisfy this structurally.  A store that can index hidden sounds
    may also expose ``hidden_sounds()``; :func:`commit_units` looks
    that up with ``getattr``.
    """

    def transaction(self) -> contextlib.AbstractContextManager[None]: ...

    def find_matches(self, record: bytes, kind: str) -> list[SyxMatch]: ...

    def insert_record(  # noqa: PLR0913 -- the provenance is the signature
        self,
        record: bytes,
        *,
        kind: str,
        source_kind: str = "",
        source_path: str = "",
        source_slot: int | None = None,
        source_label: str = "",
        name: str | None = None,
    ) -> int: ...


# --- the commit half: hidden sounds and duplicate decisions ----------------


@dataclass(frozen=True)
class _CommitRules:
    """The run-wide decisions shared by every unit of a commit."""

    policy: DuplicatePolicy
    hidden: HiddenSounds | None
    on_ask: Callable[[ParsedRecord, list[SyxMatch]], bool] | None
    dry_run: bool


def _hidden_index(
    library: IngestStore,
    policy: DuplicatePolicy,
    hidden: HiddenSounds | Literal["auto"] | None,
) -> HiddenSounds | None:
    """The hidden-sound index for one run, or ``None`` when none applies.

    Bypass never skips, so it ignores hidden rows whatever ``hidden``
    says.  In ``"auto"`` mode the store's ``hidden_sounds`` is called
    once with no arguments; a store that cannot build the index does
    not stop the run.
    """
    if policy is DuplicatePolicy.BYPASS or hidden is None:
        return None
    if hidden != "auto":
        return hidden
    build = getattr(library, "hidden_sounds", None)
    if not callable(build):
        return None
    try:
        index = build()
    except (ValueError, RuntimeError, sqlite3.Error):
        return None
    return cast(HiddenSounds | None, index)


def _keep_record(
    library: IngestStore, record: ParsedRecord, rules: _CommitRules
) -> bool:
    """Whether one record survives the duplicate policy."""
    if rules.policy is DuplicatePolicy.BYPASS:
        return True
    decision = apply_policy(
        library.find_matches(record.record, kind=record.kind), rules.policy
    )
    if isinstance(decision, Insert):
        return True
    if isinstance(decision, Ask):
        return rules.on_ask is not None and rules.on_ask(
            record, list(decision.matches)
        )
    return False


def _commit_one(
    library: IngestStore, unit: ParsedUnit, rules: _CommitRules
) -> tuple[int, int, int]:
    """Commit one unit in one transaction, returning its counts.

    Returns ``(imported, skipped, hidden_skipped)`` for this unit.  In
    a dry run no transaction is opened and nothing is written.
    """
    imported = 0
    skipped = 0
    hidden_skipped = 0
    context = (
        contextlib.nullcontext() if rules.dry_run else library.transaction()
    )
    with context:
        for record in unit.records:
            if rules.hidden is not None and rules.hidden.find(
                record.record, record.kind
            ):
                skipped += 1
                hidden_skipped += 1
                continue
            if not _keep_record(library, record, rules):
                skipped += 1
                continue
            if not rules.dry_run:
                source_path = unit.provenance[0] if unit.provenance else ""
                library.insert_record(
                    record.record,
                    kind=record.kind,
                    source_kind=unit.container,
                    source_path=source_path,
                    source_label=record.label,
                    source_slot=record.slot,
                    name=record.name,
                )
            imported += 1
    return imported, skipped, hidden_skipped


def _apply_after_unit(
    after_unit: Callable[
        [ParsedUnit, int],
        tuple[Mapping[str, int], Sequence[IngestIssue]],
    ],
    unit: ParsedUnit,
    imported_in_unit: int,
    extra: dict[str, int],
    issues: list[IngestIssue],
) -> None:
    """Fold ``after_unit``'s counts and issues into the run's totals."""
    counts, unit_issues = after_unit(unit, imported_in_unit)
    for key, value in counts.items():
        extra[key] = extra.get(key, 0) + value
    issues.extend(unit_issues)


# --- the commit half --------------------------------------------------------


def commit_units(  # noqa: PLR0913 -- the ingest options are the contract
    library: IngestStore,
    units: Sequence[ParsedUnit],
    *,
    policy: DuplicatePolicy = DuplicatePolicy.DISCARD_SOUND,
    hidden: HiddenSounds | Literal["auto"] | None = "auto",
    on_ask: Callable[[ParsedRecord, list[SyxMatch]], bool] | None = None,
    after_unit: Callable[
        [ParsedUnit, int],
        tuple[Mapping[str, int], Sequence[IngestIssue]],
    ]
    | None = None,
    on_store_error: Literal["rollback-unit", "stop"] = "rollback-unit",
    dry_run: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> IngestSummary:
    """Commit parsed units to ``library``, one transaction per unit.

    Each unit's records are checked against the hidden-sound index,
    then against the store under ``policy``; decisions of ``Ask`` are
    handed to ``on_ask`` with the unit's record and the match list.
    ``hidden`` defaults to ``"auto"``, taking the index from the
    store's ``hidden_sounds()``; ``None`` disables it and an explicit
    :class:`~vinsynlib.syxdb.HiddenSounds` is used as given.  Bypass
    ignores both hidden sounds and duplicate matches.

    A store error (``ValueError``, ``sqlite3.Error``, ``RuntimeError``
    or ``KeyError``) rolls back just that unit, which contributes no
    counts, adds one issue and counts in ``units_rolled_back`` and
    ``files_failed``; with ``on_store_error="stop"`` the run ends
    there.  ``after_unit`` runs after a unit's transaction commits
    and is handed the unit and how many of its records were imported;
    its counts are summed into ``extra`` and its issues appended.
    ``progress`` is called once per unit.  ``cancel`` stops before
    the next unit with ``cancelled`` set.

    A dry run checks hidden sounds and matches but writes nothing and
    calls neither ``insert_record`` nor ``after_unit``.  Because it
    inserts nothing, later units in the same dry run do not see the
    records earlier units would have added.
    """
    rules = _CommitRules(
        policy=policy,
        hidden=_hidden_index(library, policy, hidden),
        on_ask=on_ask,
        dry_run=dry_run,
    )
    imported = 0
    skipped = 0
    hidden_skipped = 0
    files_failed = 0
    units_rolled_back = 0
    issues: list[IngestIssue] = []
    extra: dict[str, int] = {}
    cancelled = False
    total = len(units)
    for number, unit in enumerate(units, start=1):
        if cancel is not None and cancel():
            cancelled = True
            break
        try:
            unit_imported, unit_skipped, unit_hidden = _commit_one(
                library, unit, rules
            )
        except (ValueError, sqlite3.Error, RuntimeError, KeyError) as exc:
            units_rolled_back += 1
            files_failed += 1
            issues.append(
                IngestIssue(
                    unit.label,
                    f"record store failed: {str(exc) or type(exc).__name__}",
                )
            )
            if progress is not None:
                progress(number, total, unit.label)
            if on_store_error == "stop":
                break
            continue
        imported += unit_imported
        skipped += unit_skipped
        hidden_skipped += unit_hidden
        if after_unit is not None and not dry_run:
            _apply_after_unit(after_unit, unit, unit_imported, extra, issues)
        if progress is not None:
            progress(number, total, unit.label)
    return IngestSummary(
        imported=imported,
        skipped=skipped,
        hidden_skipped=hidden_skipped,
        files_failed=files_failed,
        units_rolled_back=units_rolled_back,
        issues=tuple(issues),
        cancelled=cancelled,
        extra=extra,
    )


# --- the CLI path ------------------------------------------------------------


def import_path(  # noqa: PLR0913 -- the ingest options are the contract
    source: str | Path,
    library: IngestStore,
    *,
    parse: Callable[[Sequence[ImportFile]], ParsedUnit | None],
    group: (
        Callable[
            [Sequence[ImportFile]],
            tuple[Sequence[Sequence[ImportFile]], Sequence[IngestIssue]],
        ]
        | None
    ) = None,
    skip_file: Callable[[ImportFile], bool] | None = None,
    parse_errors: tuple[type[BaseException], ...] = (OSError, ValueError),
    recursive: bool = True,
    limits: ArchiveLimits = ArchiveLimits(),  # noqa: B008
    extensions: Sequence[str] | None = None,
    temp_prefix: str = "vinsynlib-stage-",
    progress: Callable[[int, int, str], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    **commit_kw: Any,
) -> IngestSummary:
    """Stage, parse and commit ``source`` into ``library`` in one thread.

    Staging stays open through the commit so ``after_unit`` can read
    the staged files.  ``progress`` and ``cancel`` drive the parse
    half only; a cancelled parse commits nothing.  The remaining
    keyword arguments go to :func:`commit_units`.
    """
    with stage_import_source(
        source,
        recursive=recursive,
        limits=limits,
        extensions=extensions,
        temp_prefix=temp_prefix,
    ) as staged:
        batch = parse_staged(
            staged,
            parse=parse,
            group=group,
            skip_file=skip_file,
            parse_errors=parse_errors,
            progress=progress,
            cancel=cancel,
        )
        if batch.cancelled:
            return combine(batch, IngestSummary())
        committed = commit_units(library, batch.units, **commit_kw)
        return combine(batch, committed)
