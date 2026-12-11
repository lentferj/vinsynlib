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

"""nanosyned's v1 file, adopted with a codec that repairs its stale keys.

The adopters' v1 shape and nanosyned's v1 shape are the same 17 columns:
``kind`` defaulting to ``'program'``, no ``remap_digest``, no
``extra_digest``. The fence reads shape, so it cannot tell a valid
adopter file from a nanosyned one whose ``sound_digest`` was hashed
before routing bits joined the sound mask. Opening with the codec is
what resolves it: the migration recomputes every digest through that
codec in the same transaction that adds the column, which is the
identity for a file whose own codec agrees and the repair for a stale
one. Opening without a codec keeps the shape-only adoption and trusts
the stored strings, which is the documented limit of a codec-less open.

The stand-in records are 350 bytes, nanosyned's program width, with the
name at the front and a routing block near the end. ``StaleCodec``
clears the name only -- the pre-routing fingerprint -- and ``RealCodec``
clears the name and the routing block, so a digest written by the first
can never be found by the second.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from vinsynlib.syxdb import (
    SCHEMA_VERSION,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    full_digest,
    sound_digest,
)

#: The legacy store's schema number, which is also this build's first.
LEGACY_SCHEMA_VERSION = 1

#: nanosyned's program record width; the store reads the blob opaquely.
RECORD_BYTES = 350

#: Where the stand-in record spells its name, and how wide that field is.
NAME_OFFSET = 0
NAME_BYTES = 16

#: The routing block the stale mask left in the fingerprint and the real
#: mask clears. Its bytes are non-zero, so the two keys cannot coincide.
ROUTING_OFFSET = 300
ROUTING_BYTES = 8

#: nanosyned's v1 schema: the shared 17 columns, ``kind`` defaulting to
#: ``'program'``, and neither digest marker column. The index names are
#: the four nanosyned already shared with the module.
_LEGACY_V1_SCHEMA = """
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
    active       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS records_kind_sound ON records (kind, sound_digest);
