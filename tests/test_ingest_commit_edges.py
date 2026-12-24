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

"""commit_units / import_path edges: ask, after_unit, cancel, hidden."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from vinsynlib import ingest, staging
from vinsynlib.syxdb import (
    DuplicatePolicy,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxMatch,
)


class Codec(RecordCodec):
    kinds = {"voice": KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    with SyxLibrary(":memory:", codec=Codec()) as store:
        yield store


def rec(data: bytes) -> ingest.ParsedRecord:
    return ingest.ParsedRecord("voice", data)


def unit(label: str, *records: ingest.ParsedRecord) -> ingest.ParsedUnit:
    return ingest.ParsedUnit(label, (f"/d/{label}",), "syx", records)


def test_exports() -> None:
    assert {"IngestStore", "commit_units", "import_path"} <= set(
        ingest.__all__
    )
    assert ingest.__all__ == sorted(ingest.__all__)


def test_an_ask_is_skipped_without_a_callback(library: SyxLibrary) -> None:
    library.insert_record(b"ZZ\x01\x01", kind="voice")
    summary = ingest.commit_units(
        library,
        [unit("a", rec(b"AA\x01\x01"))],
        policy=DuplicatePolicy.PER_HIT,
    )
    assert (summary.imported, summary.skipped) == (0, 1)


def test_on_ask_decides_and_sees_the_record_and_its_hits(
    library: SyxLibrary,
) -> None:
    existing = library.insert_record(b"ZZ\x01\x01", kind="voice")
    asked: list[tuple[bytes, list[int]]] = []

    def on_ask(record: ingest.ParsedRecord, hits: list[SyxMatch]) -> bool:
        asked.append((record.record, [hit.row.id for hit in hits]))
        return record.record.startswith(b"AA")

    summary = ingest.commit_units(
        library,
        [unit("a", rec(b"AA\x01\x01"), rec(b"BB\x01\x01"))],
        policy=DuplicatePolicy.PER_HIT,
        on_ask=on_ask,
    )
    assert (summary.imported, summary.skipped) == (1, 1)
    assert asked[0] == (b"AA\x01\x01", [existing])


def test_after_unit_runs_after_each_committed_unit(
    library: SyxLibrary,
) -> None:
    calls: list[tuple[str, int, int]] = []

    def after(
        done: ingest.ParsedUnit, inserted: int
    ) -> tuple[Mapping[str, int], Sequence[ingest.IngestIssue]]:
        calls.append((done.label, inserted, library.count()))
        return {"linked": inserted * 2}, [
            ingest.IngestIssue(done.label, "capture failed")
        ]

    summary = ingest.commit_units(
        library,
        [
            unit("one", rec(b"AA\x01\x01"), rec(b"AA\x02\x02")),
            unit("bad", rec(b"AA\x03")),
            unit("dup", rec(b"QQ\x01\x01")),
        ],
        after_unit=after,
    )
    assert calls == [("one", 2, 2), ("dup", 0, 2)]
    assert summary.extra == {"linked": 4}
    assert [i.reason for i in summary.issues] == [
        "capture failed",
        "record store failed: a voice record is 4 bytes, not 3",
        "capture failed",
    ]


def test_after_unit_is_not_called_in_a_dry_run(library: SyxLibrary) -> None:
    def after(
        done: ingest.ParsedUnit, inserted: int
    ) -> tuple[Mapping[str, int], Sequence[ingest.IngestIssue]]:
        raise AssertionError("dry run must not call after_unit")

    summary = ingest.commit_units(
        library,
        [unit("a", rec(b"AA\x01\x01"))],
        after_unit=after,
        dry_run=True,
    )
    assert summary.imported == 1
    assert library.count() == 0


def test_progress_counts_units_and_cancel_is_asked_between_them(
    library: SyxLibrary,
) -> None:
    calls: list[tuple[int, int, str]] = []
    answers = iter([False, False, True])
    summary = ingest.commit_units(
        library,
        [
            unit("a", rec(b"AA\x01\x01")),
            unit("b", rec(b"AA\x02")),
            unit("c", rec(b"AA\x03\x03")),
        ],
        progress=lambda d, t, s: calls.append((d, t, s)),
        cancel=lambda: next(answers),
    )
    assert calls == [(1, 3, "a"), (2, 3, "b")]
    assert summary.cancelled is True
    assert summary.imported == 1


def test_an_explicit_index_or_none_overrides_auto(
    library: SyxLibrary,
) -> None:
    hidden = library.insert_record(b"ZZ\x01\x01", kind="voice")
    library.hide(hidden)
    summary = ingest.commit_units(
        library, [unit("a", rec(b"AA\x01\x01"))], hidden=None, dry_run=True
    )
    assert summary.hidden_skipped == 0
    empty = library.hidden_sounds(kind="nothing")
    summary = ingest.commit_units(
        library, [unit("a", rec(b"AA\x01\x01"))], hidden=empty, dry_run=True
    )
    assert summary.hidden_skipped == 0
    summary = ingest.commit_units(
        library,
        [unit("a", rec(b"AA\x01\x01"))],
        hidden=library.hidden_sounds(),
        policy=DuplicatePolicy.BYPASS,
        dry_run=True,
    )
    assert summary.hidden_skipped == 0


class BareStore:
    """A stand-in store with no hidden_sounds and a failing insert."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.inserted: list[bytes] = []

    def transaction(self) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()

    def find_matches(self, record: bytes, kind: str) -> list[SyxMatch]:
        return []

    def insert_record(  # noqa: PLR0913 -- mirrors the store
        self,
        record: bytes,
        *,
        kind: str,
        source_kind: str = "",
        source_path: str = "",
        source_slot: int | None = None,
        source_label: str = "",
        name: str | None = None,
    ) -> int:
        if record.startswith(b"!"):
            raise self.error
        self.inserted.append(record)
        return len(self.inserted)


