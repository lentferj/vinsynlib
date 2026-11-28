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

"""Insert, retrieve, filter and count: the store's read/write contract."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    full_digest,
    sound_digest,
)

PATCH = b"AB\x01\x02\x07"
COMBI = b"CD\x00\x00\x01\x02\x07"


class FakeCodec(RecordCodec):
    """Two widths, a padded derived name and a declared extra mask.

    The derived names carry padding at *both* ends so the test can tell an
    ``rstrip`` from a full ``strip``: the instrument's leading centring must
    survive, while trailing padding goes.
    """

    kinds = {
        "patch": KindSpec("patch", 5, help="a five-byte patch"),
        "combi": KindSpec("combi", 7),
    }
    NAMES = {"patch": "  Patch  ", "combi": "  Combi  "}
    SOUND_MASKS = {"patch": Mask((0, 16)), "combi": Mask((0, 16))}
    EXTRA_MASKS = {"patch": Mask((32, 1)), "combi": Mask((16, 1))}

    def name(self, record: bytes, kind: str) -> str:
        return self.NAMES[kind]

    def sound_mask(self, kind: str) -> Mask:
        return self.SOUND_MASKS[kind]

    def extra_mask(self, kind: str) -> Mask | None:
        return self.EXTRA_MASKS[kind]


@pytest.fixture
def codec() -> FakeCodec:
    """The manufacturer's half, injected into each test store."""
    return FakeCodec()


@pytest.fixture
def library(codec: FakeCodec) -> Iterator[SyxLibrary]:
    """An in-memory store that never touches the user's library file."""
    with SyxLibrary(":memory:", codec=codec) as store:
        yield store


def _expected_extra(record: bytes, mask: Mask) -> str:
    """Hand-clear the sound and extra bits, independently of the module."""
    data = bytearray(record)
    for bit in sorted(set(Mask((0, 16)).bits()) | set(mask.bits())):
        data[bit >> 3] &= ~(1 << (bit & 7))
    return hashlib.sha256(bytes(data)).hexdigest()


def test_insert_round_trips_every_column_with_defaults(
    library: SyxLibrary, codec: FakeCodec
) -> None:
    record_id = library.insert_record(PATCH, kind="patch")
    row = library.get(record_id)
    assert row.id == record_id
    assert row.kind == "patch"
    assert row.record == PATCH
    assert row.name == "  Patch"
    assert row.name_key == "  patch"
    assert row.sound_digest == sound_digest(PATCH, "patch", codec)
    assert row.extra_digest == _expected_extra(
        PATCH, codec.EXTRA_MASKS["patch"]
    )
    assert row.full_digest == full_digest(PATCH)
    assert row.source_kind == ""
    assert row.source_path == ""
    assert row.source_slot is None
    assert row.source_label == ""
    assert row.imported_at > 0
    assert row.favourite is False
    assert row.rating == 0
    assert row.tags == ""
    assert row.note == ""
    assert row.active is True


def test_insert_stores_supplied_provenance_and_annotations(
    library: SyxLibrary,
) -> None:
    record_id = library.insert_record(
        COMBI,
        kind="combi",
        source_kind="syx",
        source_path="/banks/X5.syx",
        source_slot=42,
        source_label="Bank A",
        name="  Human Name  ",
        favourite=True,
        rating=5,
        tags="live, fx",
        note="keep the reverb",
    )
    row = library.get(record_id)
    assert row.kind == "combi"
    assert row.record == COMBI
    assert row.name == "Human Name"
    assert row.name_key == "human name"
    assert row.source_kind == "syx"
    assert row.source_path == "/banks/X5.syx"
    assert row.source_slot == 42
    assert row.source_label == "Bank A"
    assert row.favourite is True
    assert row.rating == 5
    assert row.tags == "live, fx"
    assert row.note == "keep the reverb"


def test_name_key_is_always_the_lowercase_of_the_stored_name(
    library: SyxLibrary,
) -> None:
    first = library.get(
        library.insert_record(PATCH, kind="patch", name="MiXeD Case")
    )
    second = library.get(library.insert_record(PATCH, kind="patch"))
    assert (first.name, first.name_key) == ("MiXeD Case", "mixed case")
    assert (second.name, second.name_key) == ("  Patch", "  patch")


def test_unknown_kind_names_the_kind(library: SyxLibrary) -> None:
    with pytest.raises(ValueError, match="bogus"):
        library.insert_record(PATCH, kind="bogus")


def test_wrong_size_names_expected_and_actual(library: SyxLibrary) -> None:
    with pytest.raises(ValueError) as exc:
        library.insert_record(b"ABCDEF", kind="patch")
    message = str(exc.value)
    assert "patch" in message
    assert "5" in message
    assert "6" in message


