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

"""Extra checks for the parse half: skip, group, cancel and error rules."""

from __future__ import annotations

import contextlib
import sqlite3
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from vinsynlib import ingest, staging
from vinsynlib.syxdb import (
    DuplicatePolicy,
    HiddenSounds,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxMatch,
)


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


def unit_of(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
    first = files[0]
    record = ingest.ParsedRecord(
        kind="voice", record=first.local_path.read_bytes()
    )
    return ingest.ParsedUnit(
        label=first.display_path,
        provenance=(first.provenance,),
        container="syx",
        records=(record,),
    )


def tuple_parse(
    files: Sequence[staging.ImportFile],
) -> ingest.ParsedUnit:
    assert isinstance(files, tuple)
    return unit_of(files)


def test_skip_file_drops_the_file_without_an_issue(
    tmp_path: Path,
) -> None:
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx"]),
        parse=tuple_parse,
        skip_file=lambda item: item.display_path == "b.syx",
    )
    assert [unit.label for unit in batch.units] == ["a.syx"]
    assert batch.scanned == 2
    assert batch.issues == ()
    assert batch.files_failed == 0


def test_group_folds_files_into_units_in_order(tmp_path: Path) -> None:
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx", "c.syx"]),
        parse=tuple_parse,
        group=lambda files: (
            [list(files[:2]), [files[2]]],
            [ingest.IngestIssue("z.syx", "group issue")],
        ),
    )
    assert [unit.label for unit in batch.units] == ["a.syx", "c.syx"]
    assert [issue.path for issue in batch.issues] == ["z.syx"]
    assert batch.scanned == 3


def test_an_empty_group_is_dropped(tmp_path: Path) -> None:
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx"]),
        parse=tuple_parse,
        group=lambda files: ([[], [files[0]], [files[1]]], []),
    )
    assert [unit.label for unit in batch.units] == ["a.syx", "b.syx"]
    assert batch.issues == ()


def test_a_parse_returning_none_is_skipped_quietly(
    tmp_path: Path,
) -> None:
    calls: list[tuple[int, int, str]] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx"]),
        parse=lambda files: None,
        progress=lambda done, total, shown: calls.append((done, total, shown)),
    )
    assert batch.units == ()
    assert batch.issues == ()
    assert batch.usable_records == 0
    assert calls == [(1, 2, "a.syx"), (2, 2, "b.syx")]


def test_a_parse_error_becomes_an_issue_with_the_group_path(
    tmp_path: Path,
) -> None:
    def bad(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise ValueError()

    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx"]), parse=bad
    )
    assert batch.units == ()
    assert batch.issues == (
        ingest.IngestIssue(path="a.syx", reason="ValueError"),
        ingest.IngestIssue(path="b.syx", reason="ValueError"),
    )
    assert batch.files_failed == 2


def test_a_custom_parse_errors_list(tmp_path: Path) -> None:
    def bad(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise RuntimeError("boom")

    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx"]),
        parse=bad,
        parse_errors=(RuntimeError,),
    )
    assert batch.issues == (ingest.IngestIssue(path="a.syx", reason="boom"),)
    assert batch.files_failed == 1


