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

"""The codec's digest scheme, re-indexing and clearing the records."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    sound_digest,
)

RECORD = b"AA\x01\x02\x03\x04"
#: RECORD with a different last byte.
RECORD_FX = b"AA\x01\x02\x03\x09"


class NameOnlyCodec(RecordCodec):
    """Masks the two name bytes; scheme "name-1"."""

    kinds = {"voice": KindSpec("voice", 6)}
    digest_scheme = "name-1"
    digest_scheme_key = "test_digest_scheme"

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class FxMaskedCodec(NameOnlyCodec):
    """Also masks the last byte; a new scheme, "fx-1"."""

    digest_scheme = "fx-1"

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16), (40, 8))


def stamp(path: Path, key: str = "test_digest_scheme") -> str | None:
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT value FROM library_meta WHERE key = ?", (key,)
        ).fetchone()
    return None if row is None else str(row[0])


def test_a_codec_without_a_scheme_stamps_nothing(tmp_path: Path) -> None:
    class Plain(NameOnlyCodec):
        digest_scheme = ""

    path = tmp_path / "lib.db"
    SyxLibrary(str(path), codec=Plain()).close()
    assert stamp(path) is None


def test_a_new_file_is_stamped_with_the_scheme(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    SyxLibrary(str(path), codec=NameOnlyCodec()).close()
    assert stamp(path) == "name-1"


def test_a_new_scheme_reindexes_once_and_restamps(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=NameOnlyCodec()) as old:
        record_id = old.insert_record(RECORD, kind="voice", name="Keep me")
    with SyxLibrary(str(path), codec=FxMaskedCodec()) as new:
        row = new.get(record_id)
        assert row.sound_digest == sound_digest(
            RECORD, "voice", FxMaskedCodec()
        )
        assert row.name == "Keep me"
        assert [m.row.id for m in new.find_matches(RECORD_FX, "voice")] == [
            record_id
        ]
    assert stamp(path) == "fx-1"


def test_reindex_recomputes_every_row_and_counts_them(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=NameOnlyCodec()) as library:
        first = library.insert_record(RECORD, kind="voice")
        second = library.insert_record(RECORD_FX, kind="voice")
        library.set_active(second, False)
        library.codec = FxMaskedCodec()
        assert library.reindex() == 2
        expected = sound_digest(RECORD, "voice", FxMaskedCodec())
        assert library.get(first).sound_digest == expected
        assert library.get(second).sound_digest == expected


def test_clear_records_deletes_every_row_and_keeps_the_stamp(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=NameOnlyCodec()) as library:
        library.insert_record(RECORD, kind="voice")
        hidden = library.insert_record(RECORD_FX, kind="voice")
        library.set_active(hidden, False)
        assert library.clear_records() == 2
        assert library.count(inactive=True) == 0
    assert stamp(path) == "name-1"
