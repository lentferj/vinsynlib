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

"""Annotations and display-only names.

Every setter is checked against the whole frozen row: one column changes and
the record, its digests, its name and its provenance do not. ``display_names``
is checked against the family's rule -- a suffix is a property of the rows
shown, never of the stored name.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest

from vinsynlib.syxdb import (
    MAX_RATING,
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxRecord,
)

PATCH = b"AB\x01\x02\x07"


class FakeCodec(RecordCodec):
    """One width and a name taken from the record's leading bytes."""

    kinds = {"patch": KindSpec("patch", 5)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def codec() -> FakeCodec:
    """The manufacturer's half, injected into each test store."""
    return FakeCodec()


@pytest.fixture
def library(codec: FakeCodec) -> Iterator[SyxLibrary]:
    """An in-memory store that never touches the user's library file."""
    with SyxLibrary(":memory:", codec=codec) as store:
        yield store


def _only_changed(
    library: SyxLibrary, record_id: int, before: SyxRecord, **changes: object
) -> None:
    """Assert one setter changed exactly the named fields of a stored row."""
    assert library.get(record_id) == replace(before, **changes)  # type: ignore[arg-type]


def _annotated_row(library: SyxLibrary) -> tuple[int, SyxRecord]:
    """A row with every provenance and annotation field populated."""
    record_id = library.insert_record(
        PATCH,
        kind="patch",
        name="Base",
        source_kind="syx",
        source_path="/banks/One.syx",
        source_slot=7,
        source_label="Bank A",
        favourite=False,
        rating=2,
        tags="old-tags",
        note="old note",
    )
    return record_id, library.get(record_id)


# --- setters -----------------------------------------------------------------


def test_set_favourite_changes_only_the_favourite_column(
    library: SyxLibrary,
) -> None:
    record_id, before = _annotated_row(library)
    library.set_favourite(record_id, True)
    _only_changed(library, record_id, before, favourite=True)
    library.set_favourite(record_id, False)
    _only_changed(library, record_id, before, favourite=False)


def test_set_rating_changes_only_the_rating_column(
    library: SyxLibrary,
) -> None:
    record_id, before = _annotated_row(library)
    library.set_rating(record_id, MAX_RATING)
    _only_changed(library, record_id, before, rating=MAX_RATING)


def test_set_tags_changes_only_the_tags_column(library: SyxLibrary) -> None:
    record_id, before = _annotated_row(library)
    library.set_tags(record_id, "new, tags")
    _only_changed(library, record_id, before, tags="new, tags")


def test_set_note_changes_only_the_note_column(library: SyxLibrary) -> None:
    record_id, before = _annotated_row(library)
    library.set_note(record_id, "a new note")
    _only_changed(library, record_id, before, note="a new note")


def test_set_active_changes_only_the_active_column(
    library: SyxLibrary,
) -> None:
    record_id, before = _annotated_row(library)
    library.set_active(record_id, False)
    _only_changed(library, record_id, before, active=False)
    library.set_active(record_id, True)
    _only_changed(library, record_id, before, active=True)


def test_toggle_favourite_round_trips_and_returns_the_new_state(
    library: SyxLibrary,
) -> None:
    record_id, before = _annotated_row(library)
    assert library.toggle_favourite(record_id) is True
    _only_changed(library, record_id, before, favourite=True)
    assert library.toggle_favourite(record_id) is False
    _only_changed(library, record_id, before, favourite=False)
    assert library.toggle_favourite(record_id) is True
    _only_changed(library, record_id, before, favourite=True)


def test_toggle_on_a_hidden_row_does_not_unhide_it(
    library: SyxLibrary,
) -> None:
    record_id = library.insert_record(PATCH, kind="patch", favourite=True)
    library.set_active(record_id, False)
    before = library.get(record_id)

    assert library.toggle_favourite(record_id) is False

    assert library.get(record_id) == replace(before, favourite=False)
    assert library.get(record_id).active is False
    assert library.list_records() == []
    assert [row.id for row in library.list_records(inactive=True)] == [
        record_id
    ]


def test_set_rating_accepts_the_bounds_and_refuses_beyond_them(
    library: SyxLibrary,
) -> None:
    record_id = library.insert_record(PATCH, kind="patch")
    assert MAX_RATING == 5

    library.set_rating(record_id, 0)
    assert library.get(record_id).rating == 0
    library.set_rating(record_id, MAX_RATING)
    assert library.get(record_id).rating == 5

    for bad in (-1, 6):
        with pytest.raises(ValueError, match="rating"):
            library.set_rating(record_id, bad)
    assert library.get(record_id).rating == 5


def test_every_setter_names_a_missing_id(library: SyxLibrary) -> None:
    with pytest.raises(KeyError, match="99"):
        library.set_favourite(99, True)
    with pytest.raises(KeyError, match="99"):
        library.toggle_favourite(99)
    with pytest.raises(KeyError, match="99"):
        library.set_rating(99, 3)
    with pytest.raises(KeyError, match="99"):
        library.set_tags(99, "tags")
    with pytest.raises(KeyError, match="99"):
        library.set_note(99, "note")
    with pytest.raises(KeyError, match="99"):
        library.set_active(99, False)


def test_invalid_rating_is_refused_before_the_row_is_touched(
    library: SyxLibrary,
) -> None:
    record_id, before = _annotated_row(library)
    with pytest.raises(ValueError, match="rating"):
        library.set_rating(record_id, -1)
    _only_changed(library, record_id, before)


def test_set_active_soft_hides_and_shows(library: SyxLibrary) -> None:
    shown = library.insert_record(PATCH, kind="patch", name="Shown")
    hidden = library.insert_record(PATCH, kind="patch", name="Hidden")
    library.set_active(hidden, False)

    assert [row.id for row in library.list_records()] == [shown]
    assert [row.id for row in library.list_records(inactive=True)] == [
        shown,
        hidden,
    ]
    assert library.get(hidden).active is False

    library.set_active(hidden, True)
    assert [row.id for row in library.list_records()] == [shown, hidden]


# --- display_names -----------------------------------------------------------


def test_unique_names_get_no_suffix(library: SyxLibrary) -> None:
    first = library.insert_record(PATCH, kind="patch", name="Alpha")
    second = library.insert_record(PATCH, kind="patch", name="Beta")
    rows = [library.get(first), library.get(second)]

    assert library.display_names(rows) == {first: "Alpha", second: "Beta"}


def test_duplicated_names_are_both_suffixed(library: SyxLibrary) -> None:
    first = library.insert_record(PATCH, kind="patch", name="Twin")
    second = library.insert_record(PATCH, kind="patch", name="Twin")
    rows = [library.get(first), library.get(second)]

    assert library.display_names(rows) == {
        first: "Twin #1",
        second: "Twin #2",
    }


def test_a_third_distinct_row_does_not_break_the_ranks(
    library: SyxLibrary,
) -> None:
    first = library.insert_record(PATCH, kind="patch", name="Twin")
    other = library.insert_record(PATCH, kind="patch", name="Other")
    second = library.insert_record(PATCH, kind="patch", name="Twin")
    rows = [library.get(rid) for rid in (first, other, second)]

    assert library.display_names(rows) == {
        first: "Twin #1",
        other: "Other",
        second: "Twin #2",
    }


def test_a_duplicate_outside_the_shown_set_adds_no_suffix(
    library: SyxLibrary,
) -> None:
    shown = library.insert_record(PATCH, kind="patch", name="Twin")
    library.insert_record(PATCH, kind="patch", name="Twin")

    assert library.display_names([library.get(shown)]) == {shown: "Twin"}


def test_rank_follows_id_not_the_order_rows_arrive_in(
    library: SyxLibrary,
) -> None:
    low = library.insert_record(PATCH, kind="patch", name="Twin")
    high = library.insert_record(PATCH, kind="patch", name="Twin")
    rows = [library.get(high), library.get(low)]

    assert library.display_names(rows) == {high: "Twin #2", low: "Twin #1"}


def test_display_names_leaves_the_stored_rows_alone(
    library: SyxLibrary,
) -> None:
    first = library.insert_record(PATCH, kind="patch", name="Twin")
    second = library.insert_record(PATCH, kind="patch", name="Twin")
    before = [library.get(first), library.get(second)]

    names = library.display_names(before)

    assert names == {first: "Twin #1", second: "Twin #2"}
    assert [library.get(first), library.get(second)] == before
    assert library.get(first).name == "Twin"
    assert library.get(second).name == "Twin"
