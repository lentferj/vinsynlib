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

"""The fence's first real migration: nanosyned's v3 store, renamed in.

nanosyned's local store numbered its own releases and wrote the extra
digest under the name ``remap_digest``. A file in that shape is renamed
into the shared schema -- column, index and ``user_version`` -- inside one
transaction, and a file whose shape says nothing this build recognises is
still refused with the file left byte for byte as it was read.

A second fixture is the file the legacy code itself wrote -- ten real
records through its own insert path, digests and all -- so the rename
holds for bytes no test here had a hand in building.
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import SCHEMA_VERSION, SyxLibrary, SyxRecord

#: What nanosyned's own store called its schema; also the number a
#: foreign v3 file may carry, which is why the marker column decides.
NANOSYNED_SCHEMA_VERSION = 3

#: The committed fixture: one deterministic run of :func:`_build_v3_store`,
#: checked in so the migration is also pinned against a file none of the
#: test's own code produced.
FIXTURE = Path(__file__).parent / "fixtures" / "nanosyned_v3_library.db"

#: The *real* fixture: the bytes nanosyned's legacy ``nano.syxdb`` wrote
#: through its own insert path -- its ten golden digest-freeze records,
#: with the true legacy digests in every row. The hand-built fixture
#: above pins the shape; this one pins the values, which is the part a
#: stand-in digest cannot vouch for. It is never opened read-write: the
#: legacy store's own open stamps ``user_version``, so a fixture that
#: edits itself proves nothing. Every test copies it into ``tmp_path``
#: first and migrates the copy.
REAL_FIXTURE = (
    Path(__file__).parent / "fixtures" / "nanosyned_real_v3_library.db"
)

#: The real fixture's row count: the ten golden digest-freeze records.
REAL_ROW_COUNT = 10


def _program_record(seed: int) -> bytes:
    """A 350-byte stand-in record, deterministic for ``seed``.

    nanosyned's program record is 350 bytes and the store reads the
    column as an opaque blob, so fixed bytes stand in for a real one.
    """
    return bytes((byte * seed + 13) % 256 for byte in range(350))


def _digest(label: str) -> str:
    """A 64-hex stand-in for one of the legacy store's digests.

    The digests are opaque strings to the store, and only the codec that
    produced them can recompute one, so the fixture carries SHA-256 values
    of fixed labels: the right shape and stable bytes, honestly stand-ins.
    """
    return hashlib.sha256(label.encode()).hexdigest()


#: nanosyned's v3 schema, copied from its ``nano/syxdb.py`` ``_SCHEMA``:
#: the shared columns with ``remap_digest`` appended, and its own index
#: names -- ``records_kind_remap`` where the shared schema has
#: ``records_kind_extra``, the only index name the two sides spell
#: differently.
_NANOSYNED_V3_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL DEFAULT 'program',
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
    remap_digest TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS records_kind_sound ON records (kind, sound_digest);
CREATE INDEX IF NOT EXISTS records_kind_remap ON records (kind, remap_digest);
CREATE INDEX IF NOT EXISTS records_name_key   ON records (kind, name_key);
CREATE INDEX IF NOT EXISTS records_rating     ON records (rating DESC);
CREATE INDEX IF NOT EXISTS records_active     ON records (active);
"""

_INSERT = (
    "INSERT INTO records (kind, record, name, name_key, sound_digest, "
    "full_digest, source_kind, source_path, source_slot, source_label, "
    "imported_at, favourite, rating, tags, note, active, remap_digest) "
    "VALUES (:kind, :record, :name, :name_key, :sound_digest, "
    ":full_digest, :source_kind, :source_path, :source_slot, "
    ":source_label, :imported_at, :favourite, :rating, :tags, :note, "
    ":active, :remap_digest)"
)

