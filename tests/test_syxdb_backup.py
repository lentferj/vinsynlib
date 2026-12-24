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

"""SyxLibrary.backup_to: a verified copy of the store and its companions."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary

RECORD = b"AA\x01\x02"


class Codec(RecordCodec):
    kinds = {"voice": KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SyxLibrary]:
    with SyxLibrary(str(tmp_path / "live" / "lib.db"), codec=Codec()) as lib:
        lib.insert_record(RECORD, kind="voice")
        lib.insert_record(b"BB\x03\x04", kind="voice")
        yield lib


def test_the_copy_holds_the_rows(library: SyxLibrary, tmp_path: Path) -> None:
    target = tmp_path / "backup"
    copied = library.backup_to(target)
    assert copied[0] == (Path(library.path), target / "lib.db")
    with SyxLibrary(str(target / "lib.db"), codec=Codec()) as copy:
        assert copy.count() == 2


def test_companions_are_copied_beside_it(
    library: SyxLibrary, tmp_path: Path
) -> None:
    sidecar = tmp_path / "live" / "assets.db"
    sidecar.write_bytes(b"sidecar bytes")
    target = tmp_path / "backup"
    copied = library.backup_to(target, companions=[sidecar])
    assert (sidecar, target / "assets.db") in copied
    assert (target / "assets.db").read_bytes() == b"sidecar bytes"


def test_a_non_empty_destination_is_refused(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "backup"
    target.mkdir()
    (target / "old.txt").write_text("keep")
    with pytest.raises(ValueError, match="is not empty"):
        library.backup_to(target)
    assert sorted(p.name for p in target.iterdir()) == ["old.txt"]


def test_an_in_memory_library_has_nothing_to_copy(tmp_path: Path) -> None:
    with SyxLibrary(":memory:", codec=Codec()) as memory:
        assert memory.backup_to(tmp_path / "backup") == []