def test_rating_outside_zero_to_five_is_refused(library: SyxLibrary) -> None:
    for bad in (-1, 6):
        with pytest.raises(ValueError, match="rating"):
            library.insert_record(PATCH, kind="patch", rating=bad)
    assert library.count() == 0


def test_insert_without_a_codec_is_refused() -> None:
    with (
        SyxLibrary(":memory:") as store,
        pytest.raises(ValueError, match="codec"),
    ):
        store.insert_record(PATCH, kind="patch")


def test_get_missing_id_raises_keyerror(library: SyxLibrary) -> None:
    with pytest.raises(KeyError, match="99"):
        library.get(99)


def test_all_four_orders_are_total_and_distinct(
    library: SyxLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    imported = iter([300.0, 100.0, 200.0, 50.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(imported))
    library.insert_record(PATCH, kind="patch", name="Zed", rating=5)
    library.insert_record(PATCH, kind="patch", name="Alpha", rating=1)
    library.insert_record(PATCH, kind="patch", name="Beta", rating=5)
    library.insert_record(PATCH, kind="patch", name="Beta", rating=5)

    def ids(**filters: object) -> list[int]:
        return [row.id for row in library.list_records(**filters)]

    assert ids(order="id") == [1, 2, 3, 4]
    assert ids(order="name") == [2, 3, 4, 1]
    assert ids(order="rating") == [3, 4, 1, 2]
    assert ids(order="added") == [1, 3, 2, 4]


def test_unknown_order_is_refused(library: SyxLibrary) -> None:
    with pytest.raises(ValueError, match="shuffle"):
        library.list_records(order="shuffle")


def test_search_is_a_case_insensitive_substring_of_name_only(
    library: SyxLibrary,
) -> None:
    library.insert_record(
        PATCH,
        kind="patch",
        name="Alpha",
        rating=1,
        tags="secret-tag",
        note="hidden note",
    )
    library.insert_record(PATCH, kind="patch", name="BETA", rating=5)
    library.insert_record(PATCH, kind="patch", name="Gamma", rating=2)

    def ids(**filters: object) -> list[int]:
        return [row.id for row in library.list_records(**filters)]

    assert ids(search="alp") == [1]
    assert ids(search="ET") == [2]
    assert ids(search="a") == [1, 2, 3]
    assert ids(search="secret") == []
    assert ids(search="hidden") == []
    assert [row.id for row in library.search("a", rating_at_least=4)] == [2]
    assert [row.id for row in library.search("BE")] == [2]


def test_favourites_filter_is_tristate(library: SyxLibrary) -> None:
    library.insert_record(PATCH, kind="patch", favourite=True)
    library.insert_record(PATCH, kind="patch", favourite=False)
    library.insert_record(PATCH, kind="patch", favourite=False)

    def ids(**filters: object) -> list[int]:
        return [row.id for row in library.list_records(**filters)]

    assert ids() == [1, 2, 3]
    assert ids(favourites=None) == [1, 2, 3]
    assert ids(favourites=True) == [1]
    assert ids(favourites=False) == [2, 3]


def test_rating_equal_and_at_least_combine(library: SyxLibrary) -> None:
    for rating in (1, 3, 5):
        library.insert_record(PATCH, kind="patch", rating=rating)

    def ids(**filters: object) -> list[int]:
        return [row.id for row in library.list_records(**filters)]

    assert ids(rating_equal=3) == [2]
    assert ids(rating_at_least=3) == [2, 3]
    assert ids(rating_equal=3, rating_at_least=1) == [2]
    assert ids(rating_equal=3, rating_at_least=5) == []


def test_inactive_rows_are_hidden_but_gettable(library: SyxLibrary) -> None:
    hidden = library.insert_record(PATCH, kind="patch", name="Hidden")
    shown = library.insert_record(PATCH, kind="patch", name="Shown")
    library._db.execute(
        "UPDATE records SET active = 0 WHERE id = ?", (hidden,)
    )

    assert [row.id for row in library.list_records()] == [shown]
    assert [row.id for row in library.list_records(inactive=True)] == [
        hidden,
        shown,
    ]
    assert library.get(hidden).name == "Hidden"
    assert library.count() == 1
    assert library.count(inactive=True) == 2


def test_count_filters_by_kind(library: SyxLibrary) -> None:
    library.insert_record(PATCH, kind="patch")
    library.insert_record(PATCH, kind="patch")
    library.insert_record(COMBI, kind="combi")
    assert library.count() == 3
    assert library.count(kind="patch") == 2
    assert library.count(kind="combi") == 1
    assert library.count(kind="bogus") == 0