#: A few rows as nanosyned's insert path wrote them: one plain import, one
#: annotated capture, one soft-hidden row. Fixed stamps, so the built file
#: and the committed fixture are the same bytes recipe.
_ROWS: tuple[dict[str, object], ...] = (
    {
        "kind": "program",
        "record": _program_record(1),
        "name": "Init Saw",
        "sound_digest": _digest("sound:Init Saw"),
        "full_digest": _digest("full:Init Saw"),
        "source_kind": "file",
        "source_path": "/banks/factory.sqs",
        "source_slot": None,
        "source_label": "Bank A",
        "imported_at": 1730000000.0,
        "favourite": 0,
        "rating": 0,
        "tags": "",
        "note": "",
        "active": 1,
        "remap_digest": _digest("remap:Init Saw"),
    },
    {
        "kind": "program",
        "record": _program_record(2),
        "name": "Pad And Bell",
        "sound_digest": _digest("sound:Pad And Bell"),
        "full_digest": _digest("full:Pad And Bell"),
        "source_kind": "device",
        "source_path": "",
        "source_slot": 42,
        "source_label": "slot 42",
        "imported_at": 1730000100.0,
        "favourite": 1,
        "rating": 4,
        "tags": "bass pad",
        "note": "from the factory bank",
        "active": 1,
        "remap_digest": _digest("remap:Pad And Bell"),
    },
    {
        "kind": "program",
        "record": _program_record(3),
        "name": "Hidden Copy",
        "sound_digest": _digest("sound:Hidden Copy"),
        "full_digest": _digest("full:Hidden Copy"),
        "source_kind": "device",
        "source_path": "",
        "source_slot": 7,
        "source_label": "slot 7",
        "imported_at": 1730000200.0,
        "favourite": 0,
        "rating": 1,
        "tags": "",
        "note": "soft-hidden in the old app",
        "active": 0,
        "remap_digest": _digest("remap:Hidden Copy"),
    },
)


def _build_v3_store(path: Path, *, with_remap: bool = True) -> None:
    """Write a file in nanosyned's v3 shape, WAL mode and all.

    nanosyned's store runs WAL on every open, so its files carry the mode
    in their header; a test that compares bytes needs the file already in
    the mode an open would set, or the open itself is the difference.

    ``with_remap=False`` writes the shape a *foreign* v3 file would have
    -- no ``remap_digest`` column -- which the fence must refuse.
    """
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(_NANOSYNED_V3_SCHEMA)
        for row in _ROWS:
            bound = {**row, "name_key": str(row["name"]).lower()}
            con.execute(_INSERT, bound)
        if not with_remap:
            # The marker column is what says "nanosyned's"; a file without
            # it is somebody else's v3 and is refused, not migrated. The
            # index goes first: DROP COLUMN refuses a column an index
            # still names.
            con.execute("DROP INDEX IF EXISTS records_kind_remap")
            con.execute("ALTER TABLE records DROP COLUMN remap_digest")
        con.execute(f"PRAGMA user_version = {NANOSYNED_SCHEMA_VERSION}")
        con.commit()
    finally:
        con.close()


@pytest.fixture(params=["built", "committed"])
def v3_store(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """A nanosyned-v3 store, built here or the committed fixture.

    Two sources for the same shape: one built in the test process, one
    committed as bytes, so the migration holds for a file the test never
    had a hand in writing.
    """
    path = tmp_path / f"{request.param}.db"
    if request.param == "committed":
        shutil.copyfile(FIXTURE, path)
    else:
        _build_v3_store(path)
    return path


@contextlib.contextmanager
def _raw(path: Path) -> Iterator[sqlite3.Connection]:
    """A plain connection, for reading what the fence did or left alone."""
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


@contextlib.contextmanager
def _read_only(path: Path) -> Iterator[sqlite3.Connection]:
    """A read-only connection, for reading a fixture without writing it.

    ``mode=ro`` alone can still let SQLite create the WAL/SHM pair beside
    the file it opened; ``immutable=1`` closes even that door, and is the
    spelling the fixture dumper's own summary reads through -- a reader
    that dirties its input would break the never-open-read-write promise
    the real fixture's value rests on.
    """
    con = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True
    )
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


def test_opening_a_v3_store_migrates_it_to_the_shared_schema(
    v3_store: Path,
) -> None:
    with SyxLibrary(str(v3_store)) as library:
        assert _version_of(v3_store) == SCHEMA_VERSION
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
        assert "remap_digest" not in columns
        assert "extra_digest" in columns