CREATE INDEX IF NOT EXISTS records_name_key   ON records (kind, name_key);
CREATE INDEX IF NOT EXISTS records_rating     ON records (rating DESC);
CREATE INDEX IF NOT EXISTS records_active     ON records (active);
"""

_INSERT = (
    "INSERT INTO records (kind, record, name, name_key, sound_digest, "
    "full_digest, source_kind, source_path, source_slot, source_label, "
    "imported_at, favourite, rating, tags, note, active) "
    "VALUES (:kind, :record, :name, :name_key, :sound_digest, "
    ":full_digest, :source_kind, :source_path, :source_slot, "
    ":source_label, :imported_at, :favourite, :rating, :tags, :note, "
    ":active)"
)


class StaleCodec(RecordCodec):
    """The pre-routing fingerprint: the name is the only masked region.

    This is the mask nanosyned's v1 store hashed with, before routing
    bits moved into the sound mask. Its digest over a record is therefore
    not the one a routing-aware codec computes over the same bytes.
    """

    kinds = {
        "program": KindSpec(
            name="program",
            record_bytes=RECORD_BYTES,
            help="one nanosyned program record",
        )
    }

    def name(self, record: bytes, kind: str) -> str:
        return "".join(
            chr(byte) if 32 <= byte <= 126 else " "
            for byte in record[NAME_OFFSET : NAME_OFFSET + NAME_BYTES]
        ).rstrip()

    def sound_mask(self, kind: str) -> Mask:
        return Mask((NAME_OFFSET * 8, NAME_BYTES * 8))


class RealCodec(StaleCodec):
    """The routing-aware fingerprint: the name *and* the routing block.

    Strictly wider than :class:`StaleCodec`, so every digest it computes
    differs from the stale one while the two masks still agree about the
    name -- which is what makes a rename invisible to both.
    """

    def sound_mask(self, kind: str) -> Mask:
        return Mask(
            (NAME_OFFSET * 8, NAME_BYTES * 8),
            (ROUTING_OFFSET * 8, ROUTING_BYTES * 8),
        )


def _program_record(seed: int, name: str) -> bytes:
    """A 350-byte stand-in program, deterministic for ``seed`` and ``name``.

    The name is written into the field both masks clear, and the routing
    block is left with whatever the seed produces -- deliberately not
    zero, so a stale key and a real key cannot coincide by accident.
    """
    data = bytearray((byte * seed + 17) % 256 for byte in range(RECORD_BYTES))
    field = name.encode("ascii").ljust(NAME_BYTES, b" ")
    data[NAME_OFFSET : NAME_OFFSET + NAME_BYTES] = field
    return bytes(data)


#: The first two rows differ only in the name -- a renamed copy, so a
#: routing-aware lookup must call them a full duplicate. The third is
#: another sound entirely.
_INIT = _program_record(2, "Init Saw")
_INIT_COPY = _program_record(2, "Init Saw Copy")
_DEEP = _program_record(5, "Deep Pad")

_ROWS: tuple[tuple[str, bytes, str], ...] = (
    ("program", _INIT, "Init Saw"),
    ("program", _INIT_COPY, "Init Saw Copy"),
    ("program", _DEEP, "Deep Pad"),
)


def _build_v1_store(path: Path) -> None:
    """Write a file in nanosyned's v1 shape, WAL mode and all.

    The digests are the *stale* ones: :func:`sound_digest` is asked with
    :class:`StaleCodec`, the mask the v1 store used before routing left
    it. That is exactly the state a real nanosyned v1 file arrives in.
    """
    stale = StaleCodec()
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(_LEGACY_V1_SCHEMA)
        for offset, (kind, record, name) in enumerate(_ROWS):
            con.execute(
                _INSERT,
                {
                    "kind": kind,
                    "record": record,
                    "name": name,
                    "name_key": name.lower(),
                    "sound_digest": sound_digest(record, kind, stale),
                    "full_digest": full_digest(record),
                    "source_kind": "file",
                    "source_path": "/banks/nanosyned-v1.syx",
                    "source_slot": None,
                    "source_label": "legacy v1",
                    "imported_at": 1732000000.0 + offset,
                    "favourite": 0,
                    "rating": offset,
                    "tags": "",
                    "note": "",
                    "active": 1,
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


def _stale_digests(path: Path) -> dict[int, tuple[str, str]]:
    """The sound and full keys the legacy file carries, keyed by id."""
    with _raw(path) as con:
        return {
            int(row["id"]): (
                str(row["sound_digest"]),
                str(row["full_digest"]),
            )
            for row in con.execute(
                "SELECT id, sound_digest, full_digest FROM records"
            )
        }


def test_a_stale_v1_file_opened_with_the_codec_repairs_its_digests(
    tmp_path: Path,
) -> None:
    """The codec's mask replaces the stale one on every row.

    The file arrives with pre-routing keys; after the open, every stored
    ``sound_digest`` is what :class:`RealCodec` computes over the same
    record, and the full key -- mask-free -- was already correct. The
    renamed copy is then findable, which is the corruption the fix
    removes: before the recompute the routing-aware lookup matched
    nothing at all.
    """
    path = tmp_path / "nanosyned-v1.db"
    _build_v1_store(path)
    before = _stale_digests(path)

    codec = RealCodec()
    with SyxLibrary(str(path), codec=codec) as library:
        assert _version_of(path) == SCHEMA_VERSION
        assert "extra_digest" in _columns_of(path)
        for record_id, (kind, record, _name) in enumerate(_ROWS, start=1):
            row = library.get(record_id)
            assert row.sound_digest == sound_digest(record, kind, codec)
            assert row.sound_digest != before[record_id][0]
            assert row.full_digest == full_digest(record)
            assert row.extra_digest == ""

        matches = library.find_matches(_INIT_COPY)
        assert [match.row.id for match in matches] == [1, 2]
        assert {match.tier for match in matches} == {"full"}
        assert matches[0].names_differ is True


def test_a_codec_less_open_adopts_the_shape_and_trusts_the_stale_keys(
    tmp_path: Path,
) -> None:
    """No codec, no recompute: the stored strings survive, documented.

    A codec-less open cannot tell a stale nanosyned file from a valid
    adopter file, so it does not pretend to repair one. It adds the
    column, stamps the version and leaves the keys as it found them --
    which is the limit the docstring states, and why the repair is to
    open the file once with the codec.
    """
    path = tmp_path / "trusted.db"
    _build_v1_store(path)
    before = _stale_digests(path)

    with SyxLibrary(str(path)) as library:
        assert _version_of(path) == SCHEMA_VERSION
        assert "extra_digest" in _columns_of(path)
        for record_id, (sound, full) in before.items():
            row = library.get(record_id)
            assert row.sound_digest == sound
            assert row.full_digest == full
            assert row.extra_digest == ""


def test_a_kind_the_codec_does_not_declare_refuses_the_file_untouched(
    tmp_path: Path,
) -> None:
    """The kind guard runs before any DDL, so a refusal writes nothing.

    A row the codec does not declare has no mask to recompute with, and
    adopting it would leave the very stale key this branch prevents. The
    refusal names the kind and the row id, and the file is byte for byte
    what it was before the open: no column, no index, no new stamp.
    """
    path = tmp_path / "unknown-kind.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute("UPDATE records SET kind = 'bank' WHERE id = 2")
        con.commit()
    before = path.read_bytes()

    with pytest.raises(RuntimeError, match="'bank'") as exc:
        SyxLibrary(str(path), codec=RealCodec())
    assert "record 2 of kind 'bank'" in str(exc.value)

    assert path.read_bytes() == before
    assert _version_of(path) == LEGACY_SCHEMA_VERSION
    assert "extra_digest" not in _columns_of(path)


def test_a_v1_file_that_already_has_the_extra_column_is_a_shared_file(
    tmp_path: Path,
) -> None:
    """The marker column wins the branch, so the adopter path never runs.

    A file stamped 1 that already carries ``extra_digest`` is read as
    this build's own, not as an adopter's: the fresh-schema script
    repairs its indexes and the version stamp, and the rows -- stale
    keys included -- are left alone. Ordering the marker check first is
    what keeps a shared file from being recomputed a second time.
    """
    path = tmp_path / "already-shared.db"
    _build_v1_store(path)
    with _raw(path) as con:
        con.execute(
            "ALTER TABLE records "
            "ADD COLUMN extra_digest TEXT NOT NULL DEFAULT ''"
        )
        con.commit()
    before = _stale_digests(path)

    with SyxLibrary(str(path), codec=RealCodec()) as library:
        assert _version_of(path) == SCHEMA_VERSION
        for record_id, (sound, full) in before.items():
            row = library.get(record_id)
            assert row.sound_digest == sound
            assert row.full_digest == full
            assert row.extra_digest == ""


def test_codecless_then_codec_repairs(tmp_path: Path) -> None:
    """A codec-less migration followed by a codec open repairs the digests."""
    path = tmp_path / "repair.db"
    _build_v1_store(path)
    before = _stale_digests(path)

    with SyxLibrary(str(path)):
        pass

    codec = RealCodec()
    with SyxLibrary(str(path), codec=codec) as library:
        assert _version_of(path) == SCHEMA_VERSION
        for record_id, (kind, record, _name) in enumerate(_ROWS, start=1):
            row = library.get(record_id)
            assert row.sound_digest == sound_digest(record, kind, codec)
            assert row.sound_digest != before[record_id][0]
            assert row.full_digest == full_digest(record)
        matches = library.find_matches(_INIT_COPY)
        assert [match.row.id for match in matches] == [1, 2]

    with _raw(path) as con:
        marker = con.execute(
            "SELECT COUNT(*) FROM library_meta "
            "WHERE key = 'digest_repair_pending'"
        ).fetchone()[0]
        assert marker == 0


def test_codecless_reopen_pending(tmp_path: Path) -> None:
    """A second codec-less open leaves the pending marker and stale keys."""
    path = tmp_path / "pending.db"
    _build_v1_store(path)
    before = _stale_digests(path)

    with SyxLibrary(str(path)):
        pass
    with SyxLibrary(str(path)):
        pass

    after = _stale_digests(path)
    assert after == before

    with _raw(path) as con:
        marker = con.execute(
            "SELECT COUNT(*) FROM library_meta "
            "WHERE key = 'digest_repair_pending'"
        ).fetchone()[0]
        assert marker == 1


def test_codec_migration_no_marker(tmp_path: Path) -> None:
    """A migration performed with a codec carries no pending marker."""
    path = tmp_path / "clean.db"
    _build_v1_store(path)

    codec = RealCodec()
    with SyxLibrary(str(path), codec=codec):
        pass

    with _raw(path) as con:
        marker = con.execute(
            "SELECT COUNT(*) FROM library_meta "
            "WHERE key = 'digest_repair_pending'"
        ).fetchone()[0]
        assert marker == 0

    with _raw(path) as con:
        before = [
            str(row["sound_digest"])
            for row in con.execute(
                "SELECT sound_digest FROM records ORDER BY id"
            )
        ]

    with SyxLibrary(str(path), codec=codec):
        pass

    with _raw(path) as con:
        after = [
            str(row["sound_digest"])
            for row in con.execute(
                "SELECT sound_digest FROM records ORDER BY id"
            )
        ]
    assert after == before


def test_pending_unknown_kind_refused(tmp_path: Path) -> None:
    """A pending file opened with a codec lacking a row's kind refuses."""
    path = tmp_path / "unknown-pending.db"
    _build_v1_store(path)

    with SyxLibrary(str(path)):
        pass

    with _raw(path) as con:
        con.execute("UPDATE records SET kind = 'bank' WHERE id = 2")
        con.commit()

    with _raw(path) as con:
        before_digests = [
            str(row["sound_digest"])
            for row in con.execute(
                "SELECT sound_digest FROM records ORDER BY id"
            )
        ]

    with pytest.raises(RuntimeError, match="'bank'"):
        SyxLibrary(str(path), codec=RealCodec())

    with _raw(path) as con:
        after_digests = [
            str(row["sound_digest"])
            for row in con.execute(
                "SELECT sound_digest FROM records ORDER BY id"
            )
        ]
    assert after_digests == before_digests
