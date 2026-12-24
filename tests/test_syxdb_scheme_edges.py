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

"""Digest-scheme edges: defaults, no-op reopen, refusals, untouched rows."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    extra_digest,
    full_digest,
    sound_digest,
)

RECORD = b"AA\x01\x02\x03\x04"


class SchemeCodec(RecordCodec):
    kinds = {"voice": KindSpec("voice", 6), "perf": KindSpec("perf", 4)}
    digest_scheme = "one"
    digest_scheme_key = "edge_scheme"

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class SameSchemeNewMask(SchemeCodec):
    """A mask change the codec forgot to announce: same scheme string."""

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16), (40, 8))

    def extra_mask(self, kind: str) -> Mask | None:
        return Mask((32, 8))


class VoiceOnly(SameSchemeNewMask):
    kinds = {"voice": KindSpec("voice", 6)}


def test_record_codec_defaults() -> None:
    assert RecordCodec.digest_scheme == ""
    assert RecordCodec.digest_scheme_key == "digest_scheme"


def test_reopening_under_the_same_scheme_does_not_reindex(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "lib.db")
    with SyxLibrary(path, codec=SchemeCodec()) as library:
        record_id = library.insert_record(RECORD, kind="voice")
        stored = library.get(record_id).sound_digest
    with SyxLibrary(path, codec=SameSchemeNewMask()) as library:
        assert library.get(record_id).sound_digest == stored


def test_the_stamp_uses_the_codecs_key(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    SyxLibrary(str(path), codec=SchemeCodec()).close()
    with sqlite3.connect(path) as db:
        rows = db.execute(
            "SELECT key, value FROM library_meta ORDER BY key"
        ).fetchall()
    assert ("edge_scheme", "one") in rows
    assert all(key != "digest_scheme" for key, _value in rows)


def test_reindex_rewrites_all_three_digests_and_nothing_else(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "lib.db")
    with SyxLibrary(path, codec=SchemeCodec()) as library:
        record_id = library.insert_record(
            RECORD, kind="voice", name="Human name", rating=3, tags="x"
        )
        library.set_active(record_id, False)
        before = library.get(record_id)
        codec = SameSchemeNewMask()
        library.codec = codec
        assert library.reindex() == 1
        after = library.get(record_id)
    assert after.sound_digest == sound_digest(RECORD, "voice", codec)
    assert after.extra_digest == extra_digest(RECORD, "voice", codec)
    assert after.full_digest == full_digest(RECORD)
    assert after.extra_digest != before.extra_digest
    assert (
        dataclasses.replace(
            after,
            sound_digest=before.sound_digest,
            extra_digest=before.extra_digest,
        )
        == before
    )


def test_reindex_needs_a_codec() -> None:
    with (
        SyxLibrary(":memory:") as bare,
        pytest.raises(ValueError, match="no codec"),
    ):
        bare.reindex()


def test_reindex_refuses_an_undeclared_kind_and_writes_nothing(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "lib.db")
    with SyxLibrary(path, codec=SchemeCodec()) as library:
        voice = library.insert_record(RECORD, kind="voice")
        library.insert_record(b"PP\x00\x01", kind="perf")
        stored = library.get(voice).sound_digest
        library.codec = VoiceOnly()
        with pytest.raises(ValueError, match="perf"):
            library.reindex()
        assert library.get(voice).sound_digest == stored


def test_an_empty_library_reindexes_nothing(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "lib.db"), codec=SchemeCodec()) as lib:
        assert lib.reindex() == 0
        assert lib.clear_records() == 0


def test_clear_records_leaves_the_store_usable(tmp_path: Path) -> None:
    path = str(tmp_path / "lib.db")
    with SyxLibrary(path, codec=SchemeCodec()) as library:
        library.insert_record(RECORD, kind="voice")
        assert library.clear_records() == 1
        again = library.insert_record(RECORD, kind="voice")
        assert [row.id for row in library.list_records()] == [again]