def test_migrated_rows_read_back_with_the_extra_digest(
    v3_store: Path,
) -> None:
    with SyxLibrary(str(v3_store)) as library:
        visible = library.list_records()
        assert [row.name for row in visible] == ["Init Saw", "Pad And Bell"]
        assert len(visible) == 2  # the soft-hidden row stays out of lists

        first = library.get(1)
        assert isinstance(first, SyxRecord)
        assert first.kind == "program"
        assert first.record == _program_record(1)
        assert first.sound_digest == _digest("sound:Init Saw")
        assert first.full_digest == _digest("full:Init Saw")
        assert first.extra_digest == _digest("remap:Init Saw")
        assert first.name_key == "init saw"

        annotated = library.get(2)
        assert annotated.extra_digest == _digest("remap:Pad And Bell")
        assert annotated.favourite is True
        assert annotated.rating == 4
        assert annotated.source_slot == 42
        assert annotated.tags == "bass pad"

        hidden = library.get(3)
        assert hidden.active is False
        assert hidden.extra_digest == _digest("remap:Hidden Copy")


def test_migration_carries_the_digests_unchanged(v3_store: Path) -> None:
    with _raw(v3_store) as con:
        before = {
            int(row["id"]): (
                str(row["sound_digest"]),
                str(row["full_digest"]),
                str(row["remap_digest"]),
            )
            for row in con.execute(
                "SELECT id, sound_digest, full_digest, remap_digest "
                "FROM records"
            )
        }
    with SyxLibrary(str(v3_store)) as library:
        for record_id, (sound, full, remap) in before.items():
            row = library.get(record_id)
            assert row.sound_digest == sound
            assert row.full_digest == full
            # The rename moves the column, never the value.
            assert row.extra_digest == remap


def test_reopening_a_migrated_store_is_a_normal_open(v3_store: Path) -> None:
    with SyxLibrary(str(v3_store)):
        pass
    with SyxLibrary(str(v3_store)) as library:
        assert len(library.list_records()) == 2
        assert _version_of(v3_store) == SCHEMA_VERSION


# --- the real legacy file -------------------------------------------------


@pytest.fixture
def real_v3_store(tmp_path: Path) -> Path:
    """The real legacy file, copied into ``tmp_path`` for one test.

    The committed file is only ever read; a store open migrates in place,
    and the migration is what the copy exists to receive.
    """
    path = tmp_path / "real.db"
    shutil.copyfile(REAL_FIXTURE, path)
    return path


def test_a_real_legacy_store_migrates_to_the_shared_schema(
    real_v3_store: Path,
) -> None:
    """The file the legacy code wrote migrates like the hand-built one.

    Shape is the easy claim to test with stand-ins; this is the same
    assertion over the real bytes, where an unexpected column, index or
    version would only ever show up. The legacy file carries its own
    index names and the ``remap_digest`` column; after one open they are
    the shared ones and the version is the shared stamp.
    """
    with SyxLibrary(str(real_v3_store)) as library:
        assert _version_of(real_v3_store) == SCHEMA_VERSION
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
        assert "remap_digest" not in columns
        assert "extra_digest" in columns


def test_a_real_legacy_store_carries_its_digests_unchanged(
    real_v3_store: Path,
) -> None:
    """Every digest the real file shipped survives the rename, value for value.

    The digests are read with a plain read-only connection *before* the
    migration touches the copy, then compared through the store: the
    same ``sound_digest`` and ``full_digest`` under their own names, and
    the same ``remap_digest`` value living under ``extra_digest``. A
    migration that recomputed anything would need the instrument's
    codec, which it does not have -- so the only honest outcome is
    equality, and anything else is a bug this test exists to catch.
    """
    with _read_only(real_v3_store) as con:
        before = {
            int(row["id"]): (
                str(row["sound_digest"]),
                str(row["full_digest"]),
                str(row["remap_digest"]),
            )
            for row in con.execute(
                "SELECT id, sound_digest, full_digest, remap_digest "
                "FROM records"
            )
        }
    assert len(before) == REAL_ROW_COUNT
    with SyxLibrary(str(real_v3_store)) as library:
        for record_id, (sound, full, remap) in before.items():
            row = library.get(record_id)
            assert row.sound_digest == sound
            assert row.full_digest == full
            # The rename moves the column, never the value.
            assert row.extra_digest == remap


