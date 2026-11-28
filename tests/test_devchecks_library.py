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


def test_the_constant_matches_the_shared_screens_bindings() -> None:
    """A hand-written tuple is only safe while a test keeps it honest."""
    expected = tuple(
        (b.key, b.action)
        for b in LibraryScreen.BINDINGS
        if b.key not in ("escape", "q")
    )
    assert expected == conformance.LIBRARY_KEYS


def test_the_shared_library_screen_passes_the_check() -> None:
    assert conformance.check_library_screen(LibraryScreen) == []


def test_dropping_a_library_key_is_reported() -> None:
    class Dropped(LibraryScreen):
        BINDINGS = [b for b in LibraryScreen.BINDINGS if b.key != "f"]

    problems = conformance.check_library_screen(Dropped)
    assert any(
        "f is not bound" in p and "toggle_favourite" in p for p in problems
    )
    assert any(
        "toggle_favourite is not reachable from f" in p for p in problems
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
