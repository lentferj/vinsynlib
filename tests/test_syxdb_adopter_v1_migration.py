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

"""The adopters' v1 store shape, migrated in place.

ensqsqed's local store -- and, later, x5ded's -- numbered its own schema
1 and wrote the shared record columns under that stamp, but it predates
the shared module's second, looser digest column. The number therefore
cannot tell the file from this build's own v1; the columns do. A file
carrying the shared record columns and neither ``extra_digest`` nor
``remap_digest`` is the adopters' shape and gains the column empty, with
its rows, its reserved ``tier`` column and its digests untouched. A v1
file of any other shape, and every newer file, stays refused.

The fixture is one deterministic run of :func:`_build_v1_store`, checked
in so the migration is also pinned against bytes the test's own code did
not just write. Its digests are real SHA-256 values over the invented
records, computed the way the legacy store computed them: the sound key
with the name field zeroed, the full key over the raw bytes.
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from vinsynlib.syxdb import SCHEMA_VERSION, SyxLibrary

#: The legacy store's schema number, which is also this build's first.
LEGACY_SCHEMA_VERSION = 1

#: ensqsqed's record width and the name field its sound key masked. The
#: literals are the fixture's own facts, deliberately not imported from
#: the project: this test pins the shape, not the codec.
SOUND_BYTES = 204
NAME_OFFSET = 177
NAME_BYTES = 14

#: The committed fixture: one deterministic run of :func:`_build_v1_store`.
FIXTURE = Path(__file__).parent / "fixtures" / "legacy_v1_ensqsqed.db"

#: ensqsqed's ``_SCHEMA`` from its ``sq/syxdb.py``: the same statements
#: and index names, with the source's inline column comments dropped to
#: keep every line short. A file this test builds and the committed
#: fixture share it.
_LEGACY_V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL DEFAULT 'sound',
    record       BLOB    NOT NULL,
    name         TEXT    NOT NULL DEFAULT '',
    name_key     TEXT    NOT NULL DEFAULT '',
    sound_digest TEXT    NOT NULL DEFAULT '',
    full_digest  TEXT    NOT NULL DEFAULT '',
    source_kind  TEXT    NOT NULL DEFAULT '',
    source_path  TEXT    NOT NULL DEFAULT '',
    source_slot  INTEGER,
    source_label TEXT    NOT NULL DEFAULT '',
    imported_at  REAL    NOT NULL DEFAULT 0,
    favourite    INTEGER NOT NULL DEFAULT 0,
    rating       INTEGER NOT NULL DEFAULT 0,
    tags         TEXT    NOT NULL DEFAULT '',
    note         TEXT    NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    tier         TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS records_kind_sound ON records (kind, sound_digest);
CREATE INDEX IF NOT EXISTS records_name_key   ON records (kind, name_key);
CREATE INDEX IF NOT EXISTS records_rating     ON records (rating DESC);
CREATE INDEX IF NOT EXISTS records_active     ON records (active);
"""

_INSERT = (
    "INSERT INTO records (kind, record, name, name_key, sound_digest, "
    "full_digest, source_kind, source_path, source_slot, source_label, "
    "imported_at, favourite, rating, tags, note, active, tier) "
    "VALUES (:kind, :record, :name, :name_key, :sound_digest, "
    ":full_digest, :source_kind, :source_path, :source_slot, "
    ":source_label, :imported_at, :favourite, :rating, :tags, :note, "
    ":active, :tier)"
)


def _sound_record(seed: int, name: str) -> bytes:
    """A 204-byte invented sound, deterministic for ``seed`` and ``name``.

    The name is written into the field the legacy store masked, so the
    sound key and the full key are honestly different values over the
    same record. Nothing reads the bytes back as an Ensoniq program; the
    store treats the column as an opaque blob.
    """
    data = bytearray((byte * seed + 11) % 256 for byte in range(SOUND_BYTES))
    field = name.encode("ascii").ljust(NAME_BYTES, b" ")
    data[NAME_OFFSET : NAME_OFFSET + NAME_BYTES] = field
    return bytes(data)


def _digests(record: bytes) -> tuple[str, str]:
    """The legacy sound and full keys of one record.

    The sound key clears the name field, exactly as ensqsqed's store did;
    the full key hashes the raw record. Both are plain SHA-256, spelled
    here so the test can recompute what the fixture carries without
    importing the project.
    """
    masked = bytearray(record)
    masked[NAME_OFFSET : NAME_OFFSET + NAME_BYTES] = bytes(NAME_BYTES)
    return (
        hashlib.sha256(bytes(masked)).hexdigest(),
        hashlib.sha256(record).hexdigest(),
    )


