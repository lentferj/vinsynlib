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

"""clear_library edges: lock, verification, order and refusals."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary


class Codec(RecordCodec):
    kinds = {"voice": KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class JsonSidecar:
    def __init__(self, path: Path, items: list[str]) -> None:
        self._path = path
        self.cleared = 0
        self.on_clear: Callable[[], None] | None = None
        self.copy_bias = 0
        path.write_text(json.dumps(items))

    @property
    def path(self) -> Path:
        return self._path

    def stats(self, path: Path | None = None) -> Mapping[str, int]:
        source = self._path if path is None else path
        count = len(json.loads(source.read_text()))
        return {"items": count + (self.copy_bias if path else 0)}

    def clear(self) -> Mapping[str, int]:
        if self.on_clear is not None:
            self.on_clear()
        removed = self.stats()
        self._path.write_text("[]")
        self.cleared += 1
        return removed


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SyxLibrary]:
    with SyxLibrary(str(tmp_path / "live" / "lib.db"), codec=Codec()) as lib:
        lib.insert_record(b"AA\x00\x00", kind="voice")
        lib.insert_record(b"AA\x01\x00", kind="voice")
        yield lib


def test_exports() -> None:
    names = syxdb.__all__
    for name in ("ClearReport", "LibraryClearError", "Sidecar"):
        assert name in names
    assert "clear_library" in names
    assert names.index("bind") < names.index("clear_library")
    assert names.index("clear_library") < names.index("default_path")
    assert issubclass(syxdb.LibraryClearError, RuntimeError)


def test_the_sidecar_protocol_is_runtime_checkable(tmp_path: Path) -> None:
    sidecar = JsonSidecar(tmp_path / "s.json", [])
    assert isinstance(sidecar, syxdb.Sidecar)
    assert not isinstance(object(), syxdb.Sidecar)


def test_the_report_is_frozen(library: SyxLibrary, tmp_path: Path) -> None:
    report = syxdb.clear_library(library, backup_dir=tmp_path / "b")
    assert report.sidecars == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.records = 0  # type: ignore[misc]


def test_a_second_clear_while_one_runs_is_refused(
    library: SyxLibrary, tmp_path: Path
) -> None:
    sidecar = JsonSidecar(tmp_path / "live" / "assets.json", ["a"])

    def nested_clear() -> None:
        syxdb.clear_library(library, backup_dir=tmp_path / "inner")

    sidecar.on_clear = nested_clear
    with pytest.raises(syxdb.LibraryClearError) as caught:
        syxdb.clear_library(
            library, backup_dir=tmp_path / "outer", sidecars=[sidecar]
        )
    assert "locked by another clear" in str(caught.value)
    assert "failed to clear the sidecar" in str(caught.value)
    # Sidecars are cleared before the rows, so the rows are still there.
    assert library.count(inactive=True) == 2
    assert (tmp_path / "outer" / "lib.db").is_file()


def test_the_lock_is_released_and_left_beside_the_library(
    library: SyxLibrary, tmp_path: Path
) -> None:
    syxdb.clear_library(library, backup_dir=tmp_path / "one")
    assert Path(f"{library.path}.clear.lock").exists()
    library.insert_record(b"AA\x05\x00", kind="voice")
    report = syxdb.clear_library(library, backup_dir=tmp_path / "two")
    assert report.records == 1


def test_a_sidecar_copy_that_differs_stops_the_clear(
    library: SyxLibrary, tmp_path: Path
) -> None:
    sidecar = JsonSidecar(tmp_path / "live" / "assets.json", ["a"])
    sidecar.copy_bias = 1
    with pytest.raises(syxdb.LibraryClearError, match="do not match"):
        syxdb.clear_library(
            library, backup_dir=tmp_path / "b", sidecars=[sidecar]
        )
    assert sidecar.cleared == 0
    assert library.count(inactive=True) == 2


def test_a_sidecar_that_is_not_on_disk_stops_the_clear(
    library: SyxLibrary, tmp_path: Path
) -> None:
    sidecar = JsonSidecar(tmp_path / "live" / "assets.json", ["a"])
    sidecar.path.unlink()
    sidecar.stats = lambda path=None: {"items": 0}  # type: ignore[method-assign]
    with pytest.raises(syxdb.LibraryClearError, match="missing the sidecar"):
        syxdb.clear_library(
            library, backup_dir=tmp_path / "b", sidecars=[sidecar]
        )
    assert library.count(inactive=True) == 2


def test_a_record_count_mismatch_stops_the_clear(
    library: SyxLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        library, "count", lambda *, kind=None, inactive=False: 99
    )
    with pytest.raises(
        syxdb.LibraryClearError,
        match="backup holds 2 records, the live library holds 99",
    ):
        syxdb.clear_library(library, backup_dir=tmp_path / "b")
    monkeypatch.undo()
    assert library.count(inactive=True) == 2


def test_a_failed_backup_stops_the_clear(
    library: SyxLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("disk full")

    monkeypatch.setattr(library, "backup_to", refuse)
    with pytest.raises(
        syxdb.LibraryClearError, match="failed to back up the library"
    ):
        syxdb.clear_library(library, backup_dir=tmp_path / "b")
    monkeypatch.undo()
    assert library.count(inactive=True) == 2


def test_a_file_as_backup_directory_is_refused(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "b"
    target.write_text("x")
    with pytest.raises(syxdb.LibraryClearError, match="is not a directory"):
        syxdb.clear_library(library, backup_dir=target)
    assert library.count(inactive=True) == 2


def test_sidecars_of_an_in_memory_library_are_cleared(
    tmp_path: Path,
) -> None:
    sidecar = JsonSidecar(tmp_path / "s.json", ["a", "b", "c"])
    with SyxLibrary(":memory:", codec=Codec()) as memory:
        report = syxdb.clear_library(
            memory, backup_dir=tmp_path / "unused", sidecars=[sidecar]
        )
    assert report.sidecars == ({"items": 3},)
    assert report.library_path == ":memory:"
    assert sidecar.cleared == 1
