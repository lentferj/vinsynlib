# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# Assembled from the patch libraries that three browsers in the family each
# carried its own copy of:
#   Copyright (C) 2026  ensqsqed contributors        - GPL-2.0-or-later
#   Copyright (C) 2026  nanosyned contributors       - GPL-2.0-or-later
#   Copyright (C) 2026  x5ded contributors           - GPL-2.0-or-later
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

"""Sound fingerprints and duplicate tiers for stored SysEx records.

Three browsers in this family -- nanosyned, ensqsqed and x5ded -- each
shipped this store by copying it. The copies agree on everything that is
*not* the instrument: what a duplicate is, how a sound is fingerprinted,
which row survives a merge. They disagree only where the hardware does:
how wide a record is, where the name sits, which bits are effects, which
sample references the unit rewrites on load. Copying the agreement three
times is how it drifts -- the schema version already has, and the query
signature -- so this module owns the agreement and takes the
manufacturer's part as an injected :class:`RecordCodec`.

**The digests are deliberately different questions.**
:func:`sound_digest` ignores only what the codec calls the sound mask, so
two programs with different names are the same sound. :func:`full_digest`
ignores nothing, so an exact-byte lookup still works. A codec may also
declare an *extra* mask -- nanosyned's ROM-remap bits -- for a looser
lookup that the duplicate machinery uses but never auto-discards on.
One digest per question, because collapsing them would make a rename
look like a new patch and a remap look like a foreign one.

**A tier is a comparison, not a stored column.** ensqsqed reserved a
``tier`` column and never needed it: the tier is only meaningful
relative to another row, and that other row changes with the query.
Computing it keeps the schema smaller and the answer honest.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass

__all__ = [
    "KindSpec",
    "Mask",
    "RecordCodec",
    "full_digest",
    "masked_sound",
    "sound_digest",
    "tier",
]


@dataclass(frozen=True)
class KindSpec:
    """One record shape a codec can name and fingerprint.

    ``record_bytes`` is exact, not a maximum: a record is this width or
    it is not this kind. The width is also what lets a bare record be
    tiered without its kind being passed alongside it.
    """

    name: str
    record_bytes: int
    help: str = ""


@dataclass(frozen=True, init=False)
class Mask:
    """The bit positions a fingerprint ignores, as ``(start, count)`` runs.

    Each run is ``count`` consecutive bits starting at absolute bit
    ``start``. Runs may overlap or be given out of order; :meth:`bits`
    reports the union in ascending order, so a codec can describe its
    mask in the order the manufacturer's tables present it rather than
    having to sort and de-duplicate by hand. An empty mask is legal and
    clears nothing.
    """

    ranges: tuple[tuple[int, int], ...]

    def __init__(self, *ranges: tuple[int, int]) -> None:
        for start, count in ranges:
            if start < 0 or count < 0:
                raise ValueError(
                    f"bad mask range ({start}, {count}): start and count "
                    "must be non-negative"
                )
        object.__setattr__(self, "ranges", tuple(ranges))

    def _bit_set(self) -> frozenset[int]:
        bits: set[int] = set()
        for start, count in self.ranges:
            bits.update(range(start, start + count))
        return frozenset(bits)

    def bits(self) -> Iterator[int]:
        """Absolute bit indices, ascending and without duplicates."""
        yield from sorted(self._bit_set())

    def overlaps(self, other: Mask) -> bool:
        """Whether any bit belongs to both masks."""
        return not self._bit_set().isdisjoint(other._bit_set())

    def is_empty(self) -> bool:
        """Whether the mask clears no bits at all."""
        return not any(count for _, count in self.ranges)

    def __len__(self) -> int:
        return len(self._bit_set())


class RecordCodec(ABC):
    """What a project's record layout means: the manufacturer's part.

    An ABC rather than a :class:`~typing.Protocol` on purpose. A
    protocol's methods do not exist at runtime for a dead-code checker
    to see, and the two abstract methods here are the contract every
    adopter must implement -- ``extra_mask`` and ``fx_bytes`` default to
    ``None`` because two of the three siblings have no such tier.
    """

    kinds: dict[str, KindSpec]

    @abstractmethod
    def name(self, record: bytes, kind: str) -> str:
        """The instrument's own name for one record, before any cleanup."""

    @abstractmethod
    def sound_mask(self, kind: str) -> Mask:
        """Bits ignored when deciding whether two records sound the same."""

    def extra_mask(self, kind: str) -> Mask | None:
        """Bits ignored only by the looser, remap/volatile lookup.

        ``None`` means this instrument has no such tier (ensqsqed's case).
        """
        return None

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        """The payload whose difference makes a duplicate FX-only.

        ``None`` means this instrument has no FX tier at all (also
        ensqsqed's case).
        """
        return None


def masked_sound(record: bytes, kind: str, codec: RecordCodec) -> bytes:
    """The record with the sound mask cleared, bit by bit.

    Nothing else is touched -- the sound bytes travel through unchanged,
    which is what makes the result a *sound* fingerprint rather than a
    name fingerprint. Clearing is byte-wise so that a mask can name any
    bit, not just whole bytes; the extra ``& 0xFF`` some callers use is
    redundant in Python, where a byte masked with a negative number is
    already back in range.
    """
    data = bytearray(record)
    for bit in codec.sound_mask(kind).bits():
        data[bit >> 3] &= ~(1 << (bit & 7))
    return bytes(data)


def sound_digest(record: bytes, kind: str, codec: RecordCodec) -> str:
    """SHA-256 hex of :func:`masked_sound` -- the duplicate checker's key."""
    return hashlib.sha256(masked_sound(record, kind, codec)).hexdigest()


def full_digest(record: bytes) -> str:
    """SHA-256 hex of the raw record, for exact-byte comparisons."""
    return hashlib.sha256(record).hexdigest()


def _kind_of(record: bytes, codec: RecordCodec) -> str:
    """The kind whose declared width matches ``record`` exactly.

    Tiering takes bare records because the callers that do have a kind
    also have the record, while the ones that do not -- a byte pair read
    off a device -- still need to be comparable. Matching on the exact
    width keeps the second argument simple. A codec with two kinds of
    the same width cannot be resolved this way and is refused rather
    than guessed at.
    """
    matches = [
        kind
        for kind, spec in codec.kinds.items()
        if spec.record_bytes == len(record)
    ]
    if len(matches) != 1:
        raise ValueError(
            f"cannot resolve a kind for a {len(record)}-byte record "
            f"({len(matches)} kinds match)"
        )
    return matches[0]


def tier(a: bytes, b: bytes, codec: RecordCodec) -> str:
    """The duplicate tier of two records of the same kind.

    ``"full"`` when the sound fingerprints match and the FX payloads
    agree (including both being absent); ``"fx-only"`` when the sound
    matches but the FX does not. A sound mismatch is not a tier at all:
    it means these are two different sounds, so raising is better than
    inventing a third string that no caller handles.
    """
    kind = _kind_of(a, codec)
    other = _kind_of(b, codec)
    if kind != other:
        raise ValueError(f"cannot tier different kinds: {kind} and {other}")
    if sound_digest(a, kind, codec) != sound_digest(b, kind, codec):
        raise ValueError("sounds differ; these records are not duplicates")
    return (
        "full"
        if codec.fx_bytes(a, kind) == codec.fx_bytes(b, kind)
        else "fx-only"
    )
