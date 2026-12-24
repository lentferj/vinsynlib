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

"""clear_library: back up, verify, then clear the rows and the sidecars."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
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
    """A companion store kept as a JSON list in one file."""

    def __init__(self, path: Path, items: list[str]) -> None:
        self._path = path
        path.write_text(json.dumps(items))

    @property
    def path(self) -> Path:
        return self._path

    def stats(self, path: Path | None = None) -> Mapping[str, int]:
        source = self._path if path is None else path
        return {"items": len(json.loads(source.read_text()))}

    def clear(self) -> Mapping[str, int]:
        removed = self.stats()
        self._path.write_text("[]")
        return removed


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SyxLibrary]:
    with SyxLibrary(str(tmp_path / "live" / "lib.db"), codec=Codec()) as lib:
        for number in range(3):
            lib.insert_record(bytes([65, 65, number, 0]), kind="voice")
        lib.set_active(1, False)
        yield lib


def test_clear_backs_up_verifies_and_clears(
    library: SyxLibrary, tmp_path: Path
) -> None:
    sidecar = JsonSidecar(tmp_path / "live" / "assets.json", ["a", "b"])
    backup = tmp_path / "backup"
    report = syxdb.clear_library(
        library, backup_dir=backup, sidecars=[sidecar]
    )
    assert report == syxdb.ClearReport(
        backup_dir=backup,
        records=3,
        sidecars=({"items": 2},),
        library_path=library.path,
    )
    assert library.count(inactive=True) == 0
    assert sidecar.stats() == {"items": 0}
    assert json.loads((backup / "assets.json").read_text()) == ["a", "b"]
    with SyxLibrary(str(backup / "lib.db"), codec=Codec()) as copy:
        assert copy.count(inactive=True) == 3


def test_a_used_backup_directory_is_refused_before_anything_changes(
    library: SyxLibrary, tmp_path: Path
) -> None:
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "older").write_text("x")
    with pytest.raises(syxdb.LibraryClearError, match="is not empty"):
        syxdb.clear_library(library, backup_dir=backup)
    assert library.count(inactive=True) == 3


def test_an_in_memory_library_is_cleared_without_a_backup(
    tmp_path: Path,
) -> None:
    with SyxLibrary(":memory:", codec=Codec()) as memory:
        memory.insert_record(b"AA\x00\x00", kind="voice")
        report = syxdb.clear_library(memory, backup_dir=tmp_path / "unused")
        assert report.backup_dir is None
        assert report.records == 1
        assert memory.count(inactive=True) == 0
    assert not (tmp_path / "unused").exists()
