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

"""x5ded's own v1 store, migrated and read back under its codec.

The fixture is one run of x5ded's pre-cutover
``tools/dump_legacy_v1_fixture.py`` through the legacy ``x5.syxdb`` insert
path: six invented records, three programs and three combinations, with
the annotations and fixed timestamps the generator wrote and real SHA-256
keys under the old mask. One program pair is a rename (a full duplicate)
and one combination pair differs in a single effect byte (an FX-only
duplicate), so a migration that recomputed a key -- or a codec whose mask
had drifted -- would have something to fail on.

The codec below spells x5ded's facts locally. The project is not imported
on purpose: this file pins the shared store against a real file the
retiring project wrote, not against the modules it will become.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from vinsynlib.syxdb import (
    SCHEMA_VERSION,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    extra_digest,
    full_digest,
    sound_digest,
    tier,
)

#: ``x5.messages.NAME_LEN``: both kinds carry the name in their first ten
#: bytes, which is the run :func:`x5.messages.decode_name` reads. Spelled
#: with its provenance rather than imported, because this test pins the
#: store against a fixture, not the project against itself.
NAME_OFFSET = 0
NAME_BYTES = 10

#: ``x5.effects.EFFECT_BLOCK_SIZE``: the common effect block of
#: ``docs/EFFECTS.md``, 29 bytes wide in either kind.
FX_BYTES = 29

#: ``x5.effects.block_offset``: the effect block starts at 135 in a
#: program and at 11 in a combination.
FX_OFFSETS = {"program": 135, "combination": 11}

#: ``x5.dumps.PROGRAM_RECORD`` and ``x5.dumps.COMBINATION_RECORD``: a
#: record is exactly this wide or it is not this kind.
RECORD_BYTES = {"program": 164, "combination": 136}

#: The committed fixture: one deterministic legacy generator run.
FIXTURE = Path(__file__).parent / "fixtures" / "legacy_v1_x5ded.db"

#: Every column the legacy store wrote. The migration may add
#: ``extra_digest``; nothing else may move.
_LEGACY_COLUMNS = (
    "kind",
    "record",
    "name",
    "name_key",
    "sound_digest",
    "full_digest",
    "source_kind",
    "source_path",
    "source_slot",
    "source_label",
    "imported_at",
    "favourite",
    "rating",
    "tags",
    "note",
    "active",
)


class X5NameCodec(RecordCodec):
    """x5ded's half of the contract: two widths, the name, the FX block.

    ``name`` is the legacy derivation: ten bytes read as printable ASCII
    (anything else a space), trailing spaces dropped and leading ones
    kept, so a centred name stays centred. The sound mask clears exactly
    the name and the effect block -- a rename and an FX tweak are then
    the same sound -- and ``fx_bytes`` returns the block whose difference
    makes a duplicate FX-only. ``extra_mask`` stays ``None``: x5ded has
    no remap tier, so its extra key is empty by construction.
    """

    kinds = {
        "program": KindSpec(
            name="program",
            record_bytes=RECORD_BYTES["program"],
            help="one x5ded program record",
        ),
        "combination": KindSpec(
            name="combination",
            record_bytes=RECORD_BYTES["combination"],
            help="one x5ded combination record",
        ),
    }

    def name(self, record: bytes, kind: str) -> str:
        return "".join(
            chr(byte) if 32 <= byte <= 126 else " "
            for byte in record[NAME_OFFSET : NAME_OFFSET + NAME_BYTES]
        ).rstrip()

    def sound_mask(self, kind: str) -> Mask:
        return Mask(
            (NAME_OFFSET * 8, NAME_BYTES * 8),
            (FX_OFFSETS[kind] * 8, FX_BYTES * 8),
        )

    def fx_bytes(self, record: bytes, kind: str) -> bytes:
        start = FX_OFFSETS[kind]
        return bytes(record[start : start + FX_BYTES])


@contextmanager
def _raw(path: Path) -> Iterator[sqlite3.Connection]:
    """A plain connection, for reading the file outside the store."""
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def _version_of(path: Path) -> int:
    with _raw(path) as con:
        row = con.execute("PRAGMA user_version").fetchone()
        assert row is not None
        return int(row[0])


def _columns_of(path: Path) -> list[str]:
    with _raw(path) as con:
        rows = con.execute("PRAGMA table_info(records)")
        return [str(row[1]) for row in rows]


def _snapshot(path: Path) -> dict[int, dict[str, Any]]:
    """Every legacy column of every row, keyed by id.

    ``extra_digest`` is deliberately absent: it is the one column the
    migration adds, and its value is asserted on its own.
    """
    columns = ", ".join(_LEGACY_COLUMNS)
    with _raw(path) as con:
        rows = con.execute(
            f"SELECT id, {columns} FROM records ORDER BY id"  # noqa: S608
        )
        return {
            int(row["id"]): {name: row[name] for name in _LEGACY_COLUMNS}
            for row in rows
        }


@pytest.fixture
def fixture_copy(tmp_path: Path) -> Path:
    """The committed fixture, copied so the test can never touch it."""
    path = tmp_path / "legacy_v1_x5ded.db"
    shutil.copyfile(FIXTURE, path)
    return path


def test_migration_keeps_every_row_and_the_codec_reproduces_it(
    fixture_copy: Path,
) -> None:
    """The shared column is added; rows, annotations and keys stay put.

    The snapshot is taken raw before the store is opened, so the
    comparison is against the legacy file itself rather than against what
    the migration wrote. Afterwards the library's own digest functions
    are asked with the local codec: the stored sound key must be the
    name-plus-FX-masked hash, the stored full key the raw hash, and the
    extra key empty because this instrument has no looser tier.
    """
    before = _snapshot(fixture_copy)
    assert len(before) == 6
    assert {row["kind"] for row in before.values()} == set(RECORD_BYTES)

    codec = X5NameCodec()
    with SyxLibrary(str(fixture_copy), codec=codec) as library:
        assert _version_of(fixture_copy) == SCHEMA_VERSION
        assert SCHEMA_VERSION == 1
        columns = _columns_of(fixture_copy)
        assert "extra_digest" in columns
        assert "remap_digest" not in columns
        assert columns.count("extra_digest") == 1

        after = _snapshot(fixture_copy)
        assert after.keys() == before.keys()
        assert library.count(inactive=True) == len(before)

        for record_id, old in before.items():
            new = after[record_id]
            for column in _LEGACY_COLUMNS:
                assert new[column] == old[column], (record_id, column)

            row = library.get(record_id)
            assert row.record == old["record"]
            assert row.kind == old["kind"]
            assert row.extra_digest == ""
            assert row.sound_digest == old["sound_digest"]
            assert row.full_digest == old["full_digest"]
            assert (
                sound_digest(row.record, row.kind, codec) == row.sound_digest
            )
            assert full_digest(row.record) == row.full_digest
            assert extra_digest(row.record, row.kind, codec) == ""
            # The stored name survives verbatim, including the trailing
            # spaces the fixture supplied instead of taking them from the
            # record. The codec's derivation is the legacy ten-byte
            # rstrip, so it agrees with the name once those are dropped.
            assert codec.name(row.record, row.kind) == row.name.rstrip()


def test_both_kinds_read_and_the_two_pairs_still_tier(
    fixture_copy: Path,
) -> None:
    """Each kind is listed at its own width, and the fixture's pairs hold.

    The generator built one renamed program pair and one combination pair
    whose only difference is an effect byte. The first is a full
    duplicate and the second an FX-only one -- which is also the only
    assertion that proves ``fx_bytes`` reads the block the mask clears.
    """
    before = _snapshot(fixture_copy)
    expected = {
        kind: sorted(
            record_id
            for record_id, row in before.items()
            if row["kind"] == kind
        )
        for kind in RECORD_BYTES
    }
    codec = X5NameCodec()
    with SyxLibrary(str(fixture_copy), codec=codec) as library:
        for kind, width in RECORD_BYTES.items():
            rows = library.list_records(kind=kind)
            assert [row.id for row in rows] == expected[kind]
            assert {row.kind for row in rows} == {kind}
            assert {len(row.record) for row in rows} == {width}
            assert library.count(kind=kind) == len(rows)

        groups: dict[tuple[str, str], list[int]] = {}
        for record_id, row in sorted(before.items()):
            key = (row["kind"], row["sound_digest"])
            groups.setdefault(key, []).append(record_id)
        duplicates = [ids for ids in groups.values() if len(ids) == 2]
        assert len(duplicates) == 2
        assert sorted(
            tier(library.get(a).record, library.get(b).record, codec)
            for a, b in duplicates
        ) == ["full", "fx-only"]


def test_reopening_the_migrated_store_is_idempotent(
    fixture_copy: Path,
) -> None:
    """A second open reads a shared file, not an adopter's file again.

    The raw bytes are deliberately not compared: opening touches the
    header and the WAL on every pass. What must not move is the row data,
    the keys and the shape -- one ``extra_digest`` column, no second one.
    """
    with SyxLibrary(str(fixture_copy), codec=X5NameCodec()):
        pass
    migrated = _snapshot(fixture_copy)
    keys = {
        record_id: (row["sound_digest"], row["full_digest"])
        for record_id, row in migrated.items()
    }

    with SyxLibrary(str(fixture_copy), codec=X5NameCodec()) as library:
        assert _version_of(fixture_copy) == SCHEMA_VERSION
        assert _snapshot(fixture_copy) == migrated
        rows = library.list_records(inactive=True)
        assert {
            row.id: (row.sound_digest, row.full_digest) for row in rows
        } == keys
        assert all(row.extra_digest == "" for row in rows)
        assert _columns_of(fixture_copy).count("extra_digest") == 1


def test_an_unrelated_v1_shape_is_still_refused(tmp_path: Path) -> None:
    """The number says "older"; the columns say whose file it is.

    A table carrying only ``id``, ``kind`` and ``record`` is somebody
    else's v1 -- or an unfinished one -- and has no sound key to trust.
    The store refuses an older shape it does not recognise with its own
    ``NotImplementedError`` and leaves the file exactly as it was read.
    """
    path = tmp_path / "stranger.db"
    with _raw(path) as con:
        # WAL first, so the open's own journal-mode pragma is a no-op and
        # the byte comparison pins the fence rather than the mode.
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(
            "CREATE TABLE records ("
            "id INTEGER PRIMARY KEY, kind TEXT, record BLOB)"
        )
        con.execute("PRAGMA user_version = 1")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path), codec=X5NameCodec())

    assert path.read_bytes() == before
    assert _version_of(path) == 1
    assert _columns_of(path) == ["id", "kind", "record"]
