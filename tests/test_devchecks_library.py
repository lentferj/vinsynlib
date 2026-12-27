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

"""The codec masks and the library keys the checks hold in common."""

from __future__ import annotations

from textual.binding import Binding

from vinsynlib import conformance, devchecks
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec
from vinsynlib.ui.library import LibraryScreen


class GoodCodec(RecordCodec):
    """Two kinds whose sound, extra and FX regions are separate."""

    kinds = {
        "patch": KindSpec("patch", 5),
        "combi": KindSpec("combi", 7),
    }

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))

    def extra_mask(self, kind: str) -> Mask | None:
        return Mask((16, 8)) if kind == "patch" else Mask((24, 8))

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return record[2:4]


class OverlappingCodec(GoodCodec):
    """A sound table copied one bit too wide, into the remap bits."""

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 20))


class EmptySoundCodec(GoodCodec):
    """A mask that exists but clears nothing, like an omitted table."""

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


class NoExtraCodec(GoodCodec):
    """The ensqsqed shape: no remap tier at all."""

    def extra_mask(self, kind: str) -> Mask | None:
        return None


class RecordDependentCodec(GoodCodec):
    """The nanosyned shape: the kind-only forms are honestly refused.

    The masks move with each record's mode bytes, so there is no kind-wide
    answer to give; the digest machinery asks the record-aware spellings,
    and so the checks must too.
    """

    def sound_mask(self, kind: str) -> Mask:
        raise NotImplementedError(
            "the sound mask is record-dependent; ask sound_mask_for"
        )

    def sound_mask_for(self, record: bytes, kind: str) -> Mask:
        return Mask((0, 16))

    def extra_mask(self, kind: str) -> Mask | None:
        raise NotImplementedError(
            "the extra mask is record-dependent; ask extra_mask_for"
        )

    def extra_mask_for(self, record: bytes, kind: str) -> Mask | None:
        return Mask((16, 8)) if kind == "patch" else Mask((24, 8))


class RecordDependentOverlappingCodec(RecordDependentCodec):
    """A sound table copied one bit too wide, visible only per record."""

    def sound_mask_for(self, record: bytes, kind: str) -> Mask:
        return Mask((0, 20))


class FullyRefusingCodec(RecordDependentCodec):
    """A codec that will not answer without a real record at all."""

    def sound_mask_for(self, record: bytes, kind: str) -> Mask:
        raise NotImplementedError("a mode this fake never derives")

    def extra_mask_for(self, record: bytes, kind: str) -> Mask | None:
        raise NotImplementedError("a mode this fake never derives")


class EmptyFxCodec(GoodCodec):
    """An FX slice that exists but spans no bytes."""

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return b""


class ZeroSizeCodec(GoodCodec):
    """Kinds that cannot hold a record, let alone a fingerprint."""

    kinds = {
        "patch": KindSpec("patch", 0),
        "combi": KindSpec("combi", -1),
    }


def test_a_good_codec_has_nothing_to_report() -> None:
    codec = GoodCodec()
    assert devchecks.check_codec(codec) == []
    for kind in codec.kinds:
        assert devchecks.codec_masks_disjoint(codec, kind) == []


def test_overlapping_masks_are_reported_by_kind() -> None:
    codec = OverlappingCodec()
    problems = devchecks.codec_masks_disjoint(codec, "patch")
    assert len(problems) == 1
    assert "patch" in problems[0]
    assert "overlap" in problems[0].lower()
    assert "16" in problems[0]  # the bit both masks clear
    assert any("overlap" in p.lower() for p in devchecks.check_codec(codec))


def test_an_empty_sound_mask_is_reported_as_every_record_a_duplicate() -> None:
    problems = devchecks.check_codec(EmptySoundCodec())
    assert len(problems) == 2
    assert all("sound mask" in p and "duplicate" in p for p in problems)


def test_a_kind_with_no_width_is_reported() -> None:
    problems = devchecks.check_codec(ZeroSizeCodec())
    assert len(problems) == 2
    assert any("patch" in p and "record_bytes" in p for p in problems)
    assert any("combi" in p and "-1" in p for p in problems)


def test_an_empty_fx_slice_is_reported() -> None:
    problems = devchecks.check_codec(EmptyFxCodec())
    assert len(problems) == 2
    assert all("fx_bytes" in p for p in problems)


def test_a_codec_without_an_extra_tier_has_no_overlap_to_report() -> None:
    codec = NoExtraCodec()
    assert devchecks.check_codec(codec) == []
    assert devchecks.codec_masks_disjoint(codec, "patch") == []


def test_a_record_dependent_codec_passes_without_its_kind_only_forms() -> None:
    # The digests ask the record-aware forms, so the checks ask them too,
    # for an all-zero record of the declared width. The kind-only refusal
    # -- the honest answer of a codec whose masks move with the record --
    # is not a problem; guessing one would be.
    codec = RecordDependentCodec()
    assert devchecks.check_codec(codec) == []
    for kind in codec.kinds:
        assert devchecks.codec_masks_disjoint(codec, kind) == []


