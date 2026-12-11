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

"""Duplicate lookup, grouping and the merge rule.

The tiers are about what changed between two records; the survivor and the
merge are about which row keeps the user's annotations. Both are checked
against hand-built expectations so a change in the mask or in the key
order shows up here rather than in a consumer's import dialog.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace

import pytest

from vinsynlib import syxdb
from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    SyxLibrary,
    SyxMatch,
    sound_digest,
    tier,
)

PATCH = b"AB\x01\x02\x07"
COMBI = b"CD\x00\x00\x01\x02\x07"


class FakeCodec(RecordCodec):
    """Two widths, an in-sound FX slice and one remappable bit.

    The name is the first two bytes and lies inside the sound mask; the FX
    bytes sit at 2:4 (patch) or 4:6 (combi), also masked, so editing them
    makes an FX-only duplicate rather than a new sound. One tail bit is
    declared extra: records differing there alone are a remap pair.
    """

    kinds = {
        "patch": KindSpec("patch", 5, help="a small patch"),
        "combi": KindSpec("combi", 7),
    }
    SOUND_MASKS = {
        "patch": Mask((0, 16), (16, 16)),
        "combi": Mask((0, 16), (32, 16)),
    }
    EXTRA_MASKS = {"patch": Mask((32, 1)), "combi": Mask((16, 1))}
    FX_SLICES = {"patch": slice(2, 4), "combi": slice(4, 6)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        return self.SOUND_MASKS[kind]

    def extra_mask(self, kind: str) -> Mask | None:
        return self.EXTRA_MASKS[kind]

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return record[self.FX_SLICES[kind]]


class BareCodec(FakeCodec):
    """The no-FX, no-remap case: no second key to fall back to."""

    def extra_mask(self, kind: str) -> Mask | None:
        return None

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return None


class AmbiguousCodec(FakeCodec):
    """Two kinds of one width, so a bare record cannot name its kind."""

    kinds = {"a": KindSpec("a", 5), "b": KindSpec("b", 5)}

    def sound_mask(self, kind: str) -> Mask:
        return self.SOUND_MASKS["patch"]

    def extra_mask(self, kind: str) -> Mask | None:
        return None

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return record[2:4]


class WithheldRemapCodec(FakeCodec):
    """A remap tier the record itself can switch off.

    A record whose tail byte sets bit 1 declares no remap tier at all.
    Only the record-aware hook can say that, and the store must then
    store no extra key for the row and run no looser lookup for such an
    incoming record -- an empty-string key is not a key, and matching on
    it would group every tier-less row into one phantom remap group.
    """

    def extra_mask_for(self, record: bytes, kind: str) -> Mask | None:
        if record[-1] & 2:
            return None
        return super().extra_mask_for(record, kind)


@pytest.fixture
def codec() -> FakeCodec:
    """The manufacturer's half, injected into each test store."""
    return FakeCodec()


@pytest.fixture
def library(codec: FakeCodec) -> Iterator[SyxLibrary]:
    """An in-memory store that never touches the user's library file."""
    with SyxLibrary(":memory:", codec=codec) as store:
        yield store


# --- find_matches ------------------------------------------------------------


def test_sound_match_is_full_and_a_rename_is_a_warning(
    library: SyxLibrary,
) -> None:
    stored_id = library.insert_record(PATCH, kind="patch")
    matches = library.find_matches(b"ZZ\x01\x02\x07")
    assert [
        (match.row.id, match.tier, match.names_differ) for match in matches
    ] == [(stored_id, "full", True)]
    assert matches[0].row == library.get(stored_id)


def test_sound_match_with_different_fx_is_fx_only(library: SyxLibrary) -> None:
    stored_id = library.insert_record(PATCH, kind="patch")
    matches = library.find_matches(b"AB\x09\x02\x07")
    assert [
        (match.row.id, match.tier, match.names_differ) for match in matches
    ] == [(stored_id, "fx-only", False)]


def test_same_derived_name_does_not_warn(library: SyxLibrary) -> None:
    library.insert_record(PATCH, kind="patch")
    assert [match.names_differ for match in library.find_matches(PATCH)] == [
        False
    ]


def test_matches_come_back_in_id_order(library: SyxLibrary) -> None:
    ids = [
        library.insert_record(data, kind="patch")
        for data in (b"AA\x01\x02\x07", b"BB\x09\x02\x07", b"CC\x01\x02\x07")
    ]
    matches = library.find_matches(b"AB\x01\x02\x07")
    assert [match.row.id for match in matches] == ids
    assert [match.tier for match in matches] == ["full", "fx-only", "full"]


def test_only_active_rows_are_matches(library: SyxLibrary) -> None:
    shown = library.insert_record(PATCH, kind="patch")
    hidden = library.insert_record(PATCH, kind="patch")
    library._db.execute(
        "UPDATE records SET active = 0 WHERE id = ?", (hidden,)
    )
    assert [match.row.id for match in library.find_matches(PATCH)] == [shown]


