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

"""Digest stability over a real legacy v1 file.

The fixture is one deterministic run of ensqsqed's own
``tools/dump_legacy_v1_fixture.py`` through its legacy ``sq.syxdb`` insert
path: five invented records, fixed timestamps, and real SHA-256 keys. Two
of the rows differ only in the name and two share a name with one byte
changed outside it, so a migration that recomputed anything -- or a codec
whose mask had drifted -- would have something to fail on.

The test opens the file through :class:`SyxLibrary` with the instrument's
facts spelled locally, the way the adopting browser supplies them. The
digests are not recomputed by the migration and must not change; the
codec is asked afterwards, and its answers must be the stored strings.
"""

from __future__ import annotations

import hashlib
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
)

#: ensqsqed's record width (``sq.messages.SOUND_BYTES``).
SOUND_BYTES = 204

#: The name field's first byte and width, from ``sq.messages.NAME_OFFSET``
#: and ``sq.messages.NAME_BYTES``. The project is not imported on purpose:
#: this test pins the store against a fixture, not against the codec that
#: wrote it.
NAME_OFFSET = 177
NAME_BYTES = 14

#: The committed fixture: the generator's output, checked in as bytes.
FIXTURE = Path(__file__).parent / "fixtures" / "legacy_v1_library.db"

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
    "tier",
)


class EnsNameCodec(RecordCodec):
    """ensqsqed's shape: one 204-byte ``sound``, the name as its only mask.

    ``name`` is never asked by open or read, which is why an empty answer
    is honest here; the digest paths ask only for the mask. The mask is
    the whole name field, byte for byte, which is exactly the region the
    legacy store zeroed.
    """

    kinds = {
        "sound": KindSpec(
            name="sound",
            record_bytes=SOUND_BYTES,
            help="one Ensoniq SQ sound record",
        )
    }

    def name(self, record: bytes, kind: str) -> str:
        return ""

    def sound_mask(self, kind: str) -> Mask:
        return Mask((NAME_OFFSET * 8, NAME_BYTES * 8))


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


def _columns_of(path: Path) -> set[str]:
    with _raw(path) as con:
        rows = con.execute("PRAGMA table_info(records)")
        return {str(row[1]) for row in rows}


def _snapshot(path: Path) -> dict[int, dict[str, Any]]:
    """Every legacy column of every row, keyed by id.

    ``extra_digest`` is deliberately absent: it is the one column the
    migration adds, and its value is asserted separately.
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
    path = tmp_path / "legacy_v1_library.db"
    shutil.copyfile(FIXTURE, path)
    return path


def test_migration_keeps_every_digest_and_the_codec_reproduces_it(
    fixture_copy: Path,
) -> None:
    """Rows, annotations and keys survive; the mask still explains them.

    Read raw before the store is opened, so the comparison is against the
    legacy file itself rather than against what the migration wrote. The
    second half asks the library's own digest functions with the local
    codec: the stored sound key must be the name-masked hash, the stored
    full key the raw hash, and the extra key empty because this
    instrument has no looser tier.
    """
    before = _snapshot(fixture_copy)
    assert len(before) >= 4
    for row in before.values():
        assert row["kind"] == "sound"
        assert row["sound_digest"]
        assert row["full_digest"]

    codec = EnsNameCodec()
    with SyxLibrary(str(fixture_copy), codec=codec) as library:
        assert _version_of(fixture_copy) == SCHEMA_VERSION
        assert SCHEMA_VERSION == 1
        columns = _columns_of(fixture_copy)
        assert "extra_digest" in columns
        assert "remap_digest" not in columns
        # The adopter's own reserved column is kept, not rebuilt away.
        assert "tier" in columns

        after = _snapshot(fixture_copy)
        assert after.keys() == before.keys()
        assert library.count(inactive=True) == len(before)
        for record_id, old in before.items():
            new = after[record_id]
            for column in _LEGACY_COLUMNS:
                assert new[column] == old[column], (record_id, column)

            row = library.get(record_id)
            assert row.extra_digest == ""
            assert row.sound_digest == old["sound_digest"]
            assert row.full_digest == old["full_digest"]
            assert sound_digest(row.record, "sound", codec) == row.sound_digest
            assert full_digest(row.record) == row.full_digest
            assert extra_digest(row.record, "sound", codec) == ""


def test_the_fixture_pairs_a_name_only_change_and_a_sound_change(
    fixture_copy: Path,
) -> None:
    """The fixture has something for the digest to distinguish.

    Rows 1 and 2 share every byte but the name: one sound key, two full
    keys. Rows 1 and 3 share the name but differ outside it: two sound
    keys. Without both pairs the stability assertion above could pass on
    a store whose keys never disagreed in the first place.
    """
    rows = _snapshot(fixture_copy)
    assert rows[1]["name"] != rows[2]["name"]
    assert rows[1]["sound_digest"] == rows[2]["sound_digest"]
    assert rows[1]["full_digest"] != rows[2]["full_digest"]
    assert rows[1]["name"] == rows[3]["name"]
    assert rows[1]["sound_digest"] != rows[3]["sound_digest"]
    # Varied annotations, as the generator wrote them.
    assert any(row["favourite"] for row in rows.values())
    assert any(not row["active"] for row in rows.values())
    assert len({row["rating"] for row in rows.values()}) >= 3


def test_reopening_the_migrated_store_is_idempotent(
    fixture_copy: Path,
) -> None:
    """The second open reads a shared file, not an adopter's again."""
    with SyxLibrary(str(fixture_copy), codec=EnsNameCodec()):
        pass
    migrated = _snapshot(fixture_copy)
    with SyxLibrary(str(fixture_copy), codec=EnsNameCodec()) as library:
        assert _version_of(fixture_copy) == SCHEMA_VERSION
        assert library.count(inactive=True) == len(migrated)
        assert _snapshot(fixture_copy) == migrated
        assert "extra_digest" in _columns_of(fixture_copy)
        assert "tier" in _columns_of(fixture_copy)


def test_the_committed_fixture_is_never_modified(
    fixture_copy: Path,
) -> None:
    """The work happens on the copy; the checked-in bytes stay put."""
    digest = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    with SyxLibrary(str(fixture_copy), codec=EnsNameCodec()) as library:
        library.count(inactive=True)
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == digest