def test_an_overlap_only_visible_per_record_is_still_reported() -> None:
    # The kind-only forms refuse on this codec, so only the record-aware
    # probe can catch the too-wide sound table -- which is the point: a
    # codec that cannot be checked through the kind-only spellings is not
    # a codec the checks go blind on.
    codec = RecordDependentOverlappingCodec()
    problems = devchecks.codec_masks_disjoint(codec, "patch")
    assert len(problems) == 1
    assert "patch" in problems[0]
    assert "overlap" in problems[0].lower()
    assert "16" in problems[0]  # the bit both masks clear
    assert any("overlap" in p.lower() for p in devchecks.check_codec(codec))


def test_a_codec_that_refuses_even_a_record_skips_the_mask_checks() -> None:
    # Documented skip, not a pass: with no record the codec will answer,
    # no mask invariant is judgeable here, and the checks report nothing
    # rather than guess. The width and FX checks still run.
    codec = FullyRefusingCodec()
    assert devchecks.check_codec(codec) == []
    assert devchecks.codec_masks_disjoint(codec, "patch") == []


def test_the_constant_matches_the_shared_screens_bindings() -> None:
    """A hand-written tuple is only safe while a test keeps it honest."""
    expected = tuple(
        (b.key, b.action)
        for b in LibraryScreen.BINDINGS
        if b.key not in ("escape", "q")
        and (b.key, b.action) not in conformance.LIBRARY_CONDITIONAL_KEYS
    )
    assert expected == conformance.LIBRARY_KEYS


def test_the_shared_library_screen_passes_the_check() -> None:
    assert conformance.check_library_screen(LibraryScreen) == []


def test_dropping_a_library_key_is_reported() -> None:
    # Stopping the inheritance is what actually drops the key: a subclass
    # that only filters its own BINDINGS still runs the parent's `f`, and
    # the check reads the merge Textual runs, not the one attribute. The
    # class keyword is Textual's own spelling of the cut -- a body
    # assignment would be overwritten by DOMNode.__init_subclass__.
    class Dropped(LibraryScreen, inherit_bindings=False):
        BINDINGS = [b for b in LibraryScreen.BINDINGS if b.key != "f"]

    problems = conformance.check_library_screen(Dropped)
    assert any(
        "f is not bound" in p and "toggle_favourite" in p for p in problems
    )
    assert any(
        "toggle_favourite is not reachable from f" in p for p in problems
    )


def test_a_consumer_screen_adding_its_own_key_passes() -> None:
    """The documented consumer shape: inherit the library's, add one.

    A screen that declares its own ``BINDINGS`` with inheritance on --
    Textual's add-a-key pattern -- still runs every library key, and its
    key and action sit in neither the family's nor the library's tables,
    so the check has nothing to say.
    """

    class Added(LibraryScreen):
        BINDINGS = [Binding("M", "main_route", "Main route")]

    assert conformance.check_library_screen(Added) == []


def test_a_subclass_that_stops_inheriting_is_caught() -> None:
    """Cut the inheritance and every library key is genuinely gone."""

    class Cut(LibraryScreen, inherit_bindings=False):
        BINDINGS = [Binding("M", "main_route", "Main route")]

    problems = conformance.check_library_screen(Cut)
    assert any(
        "f is not bound" in p and "toggle_favourite" in p for p in problems
    )
    assert any(
        "send is not reachable from i" in p and "nothing" in p
        for p in problems
    )


def test_remapping_a_library_action_is_reported() -> None:
    class Remapped(LibraryScreen):
        BINDINGS = [
            Binding("f", "favourite", "Favourite") if b.key == "f" else b
            for b in LibraryScreen.BINDINGS
        ]

    problems = conformance.check_library_screen(Remapped)
    assert any("f is bound to favourite" in p for p in problems)
    assert any(
        "toggle_favourite is not reachable from f" in p for p in problems
    )


def test_a_library_key_taken_by_a_family_action_is_reported() -> None:
    """``a`` means auto-preview here; it cannot also mean family help."""

    class Hijacked(LibraryScreen):
        BINDINGS = [
            Binding("a", "help", "Help") if b.key == "a" else b
            for b in LibraryScreen.BINDINGS
        ]

    problems = conformance.check_library_screen(Hijacked)
    assert any("a collides" in p and "help" in p for p in problems)


def test_a_family_key_taken_by_a_library_action_is_reported() -> None:
    """Nor can the browser's ``r`` be used for the library's preview."""

    class Hijacked(LibraryScreen):
        BINDINGS = [
            *LibraryScreen.BINDINGS,
            Binding("r", "preview", "Preview"),
        ]

    problems = conformance.check_library_screen(Hijacked)
    assert any("r collides" in p and "preview" in p for p in problems)
