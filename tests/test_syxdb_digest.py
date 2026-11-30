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

"""The digest layer: which bits a mask clears, and what a tier means."""

from __future__ import annotations

import hashlib

import pytest

from vinsynlib.syxdb import (
    KindSpec,
    Mask,
    RecordCodec,
    extra_digest,
    full_digest,
    masked_sound,
    sound_digest,
    tier,
)


class FakeCodec(RecordCodec):
    """Two hand-sized kinds: a five-byte patch and a seven-byte combination.

    The name sits in the first two bytes, the FX payload at bytes 2-3
    (patch) or 4-5 (combi), and one sound byte survives at the tail so a
    sound mismatch is possible. As in the real codecs, the FX region is
    *inside* the sound mask -- ``fx_bytes`` reads it back only to decide
    full from FX-only. Widths differ so a tier can be resolved from a
    bare record without a kind argument.
    """

    kinds = {
        "patch": KindSpec("patch", 5, help="a small patch"),
        "combi": KindSpec("combi", 7),
    }
    NAME_MASK = Mask((0, 16))
    FX_MASKS = {"patch": Mask((16, 16)), "combi": Mask((32, 16))}
    EXTRA_MASKS = {"patch": Mask((32, 1)), "combi": Mask((16, 1))}
    FX_SLICES = {"patch": slice(2, 4), "combi": slice(4, 6)}

    def __init__(self, sound_mask: Mask | None = None) -> None:
        self._sound_mask = sound_mask

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        if self._sound_mask is not None:
            return self._sound_mask
        return Mask(*self.NAME_MASK.ranges, *self.FX_MASKS[kind].ranges)

    def extra_mask(self, kind: str) -> Mask | None:
        return self.EXTRA_MASKS[kind]

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return record[self.FX_SLICES[kind]]


class BareCodec(FakeCodec):
    """The no-FX, no-remap case: ensqsqed's shape."""

    def extra_mask(self, kind: str) -> Mask | None:
        return None

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        return None


class ModeCodec(FakeCodec):
    """Masks that move with mode bits in the tail byte.

    The shape that forced the hooks: the static half is the kind's usual
    mask, but one bit joins it only for records whose last byte sets bit
    0, and the extra tier is withheld from records whose last byte sets
    bit 1. Which bits clear is read out of the record, so the kind-only
    answers could only guess -- and a guessed mask silently changes what
    a duplicate means.
    """

    def sound_mask_for(self, record: bytes, kind: str) -> Mask:
        base = super().sound_mask_for(record, kind)
        if record[-1] & 1:
            return Mask(*base.ranges, (39, 1))
        return base

    def extra_mask_for(self, record: bytes, kind: str) -> Mask | None:
        if record[-1] & 2:
            return None
        return super().extra_mask_for(record, kind)


def test_mask_bits_are_absolute_sorted_and_unique() -> None:
    mask = Mask((1, 4), (3, 3))
    assert list(mask.bits()) == [1, 2, 3, 4, 5]
    assert len(mask) == 5
    assert not mask.is_empty()


def test_empty_mask_clears_nothing() -> None:
    assert Mask().is_empty()
    assert list(Mask().bits()) == []
    assert len(Mask()) == 0
    assert Mask((3, 0)).is_empty()


def test_masks_overlap_only_on_shared_bits() -> None:
    assert Mask((0, 8)).overlaps(Mask((6, 4)))
    assert not Mask((0, 8)).overlaps(Mask((8, 4)))


def test_mask_refuses_negative_ranges() -> None:
    with pytest.raises(ValueError):
        Mask((-1, 4))
    with pytest.raises(ValueError):
        Mask((0, -2))


def test_masked_sound_clears_the_name_bytes_and_nothing_else() -> None:
    codec = FakeCodec(sound_mask=Mask((0, 16)))
    record = bytes([0xFF, 0xFF, 0xAA, 0x55, 0x11])
    assert masked_sound(record, "patch", codec) == bytes(
        [0x00, 0x00, 0xAA, 0x55, 0x11]
    )


def test_bit_clearing_is_exact_to_the_bit() -> None:
    # Byte 1 is 0xFF; clearing bits 10, 11 and 12 leaves 0b11100011.
    codec = FakeCodec(sound_mask=Mask((10, 3)))
    record = bytes([0x00, 0xFF, 0x00, 0x00, 0x00])
    assert masked_sound(record, "patch", codec) == bytes(
        [0x00, 0xE3, 0x00, 0x00, 0x00]
    )


def test_overlapping_mask_runs_clear_the_union_exactly_once() -> None:
    # A codec describes its mask in the order the manufacturer's tables
    # present it, so its runs can overlap: nanosyned's drum-mode routing
    # bits sit inside the keyboard FX-level bits. The digest paths clear
    # the union, bit by bit, and a clear is idempotent -- so the result
    # is the honest single clear of every union bit, never a corrupted
    # second pass, and the digest is sha256 of exactly those bytes.
    codec = FakeCodec(sound_mask=Mask((0, 16), (12, 12)))  # bits 12-15 shared
    record = bytes([0xFF, 0xFF, 0xAA, 0x55, 0x11])
    expected = bytearray(record)
    for bit in (*range(16), *range(12, 24)):  # the two runs' union
        expected[bit >> 3] &= ~(1 << (bit & 7))
    assert masked_sound(record, "patch", codec) == bytes(expected)
    assert (
        sound_digest(record, "patch", codec)
        == hashlib.sha256(bytes(expected)).hexdigest()
    )


