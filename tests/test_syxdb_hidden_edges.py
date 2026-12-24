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

"""The hidden-sound index's edges: codec, order, copies and refusals."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary

LEAD = b"AA\x01\x02\x03\x04"
#: LEAD's sound with a different last ("effect") byte.
LEAD_FX = b"AA\x01\x02\x03\x09"


class ExactCodec(RecordCodec):
    """Only the two name bytes are masked."""

    kinds = {"voice": KindSpec("voice", 6), "perf": KindSpec("perf", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


class LooseCodec(ExactCodec):
    """The name and the last ("effect") byte are masked."""

    def sound_mask(self, kind: str) -> Mask:
        if kind == "voice":
            return Mask((0, 16), (40, 8))
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    with SyxLibrary(":memory:", codec=LooseCodec()) as store:
        yield store


def test_exported_between_duplicate_policy_and_import_run() -> None:
    names = syxdb.__all__
    assert "HiddenSounds" in names
    position = names.index("HiddenSounds")
    assert names[position - 1] == "DuplicatePolicy"
    assert names[position + 1] == "ImportRun"


def test_the_codec_is_keyword_only(library: SyxLibrary) -> None:
    with pytest.raises(TypeError):
        syxdb.HiddenSounds([], ExactCodec())  # type: ignore[call-arg]


def test_the_index_uses_the_codec_it_is_given(library: SyxLibrary) -> None:
    hidden = library.insert_record(LEAD, kind="voice")
    library.hide(hidden)
    loose = library.hidden_sounds()
    exact = library.hidden_sounds(codec=ExactCodec())
    assert [row.id for row in loose.find(LEAD_FX, "voice")] == [hidden]
    assert exact.find(LEAD_FX, "voice") == []
    assert [row.id for row in exact.find(LEAD, "voice")] == [hidden]


def test_only_hidden_rows_of_the_asked_kind_are_indexed(
    library: SyxLibrary,
) -> None:
    active = library.insert_record(LEAD, kind="voice")
    perf = library.insert_record(b"PP\x00\x01", kind="perf")
    library.hide(perf)
    assert len(library.hidden_sounds()) == 1
    assert len(library.hidden_sounds(kind="voice")) == 0
    assert library.hidden_sounds().find(LEAD, "voice") == []
    assert library.get(active).active is True


def test_matches_come_back_in_id_order_as_a_fresh_list(
    library: SyxLibrary,
) -> None:
    first = library.insert_record(LEAD, kind="voice")
    second = library.insert_record(LEAD, kind="voice", name="other")
    library.hide(first)
    library.hide(second)
    rows = list(reversed(library.list_hidden()))
    index = syxdb.HiddenSounds(rows, codec=ExactCodec())
    found = index.find(LEAD, "voice")
    assert [row.id for row in found] == [first, second]
    found.clear()
    assert [row.id for row in index.find(LEAD, "voice")] == [first, second]


def test_unreadable_rows_are_skipped_not_raised(library: SyxLibrary) -> None:
    good = library.get(library.insert_record(LEAD, kind="voice"))
    short = dataclasses.replace(good, id=good.id + 1, record=b"AA")
    alien = dataclasses.replace(good, id=good.id + 2, kind="drum")
    index = syxdb.HiddenSounds([short, alien, good], codec=ExactCodec())
    assert len(index) == 1
    assert [row.id for row in index.find(LEAD, "voice")] == [good.id]


def test_a_malformed_query_is_refused(library: SyxLibrary) -> None:
    index = syxdb.HiddenSounds([], codec=ExactCodec())
    with pytest.raises(ValueError, match="a voice record is 6 bytes, not 2"):
        index.find(b"AA", "voice")
    with pytest.raises(ValueError, match="unknown record kind 'drum'"):
        index.find(LEAD, "drum")


def test_a_codecless_library_needs_a_codec_for_the_index() -> None:
    with SyxLibrary(":memory:") as bare:
        with pytest.raises(ValueError, match="no codec"):
            bare.hidden_sounds()
        assert len(bare.hidden_sounds(codec=ExactCodec())) == 0


def test_hiding_touches_only_the_active_flag(library: SyxLibrary) -> None:
    record_id = library.insert_record(
        LEAD, kind="voice", favourite=True, rating=4, tags="t", note="n"
    )
    before = library.get(record_id)
    library.hide(record_id)
    after = library.get(record_id)
    assert dataclasses.replace(after, active=True) == before


def test_hidden_only_wins_over_inactive_and_keeps_the_other_filters(
    library: SyxLibrary,
) -> None:
    first = library.insert_record(LEAD, kind="voice")
    second = library.insert_record(LEAD, kind="voice", name="Bright")
    library.insert_record(b"PP\x00\x01", kind="perf")
    library.hide(first)
    library.hide(second)
    rows = library.list_records(hidden_only=True, inactive=False)
    assert [row.id for row in rows] == [first, second]
    rows = library.list_records(hidden_only=True, search="bri")
    assert [row.id for row in rows] == [second]
    rows = library.list_records(hidden_only=True, kind="perf")
    assert rows == []
    assert library.count() == 1
    assert library.count(inactive=True) == 3
