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

"""Hiding rows: hide/restore, the hidden listing and the sound index."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary

#: Two name bytes, then four sound bytes.
LEAD = b"AA\x01\x02\x03\x04"
#: The same sound under another name.
LEAD_RENAMED = b"ZZ\x01\x02\x03\x04"
#: A different sound.
PAD = b"BB\x05\x06\x07\x08"


class HideCodec(RecordCodec):
    """Six-byte voices whose first two bytes are the name."""

    kinds = {
        "voice": KindSpec("voice", 6),
        "perf": KindSpec("perf", 4),
    }

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    with SyxLibrary(":memory:", codec=HideCodec()) as store:
        yield store


def test_hide_and_restore_report_whether_anything_changed(
    library: SyxLibrary,
) -> None:
    record_id = library.insert_record(LEAD, kind="voice")
    assert library.hide(record_id) is True
    assert library.get(record_id).active is False
    assert library.hide(record_id) is False
    assert library.restore(record_id) is True
    assert library.get(record_id).active is True
    assert library.restore(record_id) is False


def test_hiding_a_missing_row_is_a_key_error(library: SyxLibrary) -> None:
    with pytest.raises(KeyError):
        library.hide(99)
    with pytest.raises(KeyError):
        library.restore(99)


def test_list_hidden_holds_only_hidden_rows_in_id_order(
    library: SyxLibrary,
) -> None:
    first = library.insert_record(LEAD, kind="voice")
    shown = library.insert_record(PAD, kind="voice")
    third = library.insert_record(b"PP\x00\x01", kind="perf")
    library.hide(third)
    library.hide(first)
    assert [row.id for row in library.list_hidden()] == [first, third]
    assert [row.id for row in library.list_hidden(kind="perf")] == [third]
    assert shown not in [row.id for row in library.list_hidden()]


def test_list_records_can_ask_for_hidden_rows_only(
    library: SyxLibrary,
) -> None:
    hidden = library.insert_record(LEAD, kind="voice")
    shown = library.insert_record(PAD, kind="voice")
    library.hide(hidden)
    assert [row.id for row in library.list_records()] == [shown]
    assert [row.id for row in library.list_records(hidden_only=True)] == [
        hidden
    ]
    assert [row.id for row in library.list_records(inactive=True)] == [
        hidden,
        shown,
    ]


def test_the_index_finds_a_hidden_sound_under_any_name(
    library: SyxLibrary,
) -> None:
    hidden = library.insert_record(LEAD, kind="voice")
    library.insert_record(PAD, kind="voice")
    library.hide(hidden)
    index = library.hidden_sounds()
    assert isinstance(index, syxdb.HiddenSounds)
    assert len(index) == 1
    assert [row.id for row in index.find(LEAD_RENAMED, "voice")] == [hidden]
    assert index.find(PAD, "voice") == []


def test_hidden_sounds_built_from_rows_and_a_codec(
    library: SyxLibrary,
) -> None:
    hidden = library.insert_record(LEAD, kind="voice")
    library.hide(hidden)
    index = syxdb.HiddenSounds(library.list_hidden(), codec=HideCodec())
    assert [row.id for row in index.find(LEAD, "voice")] == [hidden]