#: The frozen digests of the two invented records, as the committed
#: fixture carries them. The test recomputes these with :func:`_digests`
#: too, so a drifted builder fails before the migration is blamed.
_GOLDEN = {
    "Ardent Glint": (
        "97d2c1691ad0a609092fef076918fbc488daa0ac6977ae612d52ec74968f19bc",
        "1ece0d394e5fa1b8253336926ff31d6efb530dcd0a033e0e59805d86475ecf20",
    ),
    "Quiet Lattice": (
        "2eda9681f5806cebf4345f0e0807d98bf04201461288a1941222835ce22d07b9",
        "5d1a84c29f8def0f48fa55be6c314008bbc12e5bd720277dee49bc07c69dcee8",
    ),
}

#: Two rows as the legacy insert path wrote them: one plain import, one
#: annotated, soft-hidden device capture. Fixed stamps, so the built file
#: and the committed fixture follow the same recipe.
_ROWS: tuple[dict[str, object], ...] = (
    {
        "kind": "sound",
        "record": _sound_record(1, "Ardent Glint"),
        "name": "Ardent Glint",
        "source_kind": "syx",
        "source_path": "/banks/invented.syx",
        "source_slot": None,
        "source_label": "invented bank",
        "imported_at": 1731000000.0,
        "favourite": 0,
        "rating": 3,
        "tags": "lead bright",
        "note": "first invented sound",
        "active": 1,
        "tier": "",
    },
    {
        "kind": "sound",
        "record": _sound_record(2, "Quiet Lattice"),
        "name": "Quiet Lattice",
        "source_kind": "device",
        "source_path": "",
        "source_slot": 12,
        "source_label": "device",
        "imported_at": 1731000100.0,
        "favourite": 1,
        "rating": 5,
        "tags": "pad slow",
        "note": "second invented sound",
        "active": 0,
        "tier": "",
    },
)


def _build_v1_store(path: Path) -> None:
    """Write a file in the adopters' v1 shape, WAL mode and all.

    The legacy store ran WAL on every open, so its files carry the mode
    in their header; the fixture is built in the same mode so a later
    open sees the file it expects. Digests come from :func:`_digests`,
    the same recipe the golden literals were frozen from.
    """
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(_LEGACY_V1_SCHEMA)
        for row in _ROWS:
            name = str(row["name"])
            record = cast(bytes, row["record"])
            sound, full = _digests(record)
            con.execute(
                _INSERT,
                {
                    **row,
                    "name_key": name.lower(),
                    "sound_digest": sound,
                    "full_digest": full,
                },
            )
        con.execute(f"PRAGMA user_version = {LEGACY_SCHEMA_VERSION}")
        con.commit()
    finally:
        con.close()


@contextlib.contextmanager
def _raw(path: Path) -> Iterator[sqlite3.Connection]:
    """A plain connection, for reading what the fence did or left alone."""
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