@pytest.mark.parametrize(
    "error", [KeyError("k"), RuntimeError("r"), ValueError("")]
)
def test_store_errors_of_every_agreed_type_roll_back(error: Exception) -> None:
    store = BareStore(error)
    summary = ingest.commit_units(
        store, [unit("x", rec(b"!!\x00\x00")), unit("y", rec(b"OK\x00\x00"))]
    )
    assert summary.units_rolled_back == 1
    assert summary.imported == 1
    reason = summary.issues[0].reason
    assert reason.startswith("record store failed: ")
    if isinstance(error, ValueError):
        assert reason == "record store failed: ValueError"


def test_other_errors_propagate() -> None:
    store = BareStore(TypeError("t"))
    with pytest.raises(TypeError):
        ingest.commit_units(store, [unit("x", rec(b"!!\x00\x00"))])


def test_an_empty_provenance_stores_an_empty_path(
    library: SyxLibrary,
) -> None:
    bare = ingest.ParsedUnit("x", (), "syx", (rec(b"AA\x01\x01"),))
    ingest.commit_units(library, [bare])
    assert library.list_records()[0].source_path == ""


def make_parse() -> object:
    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        data = files[0].local_path.read_bytes()
        return ingest.ParsedUnit(
            files[0].display_path, (files[0].provenance,), "syx", (rec(data),)
        )

    return parse


def test_import_path_commits_nothing_when_the_parse_was_cancelled(
    library: SyxLibrary, tmp_path: Path
) -> None:
    (tmp_path / "a.syx").write_bytes(b"AA\x01\x01")
    (tmp_path / "b.syx").write_bytes(b"AA\x02\x02")
    answers = iter([False, True])
    summary = ingest.import_path(
        tmp_path,
        library,
        parse=make_parse(),  # type: ignore[arg-type]
        cancel=lambda: next(answers),
    )
    assert summary.cancelled is True
    assert summary.imported == 0
    assert library.count() == 0


def test_import_path_forwards_staging_and_commit_options(
    library: SyxLibrary, tmp_path: Path
) -> None:
    (tmp_path / "a.syx").write_bytes(b"AA\x01\x01")
    (tmp_path / "b.syx").write_bytes(b"AA\x01\x01")
    (tmp_path / "notes.txt").write_bytes(b"NN\x01\x01")
    calls: list[str] = []
    summary = ingest.import_path(
        tmp_path,
        library,
        parse=make_parse(),  # type: ignore[arg-type]
        extensions=[".syx"],
        temp_prefix="test-ingest-",
        progress=lambda d, t, s: calls.append(s),
        policy=DuplicatePolicy.BYPASS,
    )
    assert summary.imported == 2
    assert summary.scanned == 2
    assert calls == ["a.syx", "b.syx"]


def test_import_path_of_a_missing_source_reports_the_staging_issue(
    library: SyxLibrary, tmp_path: Path
) -> None:
    summary = ingest.import_path(
        tmp_path / "nope",
        library,
        parse=make_parse(),  # type: ignore[arg-type]
    )
    assert summary.files_failed == 1
    assert summary.issues[0].reason == "source does not exist"
    assert summary.partial is True