def test_the_real_legacy_rows_read_back_as_records(
    real_v3_store: Path,
) -> None:
    """The migrated file is a store of records, not just a renamed table.

    Ten rows went in through the legacy insert path; ten come back as
    :class:`SyxRecord` s of the program kind, none soft-hidden -- the
    dumper annotated rows but hid none. Names, provenance and
    annotations are read back from the real columns, so a rename that
    quietly dropped or garbled a field fails here too.
    """
    with SyxLibrary(str(real_v3_store)) as library:
        rows = library.list_records(inactive=True)
        assert len(rows) == REAL_ROW_COUNT
        assert all(isinstance(row, SyxRecord) for row in rows)
        assert all(row.kind == "program" for row in rows)
        visible = library.list_records()
        assert len(visible) == REAL_ROW_COUNT
        first = library.get(1)
        assert first.name == "Kilo Drift"
        assert first.source_label == "plain"
        assert first.source_kind == "syx"
        assert first.favourite is True
        assert first.rating == 3


def test_a_migrated_real_store_reopens_as_a_normal_open(
    real_v3_store: Path,
) -> None:
    """Idempotence, on bytes no test built: the migrated file reopens.

    The first open stamps the shared version over a file the legacy code
    wrote; the second must treat it as what it now is -- a shared file,
    reopened, not refused and not migrated again. Proven on the real
    fixture because a hand-built file cannot rule out a leftover the
    legacy writer put in its header.
    """
    with SyxLibrary(str(real_v3_store)):
        pass
    with SyxLibrary(str(real_v3_store)) as library:
        assert len(library.list_records(inactive=True)) == REAL_ROW_COUNT
        assert _version_of(real_v3_store) == SCHEMA_VERSION


def test_a_failed_migration_leaves_the_file_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "built.db"
    _build_v3_store(path)
    before = path.read_bytes()

    original = syxdb._LockedConnection.execute

    def crash_on_the_stamp(
        self: syxdb._LockedConnection,
        sql: str,
        parameters: Sequence[object] = (),
    ) -> syxdb._Result:
        # Crash exactly between the rebuilt index and the version stamp:
        # the rename has already run inside the open transaction, and the
        # failure is the kind a crash or a full disk produces mid-flight.
        if sql.startswith("PRAGMA user_version ="):
            raise RuntimeError("boom: crash before the version stamp")
        return original(self, sql, parameters)

    monkeypatch.setattr(syxdb._LockedConnection, "execute", crash_on_the_stamp)
    with pytest.raises(RuntimeError, match="boom"):
        SyxLibrary(str(path))

    assert _version_of(path) == NANOSYNED_SCHEMA_VERSION
    with _raw(path) as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(records)")}
    assert "remap_digest" in columns
    assert "extra_digest" not in columns
    assert path.read_bytes() == before


def test_a_foreign_v3_file_without_the_marker_is_refused(
    tmp_path: Path,
) -> None:
    path = tmp_path / "foreign.db"
    _build_v3_store(path, with_remap=False)
    with _raw(path) as con:
        count = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        columns = {row[1] for row in con.execute("PRAGMA table_info(records)")}
    with pytest.raises(RuntimeError, match="newer"):
        SyxLibrary(str(path))
    # Refused before any DDL: the file is exactly as it was read.
    assert _version_of(path) == NANOSYNED_SCHEMA_VERSION
    with _raw(path) as con:
        kept = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        after = {row[1] for row in con.execute("PRAGMA table_info(records)")}
    assert kept == count
    assert after == columns


def test_nanosyneds_intermediate_v2_is_still_refused(tmp_path: Path) -> None:
    """nanosyned's schema 2 carried remap_digest and older digests.

    Its v2 releases computed the digest columns before routing left the
    sound mask, and only the instrument codec can recompute them, which a
    migration has none of. Renaming the shape would carry the old values
    under the new name, so the file is refused, not migrated.
    """
    path = tmp_path / "v2.db"
    _build_v3_store(path)
    with _raw(path) as con:
        con.execute("PRAGMA user_version = 2")
        con.commit()
    with pytest.raises(RuntimeError, match="newer"):
        SyxLibrary(str(path))
    assert _version_of(path) == 2


