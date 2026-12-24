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

"""The worker-safe half of an ingest: staged files into parsed units."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from vinsynlib import ingest, staging


def staged(
    tmp_path: Path, names: Sequence[str], issues: Sequence[str] = ()
) -> staging.StagedImport:
    files = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(name.encode("ascii"))
        files.append(
            staging.ImportFile(
                provenance=str(path), display_path=name, local_path=path
            )
        )
    return staging.StagedImport(
        files=tuple(files),
        issues=tuple(staging.ScanIssue(p, "corrupt zip") for p in issues),
        root=None,
    )


def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
    lead = files[0]
    data = lead.local_path.read_bytes()
    if data.startswith(b"bad"):
        raise ValueError(f"cannot read {lead.display_path}")
    record = ingest.ParsedRecord(kind="voice", record=data, slot=1)
    return ingest.ParsedUnit(
        label=lead.display_path,
        provenance=(lead.provenance,),
        container="syx",
        records=(record, record),
    )


def test_one_unit_per_file_in_order_with_progress(tmp_path: Path) -> None:
    calls: list[tuple[int, int, str]] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx", "c.syx"]),
        parse=parse,
        progress=lambda done, total, shown: calls.append((done, total, shown)),
    )
    assert [unit.label for unit in batch.units] == ["a.syx", "b.syx", "c.syx"]
    assert batch.scanned == 3
    assert batch.issues == ()
    assert batch.cancelled is False
    assert batch.usable_records == 6
    assert calls == [(1, 3, "a.syx"), (2, 3, "b.syx"), (3, 3, "c.syx")]


def test_a_file_that_fails_to_parse_is_an_issue(tmp_path: Path) -> None:
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "bad.syx", "c.syx"]), parse=parse
    )
    assert [unit.label for unit in batch.units] == ["a.syx", "c.syx"]
    assert batch.issues == (
        ingest.IngestIssue(path="bad.syx", reason="cannot read bad.syx"),
    )
    assert batch.files_failed == 1
    assert batch.scanned == 3


def test_staging_issues_come_first_and_count_as_failed(
    tmp_path: Path,
) -> None:
    batch = ingest.parse_staged(
        staged(tmp_path, ["bad.syx"], issues=["pack.zip"]), parse=parse
    )
    assert [issue.path for issue in batch.issues] == ["pack.zip", "bad.syx"]
    assert batch.scanned == 2
    assert batch.files_failed == 2
    assert batch.units == ()


def test_combine_adds_the_parse_half_to_a_commit_summary() -> None:
    batch = ingest.ParsedBatch(
        units=(),
        issues=(ingest.IngestIssue("x.syx", "unreadable"),),
        scanned=4,
        files_failed=1,
    )
    committed = ingest.IngestSummary(
        imported=3,
        skipped=2,
        hidden_skipped=1,
        files_failed=1,
        units_rolled_back=1,
        issues=(ingest.IngestIssue("y.syx", "record store failed: x"),),
        extra={"linked": 2},
    )
    total = ingest.combine(batch, committed)
    assert total.scanned == 4
    assert (total.imported, total.skipped, total.hidden_skipped) == (3, 2, 1)
    assert total.files_failed == 2
    assert total.units_rolled_back == 1
    assert [issue.path for issue in total.issues] == ["x.syx", "y.syx"]
    assert total.extra == {"linked": 2}
    assert total.partial is True


def test_a_clean_summary_is_not_partial() -> None:
    assert ingest.IngestSummary(imported=5, skipped=3).partial is False
