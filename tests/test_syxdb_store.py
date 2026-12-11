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

"""The SQLite substrate: the file, the version fence and the shared lock."""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import SCHEMA_VERSION, SyxLibrary, SyxRecord, _to_record


def _set_user_version(path: Path, version: int) -> None:
    """Stamp a raw database header, as an older build would have."""
    con = sqlite3.connect(path)
    try:
        # The version is an int from this test, not user-supplied SQL; PRAGMA
        # values cannot be bound as parameters.
        con.execute(f"PRAGMA user_version = {version}")
        con.commit()
    finally:
        con.close()


def _count(library: SyxLibrary) -> int:
    row = library._db.execute("SELECT COUNT(*) FROM records").fetchone()
    return int(row[0]) if row is not None else -1


def test_opening_a_new_file_creates_it_and_its_parents(tmp_path: Path) -> None:
    db = tmp_path / "nested" / "deeper" / "sysex-library.db"
    with SyxLibrary(str(db)) as library:
        assert db.exists()
        assert not library._closed


def test_memory_store_creates_no_directories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(":memory: must not create directories")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "makedirs", refuse)
    with SyxLibrary(":memory:") as library:
        library._db.execute("CREATE TABLE probe (x INTEGER)")
    assert list(tmp_path.iterdir()) == []


def test_fresh_db_is_stamped_with_the_current_version(tmp_path: Path) -> None:
    db = tmp_path / "stamped.db"
    with SyxLibrary(str(db)) as library:
        row = library._db.execute("PRAGMA user_version").fetchone()
        assert row is not None
        assert int(row[0]) == SCHEMA_VERSION


def test_schema_has_the_shared_columns_and_indexes(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "schema.db")) as library:
        columns = [
            row["name"]
            for row in library._db.execute("PRAGMA table_info(records)")
        ]
        assert columns == [
            "id",
            "kind",
            "record",
            "name",
            "name_key",
            "sound_digest",
            "extra_digest",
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
        ]
        indexes = {
            row["name"]
            for row in library._db.execute("PRAGMA index_list(records)")
        }
        assert indexes == {
            "records_kind_sound",
            "records_kind_extra",
            "records_name_key",
            "records_rating",
            "records_active",
        }


def test_newer_schema_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "newer.db"
    with SyxLibrary(str(db)):
        pass
    _set_user_version(db, SCHEMA_VERSION + 1)
    with pytest.raises(RuntimeError, match="newer") as exc:
        SyxLibrary(str(db))
    message = str(exc.value)
    assert str(db) in message
    assert str(SCHEMA_VERSION) in message
    assert str(SCHEMA_VERSION + 1) in message


def test_older_nonzero_schema_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db = tmp_path / "older.db"
    # Version 1 has no positive predecessor, so simulate an older file by
    # raising the version this build claims to understand.
    _set_user_version(db, SCHEMA_VERSION)
    monkeypatch.setattr(syxdb, "SCHEMA_VERSION", SCHEMA_VERSION + 1)
    with pytest.raises(NotImplementedError, match="older"):
        SyxLibrary(str(db))


def test_transaction_commits_and_rolls_back(tmp_path: Path) -> None:
    library = SyxLibrary(str(tmp_path / "tx.db"))
    try:
        with library.transaction():
            library._db.execute(
                "INSERT INTO records (kind, record) VALUES (?, ?)",
                ("patch", b"abcd"),
            )
        assert _count(library) == 1

        with (
            pytest.raises(RuntimeError, match="boom"),
            library.transaction(),
        ):
            library._db.execute(
                "INSERT INTO records (kind, record) VALUES (?, ?)",
                ("patch", b"wxyz"),
            )
            raise RuntimeError("boom")
        assert _count(library) == 1
    finally:
        library.close()


def test_result_exposes_fetched_rows_and_rowcount(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "result.db")) as library:
        library._db.execute(
            "INSERT INTO records (kind, record) VALUES (?, ?)",
            ("patch", b"abcd"),
        )
        updated = library._db.execute("UPDATE records SET rating = 3")
        assert updated.rowcount == 1
        assert updated.fetchone() is None
        assert updated.fetchall() == []
        assert list(updated) == []

        rows = library._db.execute("SELECT id, rating FROM records")
        fetched = rows.fetchone()
        assert fetched is not None
        assert fetched["rating"] == 3
        assert [row["id"] for row in rows.fetchall()] == [1]


def test_close_is_idempotent(tmp_path: Path) -> None:
    library = SyxLibrary(str(tmp_path / "closed.db"))
    library.close()
    library.close()
    with pytest.raises(sqlite3.ProgrammingError):
        library._db.execute("SELECT 1")


def test_context_manager_closes_the_store(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "ctx.db")) as library:
        assert not library._closed
    assert library._closed
    with pytest.raises(sqlite3.ProgrammingError):
        library._db.execute("SELECT 1")


def test_connection_is_usable_from_a_second_thread(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "threads.db")) as library:
        library._db.execute(
            "INSERT INTO records (kind, record) VALUES (?, ?)",
            ("patch", b"abcd"),
        )
        library._db.commit()
        results: list[int] = []
        errors: list[BaseException] = []

        def query() -> None:
            try:
                row = library._db.execute(
                    "SELECT COUNT(*) FROM records"
                ).fetchone()
                results.append(int(row[0]) if row is not None else -1)
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=query)
        worker.start()
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert errors == []
        assert results == [1]


def test_row_converter_builds_a_frozen_record(tmp_path: Path) -> None:
    with SyxLibrary(str(tmp_path / "row.db")) as library:
        library._db.execute(
            "INSERT INTO records (kind, record, name, name_key, "
            "sound_digest, extra_digest, full_digest, favourite, rating, "
            "active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("patch", b"abcd", "Name", "name", "s", "e", "f", 1, 3, 0),
        )
        library._db.commit()
        row = library._db.execute("SELECT * FROM records").fetchone()
        assert row is not None
        assert _to_record(row) == SyxRecord(
            id=1,
            kind="patch",
            record=b"abcd",
            name="Name",
            name_key="name",
            sound_digest="s",
            extra_digest="e",
            full_digest="f",
            source_kind="",
            source_path="",
            source_slot=None,
            source_label="",
            imported_at=0.0,
            favourite=True,
            rating=3,
            tags="",
            note="",
            active=False,
        )