def test_a_newer_user_version_is_still_refused(v3_store: Path) -> None:
    with _raw(v3_store) as con:
        con.execute("PRAGMA user_version = 99")
        con.commit()
    with pytest.raises(RuntimeError, match="newer"):
        SyxLibrary(str(v3_store))
    assert _version_of(v3_store) == 99


def test_a_v1_file_without_the_shared_marker_is_refused(
    tmp_path: Path,
) -> None:
    """nanosyned's schema 1 wrote no extra digest column at all.

    Its digests are as stale as a v2 file's, and there is no column to
    rename, so this shape waits behind the same refusal as any other
    unknown predecessor.
    """
    path = tmp_path / "v1.db"
    with _raw(path) as con:
        con.execute(
            "CREATE TABLE records (id INTEGER PRIMARY KEY, record BLOB)"
        )
        con.execute("PRAGMA user_version = 1")
        con.commit()
    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(path))
    assert _version_of(path) == 1


def test_a_versionless_remap_shaped_file_is_refused_untouched(
    tmp_path: Path,
) -> None:
    """nanosyned's shape with the stamp missing: refused, not half-written.

    The shape marker is what recognises the file, and the version number
    picks the migration -- so a file carrying ``remap_digest`` at
    ``user_version`` 0 is nanosyned's shape at a numbering the migration
    does not know. It must get the refusal, not the fresh-file script:
    that script would die on the ``extra_digest`` the columns never
    had, with whatever it managed first already committed. The file
    comes out byte for byte as it went in.
    """
    path = tmp_path / "v0-remap.db"
    _build_v3_store(path)
    with _raw(path) as con:
        con.execute("PRAGMA user_version = 0")
        con.commit()
        count = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        columns = {row[1] for row in con.execute("PRAGMA table_info(records)")}
        indexes = {row[1] for row in con.execute("PRAGMA index_list(records)")}
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="user_version 0") as exc:
        SyxLibrary(str(path))
    message = str(exc.value)
    assert str(path) in message
    assert str(SCHEMA_VERSION) in message
    assert str(NANOSYNED_SCHEMA_VERSION) in message

    assert path.read_bytes() == before
    assert _version_of(path) == 0
    with _raw(path) as con:
        kept = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        after_columns = {
            row[1] for row in con.execute("PRAGMA table_info(records)")
        }
        after_indexes = {
            row[1] for row in con.execute("PRAGMA index_list(records)")
        }
    assert kept == count
    assert after_columns == columns
    assert after_indexes == indexes


def test_a_versionless_remap_file_is_refused_before_any_ddl(
    tmp_path: Path,
) -> None:
    """The refusal lands before the script's first statement, not after.

    A file missing one index the shared script rebuilds is the case
    that proves the ordering: the old behaviour ran the script anyway,
    and ``records_kind_sound`` went onto the foreign file in autocommit
    before ``records_kind_extra`` failed on the column that is not
    there. Byte comparison over *this* shape is what pins the fence's
    no-write promise -- over the complete shape every statement before
    the failure is a no-op, and the test would pass either way.
    """
    path = tmp_path / "v0-remap-partial.db"
    _build_v3_store(path)
    with _raw(path) as con:
        con.execute("DROP INDEX records_kind_sound")
        con.execute("PRAGMA user_version = 0")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="user_version 0"):
        SyxLibrary(str(path))

    assert path.read_bytes() == before
    with _raw(path) as con:
        indexes = {row[1] for row in con.execute("PRAGMA index_list(records)")}
    assert "records_kind_sound" not in indexes


def test_reopening_a_plain_store_is_a_normal_open(tmp_path: Path) -> None:
    """A file this build wrote reopens: the fence reads its own marker.

    The fence used to refuse every nonzero ``user_version``, including
    the one it had just stamped; the marker column, not the number
    alone, is what says a shared file is a shared file.
    """
    path = tmp_path / "plain.db"
    with SyxLibrary(str(path)) as library:
        library._db.execute(
            "INSERT INTO records (kind, record) VALUES (?, ?)",
            ("patch", b"abcd"),
        )
        library._db.commit()
    with SyxLibrary(str(path)) as again:
        assert len(again.list_records()) == 1
