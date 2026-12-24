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

"""The store half of an ingest, and the one-thread import_path."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from vinsynlib import ingest, staging
from vinsynlib.syxdb import (
    DuplicatePolicy,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
)


class Codec(RecordCodec):
    """Four-byte voices; the first two bytes are the name."""

    kinds = {"voice": KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    with SyxLibrary(":memory:", codec=Codec()) as store:
        yield store


def rec(data: bytes, **kwargs: object) -> ingest.ParsedRecord:
    return ingest.ParsedRecord("voice", data, **kwargs)  # type: ignore[arg-type]


def unit(label: str, *records: ingest.ParsedRecord) -> ingest.ParsedUnit:
    return ingest.ParsedUnit(
        label=label,
        provenance=(f"/disk/{label}", "second"),
        container="syx",
        records=records,
    )


def test_new_records_are_stored_with_their_provenance(
    library: SyxLibrary,
) -> None:
    summary = ingest.commit_units(
        library,
        [unit("a.syx", rec(b"AA\x01\x01", name="Lead", slot=7, label="I07"))],
    )
    assert summary == ingest.IngestSummary(imported=1)
    (row,) = library.list_records()
    assert (row.name, row.source_slot, row.source_label) == ("Lead", 7, "I07")
    assert (row.source_kind, row.source_path) == ("syx", "/disk/a.syx")


def test_the_policy_skips_a_duplicate_sound(library: SyxLibrary) -> None:
    library.insert_record(b"ZZ\x01\x01", kind="voice")
    summary = ingest.commit_units(
        library, [unit("a.syx", rec(b"AA\x01\x01"), rec(b"AA\x02\x02"))]
    )
    assert (summary.imported, summary.skipped) == (1, 1)


def test_a_hidden_sound_is_skipped_and_counted(library: SyxLibrary) -> None:
    hidden = library.insert_record(b"ZZ\x01\x01", kind="voice")
    library.hide(hidden)
    summary = ingest.commit_units(library, [unit("a.syx", rec(b"AA\x01\x01"))])
    assert (summary.imported, summary.skipped) == (0, 1)
    assert summary.hidden_skipped == 1


def test_bypass_inserts_everything(library: SyxLibrary) -> None:
    hidden = library.insert_record(b"ZZ\x01\x01", kind="voice")
    library.hide(hidden)
    summary = ingest.commit_units(
        library,
        [unit("a.syx", rec(b"AA\x01\x01"), rec(b"AA\x01\x01"))],
        policy=DuplicatePolicy.BYPASS,
    )
    assert summary == ingest.IngestSummary(imported=2)


def test_a_store_error_rolls_back_that_unit_and_the_run_goes_on(
    library: SyxLibrary,
) -> None:
    summary = ingest.commit_units(
        library,
        [
            unit("bad.syx", rec(b"AA\x01\x01"), rec(b"BB\x02")),
            unit("good.syx", rec(b"CC\x03\x03")),
        ],
    )
    assert summary.imported == 1
    assert summary.units_rolled_back == 1
    assert summary.files_failed == 1
    assert summary.issues == (
        ingest.IngestIssue(
            "bad.syx", "record store failed: a voice record is 4 bytes, not 3"
        ),
    )
    assert [row.source_path for row in library.list_records()] == [
        "/disk/good.syx"
    ]


def test_stop_ends_the_run_at_the_first_store_error(
    library: SyxLibrary,
) -> None:
    summary = ingest.commit_units(
        library,
        [
            unit("bad.syx", rec(b"BB\x02")),
            unit("good.syx", rec(b"CC\x03\x03")),
        ],
        on_store_error="stop",
    )
    assert summary.imported == 0
    assert summary.units_rolled_back == 1
    assert library.count() == 0


def test_a_dry_run_writes_nothing_but_checks_hidden_sounds(
    library: SyxLibrary,
) -> None:
    hidden = library.insert_record(b"ZZ\x01\x01", kind="voice")
    library.hide(hidden)
    summary = ingest.commit_units(
        library,
        [unit("a.syx", rec(b"AA\x01\x01"), rec(b"AA\x05\x05"))],
        dry_run=True,
    )
    assert (summary.imported, summary.hidden_skipped) == (1, 1)
    assert library.count(inactive=True) == 1


def test_import_path_stages_parses_and_commits(
    library: SyxLibrary, tmp_path: Path
) -> None:
    (tmp_path / "a.syx").write_bytes(b"AA\x01\x01")
    (tmp_path / "b.syx").write_bytes(b"bad")
    (tmp_path / "c.syx").write_bytes(b"CC\x03\x03")

    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        data = files[0].local_path.read_bytes()
        if len(data) != 4:
            raise ValueError("not a voice dump")
        return ingest.ParsedUnit(
            label=files[0].display_path,
            provenance=(files[0].provenance,),
            container="syx",
            records=(rec(data),),
        )

    summary = ingest.import_path(tmp_path, library, parse=parse)
    assert summary.scanned == 3
    assert summary.imported == 2
    assert summary.files_failed == 1
    assert summary.issues == (ingest.IngestIssue("b.syx", "not a voice dump"),)
    assert sorted(row.source_path for row in library.list_records()) == [
        str(tmp_path / "a.syx"),
        str(tmp_path / "c.syx"),
    ]
