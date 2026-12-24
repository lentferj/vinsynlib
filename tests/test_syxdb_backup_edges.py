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

"""backup_to edges: order, journals, force, refusals and verification."""

from __future__ import annotations

from collections.abc import Iterator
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


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SyxLibrary]:
    with SyxLibrary(str(tmp_path / "live" / "lib.db"), codec=Codec()) as lib:
        lib.insert_record(b"AA\x01\x02", kind="voice")
        yield lib


def test_pairs_come_in_base_then_journal_order(
    library: SyxLibrary, tmp_path: Path
) -> None:
    live = tmp_path / "live"
    first = live / "one.db"
    first.write_bytes(b"1")
    Path(f"{first}-wal").write_bytes(b"w")
    missing = live / "absent.db"
    second = live / "two.json"
    second.write_text("{}")
    target = tmp_path / "out"
    copied = library.backup_to(
        target, companions=[str(first), missing, second]
    )
    sources = [source.name for source, _copy in copied]
    db_part = [name for name in sources if name.startswith("lib.db")]
    assert db_part[0] == "lib.db"
    assert sources.index("lib.db") == 0
    rest = sources[len(db_part) :]
    assert rest == ["one.db", "one.db-wal", "two.json"]
    for source, copy in copied:
        assert copy == target / source.name
        assert copy.is_file()


def test_force_overwrites_a_non_empty_destination(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "out"
    target.mkdir()
    (target / "lib.db").write_bytes(b"stale")
    library.backup_to(target, force=True)
    with SyxLibrary(str(target / "lib.db"), codec=Codec()) as copy:
        assert copy.count() == 1


def test_an_empty_existing_directory_is_fine(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "out"
    target.mkdir()
    assert library.backup_to(target)[0][1] == target / "lib.db"


def test_a_file_destination_is_refused(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "out"
    target.write_text("x")
    with pytest.raises(ValueError, match="is not a directory"):
        library.backup_to(target)
    with pytest.raises(ValueError, match="is not a directory"):
        library.backup_to(target, force=True)


def test_nested_destinations_are_created(
    library: SyxLibrary, tmp_path: Path
) -> None:
    target = tmp_path / "a" / "b" / "c"
    library.backup_to(target)
    assert (target / "lib.db").is_file()


def test_memory_creates_no_destination(tmp_path: Path) -> None:
    target = tmp_path / "never"
    with SyxLibrary(":memory:", codec=Codec()) as memory:
        assert memory.backup_to(target, companions=[tmp_path]) == []
    assert not target.exists()


def test_writes_since_open_are_in_the_copy(
    library: SyxLibrary, tmp_path: Path
) -> None:
    for number in range(5):
        library.insert_record(bytes([65, 66, number, 9]), kind="voice")
    library.backup_to(tmp_path / "out")
    with SyxLibrary(str(tmp_path / "out" / "lib.db"), codec=Codec()) as copy:
        assert copy.count() == 6


def test_an_unreadable_copy_fails_the_integrity_check(
    library: SyxLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = syxdb._verify_copy

    def broken_copy(path: Path) -> None:
        path.write_bytes(b"not a database at all " * 64)
        real(path)

    monkeypatch.setattr(syxdb, "_verify_copy", broken_copy)
    with pytest.raises(RuntimeError, match="integrity check failed for"):
        library.backup_to(tmp_path / "out")