def test_extra_mask_only_difference_is_a_remap(
    library: SyxLibrary, codec: FakeCodec
) -> None:
    stored_id = library.insert_record(PATCH, kind="patch")
    incoming = b"AB\x01\x02\x06"  # byte 4, bit 0 only
    assert sound_digest(incoming, "patch", codec) != sound_digest(
        PATCH, "patch", codec
    )
    matches = library.find_matches(incoming)
    assert [
        (match.row.id, match.tier, match.names_differ) for match in matches
    ] == [(stored_id, "remap", False)]


def test_sound_hits_suppress_the_remap_fallback(library: SyxLibrary) -> None:
    sound_id = library.insert_record(PATCH, kind="patch")
    library.insert_record(b"QQ\x01\x02\x06", kind="patch")
    matches = library.find_matches(PATCH)
    assert [match.row.id for match in matches] == [sound_id]
    assert matches[0].tier == "full"


def test_a_codec_without_an_extra_mask_has_no_fallback() -> None:
    with SyxLibrary(":memory:", codec=BareCodec()) as store:
        store.insert_record(PATCH, kind="patch")
        assert store.find_matches(b"AB\x01\x02\x06") == []
        assert [match.tier for match in store.find_matches(PATCH)] == ["full"]


def test_the_remap_fallback_asks_the_record_aware_extra_hook() -> None:
    codec = WithheldRemapCodec()
    with SyxLibrary(":memory:", codec=codec) as store:
        keyless_id = store.insert_record(b"AB\x01\x02\x02", kind="patch")
        # The record's own hook answer withholds the tier, so the row
        # stores no extra key rather than an empty-string one.
        assert store.get(keyless_id).extra_digest == ""
        remap_id = store.insert_record(b"AB\x01\x02\x00", kind="patch")
        # A record whose hook answer keeps the tier falls back through it.
        assert [
            (match.row.id, match.tier)
            for match in store.find_matches(b"AB\x01\x02\x01")
        ] == [(remap_id, "remap")]
        # One whose hook answer is None runs no looser lookup, and the
        # keyless row is never a phantom remap hit for another record.
        assert store.find_matches(b"AB\x01\x02\x03") == []


def test_kind_is_resolved_from_the_record_width(library: SyxLibrary) -> None:
    combi_id = library.insert_record(COMBI, kind="combi")
    matches = library.find_matches(b"ZZ\x00\x00\x01\x02\x07")
    assert [match.row.id for match in matches] == [combi_id]
    assert matches[0].names_differ is True
    assert [
        match.row.id for match in library.find_matches(COMBI, kind="combi")
    ] == [combi_id]


def test_unknown_or_ambiguous_width_is_refused(
    library: SyxLibrary,
) -> None:
    with pytest.raises(ValueError, match="kind"):
        library.find_matches(b"ABCD")
    with (
        SyxLibrary(":memory:", codec=AmbiguousCodec()) as store,
        pytest.raises(ValueError, match="kind"),
    ):
        store.find_matches(PATCH)


def test_explicit_kind_is_validated(library: SyxLibrary) -> None:
    with pytest.raises(ValueError, match="bogus"):
        library.find_matches(PATCH, kind="bogus")
    with pytest.raises(ValueError, match="bytes"):
        library.find_matches(b"ABCDEF", kind="patch")


def test_find_matches_with_an_explicit_kind_tiers_equal_width_kinds() -> None:
    # AmbiguousCodec's ``a`` and ``b`` are both 5 bytes: no width can
    # tell them apart, but a supplied kind needs no telling.
    with SyxLibrary(":memory:", codec=AmbiguousCodec()) as store:
        stored_id = store.insert_record(PATCH, kind="a")
        matches = store.find_matches(PATCH, kind="a")
        fx_matches = store.find_matches(b"AB\x09\x02\x07", kind="a")
    assert [
        (match.row.id, match.tier, match.names_differ) for match in matches
    ] == [(stored_id, "full", False)]
    assert [match.tier for match in fx_matches] == ["fx-only"]


def test_find_matches_without_a_kind_still_refuses_ambiguous_width() -> None:
    with (
        SyxLibrary(":memory:", codec=AmbiguousCodec()) as store,
        pytest.raises(ValueError, match="kind"),
    ):
        store.insert_record(PATCH, kind="a")
        store.find_matches(PATCH)


def test_duplicate_groups_with_tiers_on_equal_width_kinds() -> None:
    codec = AmbiguousCodec()
    with SyxLibrary(":memory:", codec=codec) as store:
        first = store.insert_record(b"AA\x09\x02\x07", kind="a", rating=1)
        survivor = store.insert_record(b"BB\x01\x02\x07", kind="a", rating=3)

        groups = store.duplicate_groups()
        assert len(groups) == 1
        assert groups[0].kind == "a"
        pairs = groups[0].with_tiers(codec)
    assert [(row.id, result) for row, result in pairs] == [
        (survivor, "full"),
        (first, "fx-only"),
    ]