@pytest.fixture(params=["built", "committed"])
def adopter_v1_store(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """The adopters' v1 store, built here or the committed fixture.

    Two sources for the same shape: one built in the test process, one
    committed as bytes, so the migration holds for a file the test never
    had a hand in writing.
    """
    path = tmp_path / f"{request.param}.db"
    if request.param == "committed":
        shutil.copyfile(FIXTURE, path)
    else:
        _build_v1_store(path)
    return path


def test_opening_an_adopter_v1_store_migrates_it_to_the_shared_schema(
    adopter_v1_store: Path,
) -> None:
    with SyxLibrary(str(adopter_v1_store)) as library:
        assert _version_of(adopter_v1_store) == SCHEMA_VERSION
        indexes = {
            str(row["name"])
            for row in library._db.execute("PRAGMA index_list(records)")
        }
        assert indexes == {
            "records_kind_sound",
            "records_kind_extra",
            "records_name_key",
            "records_rating",
            "records_active",
        }
        columns = {
            str(row["name"])
            for row in library._db.execute("PRAGMA table_info(records)")
        }
        assert "extra_digest" in columns
        assert "remap_digest" not in columns
        # The adopter's own reserved column is kept, not rebuilt away.
        assert "tier" in columns


def test_migrated_rows_read_back_with_every_annotation(
    adopter_v1_store: Path,
) -> None:
    with SyxLibrary(str(adopter_v1_store)) as library:
        visible = library.list_records()
        assert [row.name for row in visible] == ["Ardent Glint"]
        assert len(library.list_records(inactive=True)) == 2

        first = library.get(1)
        assert first.kind == "sound"
        assert first.record == _sound_record(1, "Ardent Glint")
        assert first.name == "Ardent Glint"
        assert first.name_key == "ardent glint"
        assert first.source_kind == "syx"
        assert first.source_path == "/banks/invented.syx"
        assert first.source_slot is None
        assert first.source_label == "invented bank"
        assert first.imported_at == 1731000000.0
        assert first.favourite is False
        assert first.rating == 3
        assert first.tags == "lead bright"
        assert first.note == "first invented sound"
        assert first.active is True
        # The shared module's extra tier did not exist in the legacy file,
        # and the empty string is how "no extra tier" is spelled.
        assert first.extra_digest == ""

        second = library.get(2)
        assert second.record == _sound_record(2, "Quiet Lattice")
        assert second.name_key == "quiet lattice"
        assert second.source_kind == "device"
        assert second.source_slot == 12
        assert second.source_label == "device"
        assert second.imported_at == 1731000100.0
        assert second.favourite is True
        assert second.rating == 5
        assert second.tags == "pad slow"
        assert second.note == "second invented sound"
        assert second.active is False
        assert second.extra_digest == ""


def test_migration_carries_the_digests_unchanged(
    adopter_v1_store: Path,
) -> None:
    """The stored keys survive value for value, and are the frozen ones.

    Read with a plain connection before the migration and compared
    through the store afterwards: a migration that recomputed anything
    would need the instrument's codec, which it does not have, so the
    only honest outcome is equality. The golden literals are recomputed
    from the invented records as well, so the fixture's values cannot
    drift away from what the legacy recipe produces.
    """
    with _raw(adopter_v1_store) as con:
        before = {
            int(row["id"]): (
                str(row["name"]),
                str(row["sound_digest"]),
                str(row["full_digest"]),
            )
            for row in con.execute(
                "SELECT id, name, sound_digest, full_digest FROM records"
            )
        }
    assert len(before) == 2
    for record_id, (name, sound, full) in before.items():
        assert _digests(_sound_record(record_id, name)) == (sound, full)
        assert _GOLDEN[name] == (sound, full)

    with SyxLibrary(str(adopter_v1_store)) as library:
        for record_id, (_name, sound, full) in before.items():
            row = library.get(record_id)
            assert row.sound_digest == sound
            assert row.full_digest == full
            assert row.extra_digest == ""


def test_the_reserved_tier_column_keeps_its_values(
    tmp_path: Path,
) -> None:
    """A non-empty tier is not the shape's marker, so it must survive.

    The legacy store only ever wrote ``''``, but the migration's contract
    is that every other column is left alone -- so a hand-set value is
    the case that proves the ``ALTER TABLE`` did not rebuild the table.
    """
    path = tmp_path / "tiered.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute("UPDATE records SET tier = 'full' WHERE id = 1")
        con.commit()
    with SyxLibrary(str(path)):
        pass
    with _raw(path) as con:
        tiers = {
            int(row["id"]): str(row["tier"])
            for row in con.execute("SELECT id, tier FROM records")
        }
    assert tiers == {1: "full", 2: ""}


def test_reopening_a_migrated_store_is_idempotent(
    adopter_v1_store: Path,
) -> None:
    """The second open reads a shared file, not an adopter's again."""
    with SyxLibrary(str(adopter_v1_store)):
        pass
    with SyxLibrary(str(adopter_v1_store)) as library:
        assert len(library.list_records(inactive=True)) == 2
        assert library.get(1).extra_digest == ""
        assert _version_of(adopter_v1_store) == SCHEMA_VERSION
    columns = _columns_of(adopter_v1_store)
    assert "extra_digest" in columns
    assert "tier" in columns


def test_a_v1_store_of_another_shape_is_still_refused(
    tmp_path: Path,
) -> None:
    """The required columns are the reader; a v1 stranger is not adopted.

    A table carrying only ``id`` and ``record`` is somebody else's v1 --
    or an unfinished one -- and has no sound key to trust. It gets the
    refusal, not the migration, and is left exactly as it was read.
    """
    path = tmp_path / "stranger.db"
    with _raw(path) as con:
        # WAL first, so the open's own journal-mode pragma is a no-op and
        # the byte comparison below pins the fence rather than the mode.
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, record BLOB)"
        )
        con.execute("PRAGMA user_version = 1")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 1
    assert _columns_of(path) == {"id", "record"}