def test_a_parse_error_outside_parse_errors_propagates(
    tmp_path: Path,
) -> None:
    def bad(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise KeyError("boom")

    with pytest.raises(KeyError):
        ingest.parse_staged(staged(tmp_path, ["a.syx"]), parse=bad)


def test_cancel_stops_before_the_next_group(tmp_path: Path) -> None:
    state = {"n": 0}

    def cancel() -> bool:
        state["n"] += 1
        return state["n"] > 1

    calls: list[tuple[int, int, str]] = []
    batch = ingest.parse_staged(
        staged(tmp_path, ["a.syx", "b.syx", "c.syx"]),
        parse=tuple_parse,
        progress=lambda done, total, shown: calls.append((done, total, shown)),
        cancel=cancel,
    )
    assert [unit.label for unit in batch.units] == ["a.syx"]
    assert batch.cancelled is True
    assert batch.scanned == 3
    assert calls == [(1, 3, "a.syx")]


def test_a_parse_error_message_is_used_when_present(tmp_path: Path) -> None:
    def bad(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        raise OSError("no such file")

    batch = ingest.parse_staged(staged(tmp_path, ["a.syx"]), parse=bad)
    assert batch.issues == (
        ingest.IngestIssue(path="a.syx", reason="no such file"),
    )


def test_data_shapes_default_as_specified() -> None:
    record = ingest.ParsedRecord(kind="voice", record=b"\x00\x01")
    assert (record.name, record.slot, record.label) == (None, None, "")
    unit = ingest.ParsedUnit(
        label="a.syx",
        provenance=("p",),
        container="syx",
        records=(record,),
    )
    assert unit.note == ""
    issue = ingest.IngestIssue(path="a.syx", reason="r")
    assert issue.unsupported_archive is False
    batch = ingest.ParsedBatch(units=(unit,), issues=(issue,), scanned=1)
    assert (batch.cancelled, batch.files_failed) == (False, 0)
    assert batch.usable_records == 1
    summary = ingest.IngestSummary()
    assert (summary.scanned, summary.imported, summary.skipped) == (0, 0, 0)
    assert summary.partial is False


def test_combine_copies_extra() -> None:
    batch = ingest.ParsedBatch(units=(), issues=(), scanned=1)
    summary = ingest.IngestSummary(extra={"linked": 2})
    total = ingest.combine(batch, summary)
    assert total.extra == {"linked": 2}
    assert total.extra is not summary.extra


# --- the commit half --------------------------------------------------------


class _Codec(RecordCodec):
    kinds = {"voice": KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


def _library() -> SyxLibrary:
    return SyxLibrary(":memory:", codec=_Codec())


def _rec(data: bytes) -> ingest.ParsedRecord:
    return ingest.ParsedRecord("voice", data)


def _unit(label: str, *records: ingest.ParsedRecord) -> ingest.ParsedUnit:
    return ingest.ParsedUnit(
        label=label,
        provenance=(f"/disk/{label}",),
        container="syx",
        records=records,
    )


def test_exports_and_store_protocol() -> None:
    assert ingest.__all__ == sorted(
        [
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
    )
    library = _library()
    store: ingest.IngestStore = library
    assert hasattr(store, "transaction")
    library.close()


def test_on_ask_decides_each_question() -> None:
    library = _library()
    library.insert_record(b"ZZ\x01\x01", kind="voice")
    asked: list[list[SyxMatch]] = []

    def on_ask(record: ingest.ParsedRecord, matches: list[SyxMatch]) -> bool:
        asked.append(matches)
        return record.record == b"AA\x01\x01"

    with library:
        summary = ingest.commit_units(
            library,
            [_unit("a.syx", _rec(b"AA\x01\x01"), _rec(b"BB\x01\x01"))],
            policy=DuplicatePolicy.PER_HIT,
            on_ask=on_ask,
        )
    assert (summary.imported, summary.skipped) == (1, 1)
    # The first kept record is visible to the second lookup in the
    # same unit's transaction.
    assert [len(matches) for matches in asked] == [1, 2]


def test_ask_without_on_ask_skips() -> None:
    library = _library()
    library.insert_record(b"ZZ\x01\x01", kind="voice")
    with library:
        summary = ingest.commit_units(
            library,
            [_unit("a.syx", _rec(b"AA\x01\x01"))],
            policy=DuplicatePolicy.PER_HIT,
        )
    assert (summary.imported, summary.skipped) == (0, 1)


def test_after_unit_runs_after_commit_and_sums_extra() -> None:
    library = _library()
    seen: list[tuple[str, int, int]] = []
    issues = [ingest.IngestIssue("x", "note")]

    def after_unit(
        unit: ingest.ParsedUnit, imported_in_unit: int
    ) -> tuple[Mapping[str, int], Sequence[ingest.IngestIssue]]:
        seen.append((unit.label, imported_in_unit, library.count()))
        return {"linked": imported_in_unit}, issues

    summary = ingest.commit_units(
        library,
        [
            _unit("a.syx", _rec(b"AA\x01\x01")),
            _unit("b.syx", _rec(b"BB\x02\x02"), _rec(b"CC\x03\x03")),
        ],
        after_unit=after_unit,
    )
    assert seen == [("a.syx", 1, 1), ("b.syx", 2, 3)]
    assert summary.extra == {"linked": 3}
    assert summary.issues == (issues[0], issues[0])
    assert summary.imported == 3


def test_hidden_none_and_explicit_index() -> None:
    library = _library()
    with library:
        hidden_id = library.insert_record(b"ZZ\x01\x01", kind="voice")
        library.hide(hidden_id)
        index = library.hidden_sounds()
        summary_none = ingest.commit_units(
            library, [_unit("a.syx", _rec(b"AA\x01\x01"))], hidden=None
        )
        summary_explicit = ingest.commit_units(
            library,
            [_unit("b.syx", _rec(b"AA\x01\x01"))],
            hidden=index,
        )
    assert summary_none.imported == 1
    assert (summary_explicit.imported, summary_explicit.hidden_skipped) == (
        0,
        1,
    )


def test_auto_hidden_calls_once_and_ignores_builder_errors() -> None:
    calls = {"n": 0}

    class _Store:
        def __init__(self, fail: type[Exception] | None = None) -> None:
            self.fail = fail

        def hidden_sounds(self) -> HiddenSounds:
            calls["n"] += 1
            if self.fail is not None:
                raise self.fail("cannot index")
            return HiddenSounds([], codec=_Codec())

        def transaction(self) -> contextlib.AbstractContextManager[None]:
            return contextlib.nullcontext()

        def find_matches(self, record: bytes, kind: str) -> list[SyxMatch]:
            return []

        def insert_record(  # noqa: PLR0913 -- the store signature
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
            return 1

    units = [
        _unit("a.syx", _rec(b"AA\x01\x01")),
        _unit("b.syx", _rec(b"BB\x02\x02")),
    ]
    store = _Store()
    summary = ingest.commit_units(store, units)
    assert (calls["n"], summary.imported) == (1, 2)
    for error in (ValueError, RuntimeError, sqlite3.Error):
        summary = ingest.commit_units(_Store(error), units)
        assert summary.imported == 2


def test_progress_cancel_and_non_store_error_propagation() -> None:
    library = _library()
    calls: list[tuple[int, int, str]] = []

    def cancel() -> bool:
        return len(calls) >= 1

    summary = ingest.commit_units(
        library,
        [_unit("a.syx", _rec(b"AA\x01\x01")), _unit("b.syx")],
        progress=lambda done, total, shown: calls.append((done, total, shown)),
        cancel=cancel,
    )
    assert summary.cancelled is True
    assert calls == [(1, 2, "a.syx")]

    class _Exploding:
        def transaction(self) -> contextlib.AbstractContextManager[None]:
            return contextlib.nullcontext()

        def find_matches(self, record: bytes, kind: str) -> list[SyxMatch]:
            raise TypeError("not a store error")

        def insert_record(  # noqa: PLR0913 -- the store signature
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
            return 1

    with pytest.raises(TypeError, match="not a store error"):
        ingest.commit_units(
            _Exploding(), [_unit("a.syx", _rec(b"AA\x01\x01"))]
        )


def test_dry_run_does_not_see_earlier_units(tmp_path: Path) -> None:
    (tmp_path / "a.syx").write_bytes(b"AA\x01\x01")
    (tmp_path / "b.syx").write_bytes(b"AA\x01\x01")

    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        data = files[0].local_path.read_bytes()
        return ingest.ParsedUnit(
            label=files[0].display_path,
            provenance=(files[0].provenance,),
            container="syx",
            records=(ingest.ParsedRecord("voice", data),),
        )

    library = _library()
    with library:
        summary = ingest.import_path(
            tmp_path, library, parse=parse, dry_run=True
        )
        assert (summary.scanned, summary.imported) == (2, 2)
        assert library.count() == 0


def test_import_path_cancel_commits_nothing(tmp_path: Path) -> None:
    (tmp_path / "a.syx").write_bytes(b"AA\x01\x01")

    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        return unit_of(files)

    summary = ingest.import_path(
        tmp_path, _library(), parse=parse, cancel=lambda: True
    )
    assert (summary.scanned, summary.imported, summary.cancelled) == (
        1,
        0,
        True,
    )


def test_import_path_after_unit_reads_staged_files(tmp_path: Path) -> None:
    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("a.syx", b"AA\x01\x01")
    staged_paths: list[Path] = []
    sizes: list[int] = []

    def parse(files: Sequence[staging.ImportFile]) -> ingest.ParsedUnit:
        staged_paths.append(files[0].local_path)
        return unit_of(files)

    def after_unit(
        unit: ingest.ParsedUnit, imported_in_unit: int
    ) -> tuple[Mapping[str, int], Sequence[ingest.IngestIssue]]:
        assert staged_paths[0].exists()
        sizes.append(staged_paths[0].stat().st_size)
        assert staged_paths[0].read_bytes() == b"AA\x01\x01"
        return {"units": 1}, ()

    summary = ingest.import_path(
        archive, _library(), parse=parse, after_unit=after_unit
    )
    assert (summary.imported, summary.extra) == (1, {"units": 1})
    assert sizes == [4]