def test_tier_without_a_kind_still_refuses_ambiguous_width() -> None:
    codec = AmbiguousCodec()
    with pytest.raises(ValueError, match="kind"):
        tier(PATCH, PATCH, codec)
    assert tier(PATCH, b"ZZ\x01\x02\x07", codec, kind="a") == "full"
    assert tier(PATCH, b"AB\x09\x02\x07", codec, kind="a") == "fx-only"
    # An explicit kind does not license a record of another kind's width.
    with pytest.raises(ValueError, match="cannot tier different kinds"):
        tier(PATCH, COMBI, FakeCodec(), kind="patch")


def test_matching_without_a_codec_is_refused() -> None:
    with (
        SyxLibrary(":memory:") as store,
        pytest.raises(ValueError, match="codec"),
    ):
        store.find_matches(PATCH)


# --- the match surface -------------------------------------------------------


def test_a_subclassed_match_survives_the_policy_engine_intact(
    library: SyxLibrary,
) -> None:
    # The adoption subclassed SyxMatch to carry an extra field, and its
    # call sites read that field off the decisions the policy engine
    # hands back -- a Skip names its match, an Ask keeps the list. The
    # engine holds the values it was given: it neither rebuilds nor
    # downcasts them to the base class, so the subclass field rides
    # every decision through, the very object in, the very object out.
    library.insert_record(PATCH, kind="patch")
    base = library.find_matches(PATCH)[0]

    @dataclass(frozen=True)
    class RoutedMatch(SyxMatch):
        routing_differ: bool = False

    routed = RoutedMatch(
        row=base.row,
        tier=base.tier,
        names_differ=base.names_differ,
        routing_differ=True,
    )
    asked = syxdb.apply_policy([routed], syxdb.DuplicatePolicy.PER_HIT)
    assert isinstance(asked, syxdb.Ask)
    assert asked.matches == [routed]
    assert asked.matches[0] is routed
    assert asked.matches[0].routing_differ is True
    skipped = syxdb.apply_policy([routed], syxdb.DuplicatePolicy.DISCARD_FULL)
    assert isinstance(skipped, syxdb.Skip)
    assert skipped.match is routed
    assert skipped.match.routing_differ is True


def test_with_tiers_builds_no_match_so_a_subclass_field_cannot_be_dropped(
    library: SyxLibrary, codec: FakeCodec
) -> None:
    # A review asked whether with_tiers' reconstruction could strip an
    # extra field a SyxMatch subclass carries. It cannot, and this pin
    # is why: with_tiers manufactures no match at all. Its pairs are the
    # store's own row objects and a tier string, so the subclass
    # instances a consumer builds from a group's rows stay the
    # consumer's, untouched by anything in the library.
    library.insert_record(b"AA\x01\x02\x07", kind="patch")
    library.insert_record(b"BB\x01\x02\x07", kind="patch")
    group = library.duplicate_groups()[0]
    pairs = group.with_tiers(codec)
    assert all(
        isinstance(pair, tuple)
        and isinstance(pair[0], syxdb.SyxRecord)
        and isinstance(pair[1], str)
        for pair in pairs
    )


# --- duplicate_groups --------------------------------------------------------


def test_groups_are_ordered_by_earliest_id_and_singletons_go(
    library: SyxLibrary, codec: FakeCodec
) -> None:
    patch_id = library.insert_record(b"AA\x01\x02\x07", kind="patch")
    combi_id = library.insert_record(COMBI, kind="combi")
    library.insert_record(b"EF\x00\x00\x01\x02\x07", kind="combi")
    other_patch = library.insert_record(b"BB\x01\x02\x07", kind="patch")
    library.insert_record(b"EE\x01\x02\x08", kind="patch")  # single digest

    groups = library.duplicate_groups()
    assert [(group.kind, group.digest) for group in groups] == [
        ("patch", sound_digest(b"AA\x01\x02\x07", "patch", codec)),
        ("combi", sound_digest(COMBI, "combi", codec)),
    ]
    assert [
        tuple(row.id for row in (group.best, *group.others))
        for group in groups
    ] == [
        (patch_id, other_patch),
        (combi_id, 3),
    ]
    assert [
        group.best.id for group in library.duplicate_groups(kind="patch")
    ] == [patch_id]


