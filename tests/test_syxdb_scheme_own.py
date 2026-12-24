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
# FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
# for more details.

"""Extra checks for the codec's digest scheme, reindex and clear."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    sound_digest,
)

RECORD = b"AA\x01\x02\x03\x04"
RECORD_FX = b"AA\x01\x02\x03\x09"


class VoiceCodec(RecordCodec):
    """One kind, no digest scheme; the meta key is the codec's own."""

    kinds = {"voice": KindSpec("voice", 6)}
    digest_scheme_key = "own_scheme_key"

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class MaskedCodec(VoiceCodec):
    """The same kind, the last byte masked too, scheme "m-1"."""

    digest_scheme = "m-1"

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16), (40, 8))


class OtherKeyCodec(VoiceCodec):
    """A scheme under a codec-chosen ``library_meta`` key."""

    digest_scheme = "other-1"
    digest_scheme_key = "other_scheme_key"


def test_record_codec_declares_the_scheme_attributes() -> None:
    assert RecordCodec.digest_scheme == ""
    assert RecordCodec.digest_scheme_key == "digest_scheme"


def test_a_codec_without_a_scheme_stamps_nothing(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    SyxLibrary(str(path), codec=VoiceCodec()).close()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT 1 FROM library_meta WHERE key = 'own_scheme_key'"
        ).fetchone()
    assert row is None


def test_the_scheme_is_stamped_under_the_codecs_key(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.db"
    SyxLibrary(str(path), codec=OtherKeyCodec()).close()
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT value FROM library_meta WHERE key = 'other_scheme_key'"
        ).fetchone()
    assert row is not None
    assert str(row[0]) == "other-1"
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT 1 FROM library_meta WHERE key = 'digest_scheme'"
        ).fetchone()
    assert row is None


def test_reindex_without_a_codec_is_refused(tmp_path: Path) -> None:
    library = SyxLibrary(str(tmp_path / "lib.db"))
    with pytest.raises(ValueError, match="no codec"):
        library.reindex()
    library.close()


def test_reindex_refuses_an_undeclared_kind_before_writing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=VoiceCodec()) as library:
        first = library.insert_record(RECORD, kind="voice")
        with library._db.transaction():
            library._db.execute(
                "INSERT INTO records (kind, record) VALUES (?, ?)",
                ("other", b"zz"),
            )
        with pytest.raises(ValueError) as exc:
            library.reindex()
        assert (
            "record 2 has kind 'other', "
            "which this codec does not declare" in str(exc.value)
        )
        # The refused re-index wrote nothing: the first row keeps
        # the digests it was stored with.
        row = library.get(first)
        assert row.sound_digest == sound_digest(RECORD, "voice", VoiceCodec())
        assert library.count() == 2


def test_reindex_recomputes_hidden_rows_and_keeps_annotations(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=VoiceCodec()) as library:
        first = library.insert_record(
            RECORD, kind="voice", name="Keep me", favourite=True, rating=5
        )
        second = library.insert_record(RECORD_FX, kind="voice")
        library.set_active(second, False)
        library.codec = MaskedCodec()
        assert library.reindex() == 2
        expected = sound_digest(RECORD, "voice", MaskedCodec())
        assert library.get(first).sound_digest == expected
        assert library.get(second).sound_digest == expected
        assert library.get(first).name == "Keep me"
        assert library.get(first).favourite is True


def test_clear_records_keeps_schema_and_meta(tmp_path: Path) -> None:
    path = tmp_path / "lib.db"
    with SyxLibrary(str(path), codec=MaskedCodec()) as library:
        library.insert_record(RECORD, kind="voice")
        hidden = library.insert_record(RECORD_FX, kind="voice")
        library.set_active(hidden, False)
        assert library.clear_records() == 2
        assert library.count(inactive=True) == 0
    with sqlite3.connect(path) as db:
        meta = db.execute(
            "SELECT value FROM library_meta WHERE key = 'own_scheme_key'"
        ).fetchone()
        indexes = db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'records'"
        ).fetchall()
    assert meta is not None
    assert str(meta[0]) == "m-1"
    assert {str(row[0]) for row in indexes} == {
        "records_kind_sound",
        "records_kind_extra",
        "records_name_key",
        "records_rating",
        "records_active",
    }