def test_an_extra_mask_inside_the_sound_mask_clears_the_same_bytes() -> None:
    # The extra digest clears the sound mask first and the extra mask
    # into the same bytes, so runs shared between the two masks are
    # cleared twice -- which is the same as once. When the extra mask's
    # bits all sit inside the sound mask, the looser key is therefore
    # exactly the sound key: the honest union, never a wrong byte.
    codec = FakeCodec(sound_mask=Mask((0, 16), (16, 16), (32, 1)))
    record = b"AB\x01\x02\x07"  # bit 32 set, and inside both masks
    assert extra_digest(record, "patch", codec) == sound_digest(
        record, "patch", codec
    )


def test_sound_digest_survives_a_rename() -> None:
    codec = FakeCodec(sound_mask=Mask((0, 16)))
    original = b"AB\x01\x02\x07"
    renamed = b"ZZ\x01\x02\x07"
    assert sound_digest(original, "patch", codec) == sound_digest(
        renamed, "patch", codec
    )
    assert full_digest(original) != full_digest(renamed)


def test_digests_are_sha256_of_the_right_bytes() -> None:
    codec = FakeCodec(sound_mask=Mask((0, 16)))
    record = b"AB\x01\x02\x07"
    assert (
        sound_digest(record, "patch", codec)
        == hashlib.sha256(bytes([0x00, 0x00, 0x01, 0x02, 0x07])).hexdigest()
    )
    assert full_digest(record) == hashlib.sha256(record).hexdigest()


def test_extra_mask_and_fx_default_to_none_on_a_bare_codec() -> None:
    codec = BareCodec()
    assert codec.extra_mask("patch") is None
    assert codec.fx_bytes(b"ABCDE", "patch") is None


def test_the_record_aware_hooks_default_to_the_kind_only_forms() -> None:
    codec = FakeCodec()
    record = b"AB\x01\x02\x07"
    assert list(codec.sound_mask_for(record, "patch").bits()) == list(
        codec.sound_mask("patch").bits()
    )
    assert codec.extra_mask_for(record, "patch") == codec.extra_mask("patch")
    assert BareCodec().extra_mask_for(record, "patch") is None


def test_masked_sound_and_sound_digest_ask_the_record_aware_hook() -> None:
    codec = ModeCodec()
    keyed = b"AB\x00\x00\x81"  # mode bit set: bit 39 is inside the mask
    plain = b"AB\x00\x00\x01"
    assert masked_sound(keyed, "patch", codec)[4] == 0x01
    assert sound_digest(keyed, "patch", codec) == sound_digest(
        plain, "patch", codec
    )
    bare = b"AB\x00\x00\x80"  # mode bit clear: bit 39 is sound again
    assert masked_sound(bare, "patch", codec)[4] == 0x80
    assert sound_digest(bare, "patch", codec) != sound_digest(
        b"AB\x00\x00\x00", "patch", codec
    )


def test_the_extra_digest_asks_the_record_aware_extra_hook() -> None:
    codec = ModeCodec()
    static = b"AB\x01\x02\x04"  # neither mode bit: the kind's remap tier
    withheld = b"AB\x01\x02\x06"  # bit 1 set: no remap tier for this one
    assert extra_digest(static, "patch", codec) == extra_digest(
        static, "patch", FakeCodec()
    )
    assert extra_digest(withheld, "patch", codec) == ""


def test_tier_is_full_when_sound_and_fx_match() -> None:
    assert tier(b"AB\x01\x02\x07", b"ZZ\x01\x02\x07", FakeCodec()) == "full"


def test_tier_is_fx_only_when_the_fx_bytes_differ() -> None:
    assert tier(b"AB\x01\x02\x07", b"AB\x09\x02\x07", FakeCodec()) == (
        "fx-only"
    )


def test_tier_is_full_when_neither_record_has_fx() -> None:
    assert tier(b"AB\x01\x02\x07", b"ZZ\x09\x02\x07", BareCodec()) == "full"


def test_tier_refuses_records_with_different_sounds() -> None:
    with pytest.raises(ValueError, match="sound"):
        tier(b"AB\x01\x02\x07", b"AB\x01\x02\x08", FakeCodec())


def test_tier_resolves_the_kind_from_the_record_size() -> None:
    codec = FakeCodec()
    assert (
        tier(b"AB\x00\x00\x01\x02\x07", b"ZZ\x00\x00\x09\x02\x07", codec)
        == "fx-only"
    )


def test_tier_refuses_mixed_kinds() -> None:
    with pytest.raises(ValueError, match="kind"):
        tier(b"AB\x01\x02\x07", b"AB\x00\x00\x01\x02\x07", FakeCodec())