def test_survivor_uses_rating_then_favourite_then_age_then_id(
    library: SyxLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter([100.0, 200.0, 300.0, 150.0, 150.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(times))
    ids = [
        library.insert_record(PATCH, kind="patch", rating=1, favourite=True),
        library.insert_record(PATCH, kind="patch", rating=3),
        library.insert_record(PATCH, kind="patch", rating=3, favourite=True),
        library.insert_record(PATCH, kind="patch", rating=3, favourite=True),
        library.insert_record(PATCH, kind="patch", rating=3, favourite=True),
    ]

    group = library.duplicate_groups()[0]
    assert group.best.id == ids[3]
    assert tuple(row.id for row in group.others) == (
        ids[0],
        ids[1],
        ids[2],
        ids[4],
    )


def test_with_tiers_puts_the_survivor_first_and_tiers_the_rest(
    library: SyxLibrary, codec: FakeCodec
) -> None:
    first = library.insert_record(b"AA\x09\x02\x07", kind="patch", rating=1)
    survivor = library.insert_record(b"BB\x01\x02\x07", kind="patch", rating=3)
    third = library.insert_record(b"CC\x09\x02\x07", kind="patch", rating=1)

    group = library.duplicate_groups()[0]
    assert group.best.id == survivor
    assert group.with_tiers(codec) == (
        (library.get(survivor), "full"),
        (library.get(first), "fx-only"),
        (library.get(third), "fx-only"),
    )


def test_inactive_rows_are_left_out_unless_asked_for(
    library: SyxLibrary,
) -> None:
    shown = library.insert_record(PATCH, kind="patch")
    hidden = library.insert_record(PATCH, kind="patch")
    library._db.execute(
        "UPDATE records SET active = 0 WHERE id = ?", (hidden,)
    )

    assert library.duplicate_groups() == []
    groups = library.duplicate_groups(inactive=True)
    assert len(groups) == 1
    assert {row.id for row in (groups[0].best, *groups[0].others)} == {
        shown,
        hidden,
    }


# --- discard -----------------------------------------------------------------


def test_discard_deletes_one_row_and_a_missing_id_is_a_keyerror(
    library: SyxLibrary,
) -> None:
    record_id = library.insert_record(PATCH, kind="patch")
    library.discard(record_id)
    assert library.count() == 0
    with pytest.raises(KeyError, match=str(record_id)):
        library.get(record_id)
    with pytest.raises(KeyError, match="99"):
        library.discard(99)


def test_merge_fills_only_empty_fields_and_keeps_the_record(
    library: SyxLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter([200.0, 100.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(times))
    survivor_id = library.insert_record(
        PATCH, kind="patch", rating=2, tags="", note=""
    )
    doomed_id = library.insert_record(
        PATCH,
        kind="patch",
        rating=4,
        favourite=True,
        tags="doomed-tags",
        note="doomed-note",
    )
    survivor = library.get(survivor_id)

    library.discard(doomed_id, merge_into=survivor_id)

    assert library.get(survivor_id) == replace(
        survivor,
        rating=4,
        favourite=True,
        tags="doomed-tags",
        note="doomed-note",
        imported_at=100.0,
    )
    assert library.get(survivor_id).record == PATCH
    with pytest.raises(KeyError, match=str(doomed_id)):
        library.get(doomed_id)


def test_merge_keeps_populated_fields_and_later_time(
    library: SyxLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter([50.0, 500.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(times))
    survivor_id = library.insert_record(
        PATCH,
        kind="patch",
        rating=5,
        favourite=True,
        tags="keep-tags",
        note="keep-note",
    )
    doomed_id = library.insert_record(
        PATCH,
        kind="patch",
        rating=1,
        tags="other-tags",
        note="other-note",
    )
    survivor = library.get(survivor_id)

    library.discard(doomed_id, merge_into=survivor_id)

    assert library.get(survivor_id) == survivor


def test_self_merge_and_either_missing_id_are_refused(
    library: SyxLibrary,
) -> None:
    doomed_id = library.insert_record(PATCH, kind="patch")
    survivor_id = library.insert_record(PATCH, kind="patch")
    with pytest.raises(ValueError, match="itself"):
        library.discard(doomed_id, merge_into=doomed_id)
    with pytest.raises(ValueError, match="99"):
        library.discard(doomed_id, merge_into=99)
    with pytest.raises(ValueError, match="99"):
        library.discard(99, merge_into=survivor_id)
    # A refused merge is a whole refused merge: the survivor keeps its
    # annotations and the doomed row is still here.
    assert library.get(survivor_id).rating == 0
    assert library.get(doomed_id).id == doomed_id


def test_refused_merge_leaves_the_survivor_untouched(
    library: SyxLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter([100.0, 300.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(times))
    survivor_id = library.insert_record(
        PATCH, kind="patch", rating=3, tags="keep-tags"
    )
    survivor = library.get(survivor_id)

    with pytest.raises(ValueError, match="99"):
        library.discard(99, merge_into=survivor_id)

    assert library.get(survivor_id) == survivor
    assert library.count() == 1
