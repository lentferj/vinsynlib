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
# FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for
# more details.

"""parse_staged edges: skip, groups, cancel, None, errors, data shapes."""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from pathlib import Path

import pytest

from vinsynlib import ingest, staging


def staged(tmp_path: Path, names: Sequence[str]) -> staging.StagedImport:
    files = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(name.encode("ascii"))
        files.append(staging.ImportFile(str(path), name, path))
    return staging.StagedImport(files=tuple(files), issues=(), root=None)


def unit_of(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
    return ingest.ParsedUnit(
        label="+".join(f.display_path for f in files),
        provenance=tuple(f.provenance for f in files),
        container="syx",
        records=(),
    )


def test_the_public_names_are_exported() -> None:
    assert {
        "IngestIssue",
        "IngestSummary",
        "ParsedBatch",
        "ParsedRecord",
        "ParsedUnit",
        "combine",
        "parse_staged",
    } <= set(ingest.__all__)


def test_dataclass_defaults_and_frozenness() -> None:
    record = ingest.ParsedRecord(kind="k", record=b"x")
    assert (record.name, record.slot, record.label) == (None, None, "")
    unit = ingest.ParsedUnit("l", ("p",), "c", (record,))
    assert unit.note == ""
    issue = ingest.IngestIssue("p", "r")
    assert issue.unsupported_archive is False
    batch = ingest.ParsedBatch(units=(unit,), issues=(), scanned=1)
    assert (batch.cancelled, batch.files_failed) == (False, 0)
    summary = ingest.IngestSummary()
    assert summary == ingest.IngestSummary(
        scanned=0,
        imported=0,
        skipped=0,
        hidden_skipped=0,
        files_failed=0,
        units_rolled_back=0,
        issues=(),
        cancelled=False,
        extra={},
    )
    assert ingest.IngestSummary().extra is not ingest.IngestSummary().extra
    for value in (record, unit, issue, batch, summary):
        with pytest.raises(dataclasses.FrozenInstanceError):
            value.label = "x"  # type: ignore[misc,union-attr]


def test_skipped_files_are_scanned_but_neither_units_nor_progress(
    tmp_path: Path,
) -> None:
    calls: list[tuple[int, int, str]] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "sample01.syx", "b.syx"]),
        parse=unit_of,
        skip_file=lambda f: f.display_path.startswith("sample"),
        progress=lambda d, t, s: calls.append((d, t, s)),
    )
    assert [u.label for u in batch.units] == ["a.syx", "b.syx"]
    assert batch.scanned == 3
    assert batch.issues == ()
    assert calls == [(1, 2, "a.syx"), (2, 2, "b.syx")]


def test_groups_decide_the_units_and_their_issues_come_first(
    tmp_path: Path,
) -> None:
    seen: list[tuple[str, ...]] = []

    def group(
        files: Sequence[staging.ImportFile],
    ) -> tuple[list[list[staging.ImportFile]], list[ingest.IngestIssue]]:
        return (
            [[files[0], files[2]], [], [files[1]]],
            [ingest.IngestIssue("odd.syx", "no companion")],
        )

    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        seen.append(tuple(f.display_path for f in files))
        if files[0].display_path == "b.syx":
            raise OSError("unreadable")
        return unit_of(files)

    calls: list[tuple[int, int, str]] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx", "c.syx"]),
        parse=parse,
        group=group,
        progress=lambda d, t, s: calls.append((d, t, s)),
    )
    assert seen == [("a.syx", "c.syx"), ("b.syx",)]
    assert isinstance(batch.units[0].provenance, tuple)
    assert [u.label for u in batch.units] == ["a.syx+c.syx"]
    assert [(i.path, i.reason) for i in batch.issues] == [
        ("odd.syx", "no companion"),
        ("b.syx", "unreadable"),
    ]
    assert batch.files_failed == 1
    assert calls == [(1, 2, "a.syx"), (2, 2, "b.syx")]


def test_parse_receives_a_one_file_tuple_by_default(tmp_path: Path) -> None:
    received: list[object] = []

    def parse(files: Sequence[staging.ImportFile]) -> None:
        received.append(files)

    ingest.parse_staged(staged(tmp_path, ["a.syx"]), parse=parse)
    assert isinstance(received[0], tuple)
    assert len(received[0]) == 1


def test_none_from_parse_is_quietly_no_unit(tmp_path: Path) -> None:
    calls: list[int] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx"]),
        parse=lambda files: None,
        progress=lambda d, t, s: calls.append(d),
    )
    assert batch.units == ()
    assert batch.issues == ()
    assert batch.files_failed == 0
    assert calls == [1, 2]


def test_cancel_is_asked_before_every_unit(tmp_path: Path) -> None:
    answers = iter([False, True])
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx", "c.syx"]),
        parse=unit_of,
        cancel=lambda: next(answers),
    )
    assert [u.label for u in batch.units] == ["a.syx"]
    assert batch.cancelled is True
    assert batch.scanned == 3


def test_cancel_before_the_first_unit(tmp_path: Path) -> None:
    calls: list[int] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx"]),
        parse=unit_of,
        cancel=lambda: True,
        progress=lambda d, t, s: calls.append(d),
    )
    assert batch.units == ()
    assert batch.cancelled is True
    assert calls == []


def test_only_the_named_errors_become_issues(tmp_path: Path) -> None:
    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise KeyError("x")

    with pytest.raises(KeyError):
        ingest.parse_staged(staged(tmp_path, ["a.syx"]), parse=parse)
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx"]), parse=parse, parse_errors=(KeyError,)
    )
    assert batch.files_failed == 1

    def value_error(
        files: Sequence[staging.ImportFile],
    ) -> ingest.ParsedUnit:
        raise ValueError("v")

    with pytest.raises(ValueError, match="v"):
        ingest.parse_staged(
            staged(tmp_path, ["a.syx"]),
            parse=value_error,
            parse_errors=(KeyError,),
        )


def test_an_empty_message_reports_the_exception_type(tmp_path: Path) -> None:
    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise ValueError

    batch = ingest.parse_staged(staged(tmp_path, ["a.syx"]), parse=parse)
    assert batch.issues == (ingest.IngestIssue("a.syx", "ValueError"),)


def test_staging_issue_flags_are_kept(tmp_path: Path) -> None:
    source = staging.StagedImport(
        files=(),
        issues=(staging.ScanIssue("x.rar", "RAR", unsupported_archive=True),),
        root=None,
    )
    batch = ingest.parse_staged(source, parse=unit_of)
    assert batch.issues == (
        ingest.IngestIssue("x.rar", "RAR", unsupported_archive=True),
    )


def test_partial_counts_every_reason() -> None:
    issue = (ingest.IngestIssue("p", "r"),)
    assert ingest.IngestSummary(issues=issue).partial
    assert ingest.IngestSummary(files_failed=1).partial
    assert ingest.IngestSummary(units_rolled_back=1).partial
    assert not ingest.IngestSummary(cancelled=True, skipped=9).partial


def test_combine_keeps_either_cancel_and_copies_extra() -> None:
    extra = {"linked": 1}
    batch = ingest.ParsedBatch(units=(), issues=(), scanned=2, cancelled=True)
    total = ingest.combine(batch, ingest.IngestSummary(scanned=1, extra=extra))
    assert total.cancelled is True
    assert total.scanned == 3
    assert total.extra == extra
    assert total.extra is not extra
    total = ingest.combine(
        ingest.ParsedBatch(units=(), issues=(), scanned=0),
        ingest.IngestSummary(cancelled=True),
    )
    assert total.cancelled is True