def test_a_v1_file_without_a_records_table_is_still_refused(
    tmp_path: Path,
) -> None:
    """An unrelated table at v1 is not a store, whatever its number says."""
    path = tmp_path / "unrelated.db"
    with _raw(path) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        con.execute("PRAGMA user_version = 1")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 1
    with _raw(path) as con:
        tables = {
            str(row[0])
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert "notes" in tables
    assert "records" not in tables


def test_a_v1_file_carrying_the_remap_marker_is_refused(
    tmp_path: Path,
) -> None:
    """The marker column excludes a file from the adopter-v1 branch.

    A v1 table with ``remap_digest`` is nanosyned's intermediate shape at
    a number this build cannot read, not an adopter's v1 -- the absence
    of *both* digest columns is part of the recognition.
    """
    path = tmp_path / "remap-v1.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute(
            "ALTER TABLE records "
            "ADD COLUMN remap_digest TEXT NOT NULL DEFAULT ''"
        )
        con.commit()
    before = path.read_bytes()

    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 1


def test_a_newer_file_is_still_refused(tmp_path: Path) -> None:
    path = tmp_path / "v2.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute("PRAGMA user_version = 2")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="newer"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 2


def test_a_v1_file_missing_a_shared_column_is_refused(tmp_path: Path) -> None:
    """The whole shared shape minus the new digest column is the reader.

    An unfinished v1 table -- one that lacks, say, ``tags`` -- is not an
    adopter's store. Adopting it would add ``extra_digest`` and then read
    the missing column as if every row had written it empty, turning a
    broken file into a plausible one.
    """
    path = tmp_path / "incomplete-v1.db"
    with _raw(path) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(
            """
            CREATE TABLE records (
                id           INTEGER PRIMARY KEY,
                kind         TEXT    NOT NULL DEFAULT 'sound',
                record       BLOB    NOT NULL,
                name         TEXT    NOT NULL DEFAULT '',
                name_key     TEXT    NOT NULL DEFAULT '',
                sound_digest TEXT    NOT NULL DEFAULT '',
                full_digest  TEXT    NOT NULL DEFAULT '',
                source_kind  TEXT    NOT NULL DEFAULT '',
                source_path  TEXT    NOT NULL DEFAULT '',
                source_slot  INTEGER,
                source_label TEXT    NOT NULL DEFAULT '',
                imported_at  REAL    NOT NULL DEFAULT 0,
                favourite    INTEGER NOT NULL DEFAULT 0,
                rating       INTEGER NOT NULL DEFAULT 0,
                note         TEXT    NOT NULL DEFAULT '',
                active       INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        con.execute("PRAGMA user_version = 1")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 1
    assert "extra_digest" not in _columns_of(path)


def test_a_versionless_adopter_shaped_file_is_refused(tmp_path: Path) -> None:
    """The shape alone does not adopt a file; the v1 stamp is required too.

    A file with the adopter columns but no ``user_version`` is not one this
    build wrote or migrated. The version picks the migration, and zero has
    never been an adopter's stamp, so it stays the versionless refusal.
    """
    path = tmp_path / "unstamped.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute("PRAGMA user_version = 0")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="no schema stamp"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 0
    assert "extra_digest" not in _columns_of(path)


def test_a_failed_adopter_migration_rolls_back_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure after the ALTER leaves the file as it was read.

    The migration opens its own transaction because DDL is not wrapped by
    sqlite3's implicit one. The index statement is made to fail after the
    column has been added: the column must be gone again, and neither the
    stamp nor a byte of the file may say the migration ran.
    """
    import vinsynlib.syxdb as syxdb_module

    path = tmp_path / "halfway.db"
    _build_v1_store(path)
    before = path.read_bytes()
    monkeypatch.setattr(
        syxdb_module,
        "_CREATE_KIND_EXTRA",
        "CREATE INDEX records_kind_extra ON records (no_such_column)",
    )

    with pytest.raises(sqlite3.OperationalError, match="no_such_column"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    assert _version_of(path) == 1
    assert "extra_digest" not in _columns_of(path)
