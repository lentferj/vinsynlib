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

**A mask is a fact about a record when the instrument says so.** Most
masks are constants of a kind, but part of one can move with the record:
in a nanosyned program, each sound block's keyboard/drum mode bit decides
whether its output field is one two-bit keyboard field or ten drum
fields, so a mask derived without the record would clear the wrong bits
silently. The digest paths therefore ask the record-aware spellings,
:meth:`RecordCodec.sound_mask_for` and :meth:`RecordCodec.extra_mask_for`,
whose defaults defer to the kind-only ``sound_mask`` and ``extra_mask``.
A static codec overrides nothing new; a record-dependent one overrides
only the ``_for`` forms and never has to guess what its records have not
told it.

**A tier is a comparison, not a stored column.** ensqsqed reserved a
``tier`` column and never needed it: the tier is only meaningful
relative to another row, and that other row changes with the query.
Computing it keeps the schema smaller and the answer honest.

**The store is the user's work, so it is a versioned SQLite file.** WAL
for crash safety, one lock-holding connection so a worker thread can read
it without taking the process down, and a ``user_version`` fence that
refuses a file this build cannot read rather than guessing at its columns.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, cast, runtime_checkable

from . import favorites

__all__ = [
    "DB_NAME",
    "MAX_RATING",
    "SCHEMA_VERSION",
    "TIER_TEXT",
    "Ask",
    "Bound",
    "ClearReport",
    "Decision",
    "DuplicateGroup",
    "DuplicatePolicy",
    "HiddenSounds",
    "ImportRun",
    "Insert",
    "KindSpec",
    "LibraryClearError",
    "Mask",
    "RecordCodec",
    "SelectionFilter",
    "Sidecar",
    "Skip",
    "SyxLibrary",
    "SyxMatch",
    "SyxRecord",
    "add_cli",
    "apply_policy",
    "bind",
    "clear_library",
    "default_path",
    "extra_digest",
    "full_digest",
    "masked_sound",
    "policy_of",
    "selection_of",
    "sound_digest",
    "tier",
]

#: Bumped when the schema changes. A newer file is refused rather than
#: guessed at; an older one is migrated only when its shape says exactly
#: whose file it was.
SCHEMA_VERSION = 1

#: What nanosyned's local store called its current schema before the
#: cutover. Its numbering counted its own releases -- 1 without the extra
#: digest, 2 adding it as ``remap_digest``, 3 recomputing every digest
#: under the routing-aware mask -- and never met this build's numbering,
#: so a file is recognised as nanosyned's by its shape, not its number
#: alone: a ``user_version`` of 3 plus the ``remap_digest`` column, which
#: only that store ever wrote.
_NANOSYNED_SCHEMA_VERSION = 3

#: The schema number the other adopters stamped on their own v1 stores.
#: It collides with this build's first release, so the number says only
#: "an older file"; the columns say whose. Every adopter v1 wrote the
#: shared record columns below and none of them wrote ``extra_digest``,
#: which is the shared module's addition -- that absence, not the number,
#: is what marks the shape as migratable.
_ADOPTER_V1_SCHEMA_VERSION = 1

#: The shared record columns every adopter v1 store carried, minus
#: ``extra_digest`` -- the one column the shared module added afterwards.
#: A superset is accepted on purpose: ensqsqed reserved an extra ``tier``
#: column, and a migration that demanded an exact set would refuse the very
#: file it was written for. The missing column is not the whole discriminator
#: any more: a v1 table has to carry the rest of the shared shape too, so an
#: unfinished or unrelated ``records`` table is refused rather than adopted
#: and then read as if its missing columns were empty text.
_ADOPTER_V1_REQUIRED_COLUMNS = frozenset(
    {
        "id",
        "kind",
        "record",
        "name",
        "name_key",
        "sound_digest",
        "full_digest",
        "source_kind",
        "source_path",
        "source_slot",
        "source_label",
        "imported_at",
        "favourite",
        "rating",
        "tags",
        "note",
        "active",
    }
)

#: The family's star scale, shared by annotations and filters.
MAX_RATING = 5

#: The library's filename, beside favorites.db in every sibling app.
DB_NAME = "sysex-library.db"

#: Every column, in the order :class:`SyxRecord` takes them.
_COLUMNS = (
    "id, kind, record, name, name_key, sound_digest, extra_digest, "
    "full_digest, source_kind, source_path, source_slot, source_label, "
    "imported_at, favourite, rating, tags, note, active"
)

#: The shared table, plus the queries this store actually makes: duplicate
#: lookup, name search, rating order and live rows. ``extra_digest`` is
#: nanosyned's ``remap_digest`` generalized -- the looser key over the bits a
#: unit rewrites itself, empty when a codec declares no extra mask. There is
#: deliberately no ``tier`` column: a tier relates two rows, see :func:`tier`.
_CREATE_RECORDS = """
CREATE TABLE IF NOT EXISTS records (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL,
    record       BLOB    NOT NULL,
    name         TEXT    NOT NULL DEFAULT '',
    name_key     TEXT    NOT NULL DEFAULT '',
    sound_digest TEXT    NOT NULL DEFAULT '',
    extra_digest TEXT    NOT NULL DEFAULT '',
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
)
"""

#: The extra-digest index, spelled once: the fresh-file script below and
#: the v3 migration, which rebuilds it under its shared name after
#: renaming nanosyned's column, must never drift apart.
_CREATE_KIND_EXTRA = (
    "CREATE INDEX IF NOT EXISTS records_kind_extra "
    "ON records (kind, extra_digest)"
)

#: Small metadata table for migration state that cannot live in a column
#: of ``records``: whether a v1 migration performed without a codec still
#: owes a digest repair. Created with ``IF NOT EXISTS`` so older files
#: that predate it survive, and written in the same transaction as the
#: migration that sets it.
_CREATE_LIBRARY_META = (
    "CREATE TABLE IF NOT EXISTS library_meta ("
    "key TEXT PRIMARY KEY, value TEXT)"
)

#: The table and its indexes, in one script for a fresh file.
_SCHEMA = (
    _CREATE_RECORDS
    + ";\n"
    + ";\n".join(
        (
            "CREATE INDEX IF NOT EXISTS records_kind_sound "
            "ON records (kind, sound_digest)",
            _CREATE_KIND_EXTRA,
            "CREATE INDEX IF NOT EXISTS records_name_key "
            "ON records (kind, name_key)",
            "CREATE INDEX IF NOT EXISTS records_rating "
            "ON records (rating DESC)",
            "CREATE INDEX IF NOT EXISTS records_active ON records (active)",
            _CREATE_LIBRARY_META,
        )
    )
    + ";"
)

#: A digest held by one row is a lookup key, not a duplicate group.
_MIN_GROUP = 2

#: Listing orders. Every order has a unique secondary key so two scans of
#: the same library agree, and none of these fragments ever comes from input.
_ORDERS = {
    "id": "id",
    "name": "name_key, id",
    "rating": "rating DESC, name_key, id",
    "added": "imported_at DESC, id DESC",
}


def _active_clause(*, inactive: bool, hidden_only: bool) -> str:
    """The ``active`` predicate for a row listing, or ``""`` for both.

    ``hidden_only`` wins over ``inactive``: asking for hidden rows alone
    means ``active = 0`` even when ``inactive`` is also true. Otherwise
    an inactive-inclusive listing filters nothing and a default listing
    keeps only active rows.
    """
    if hidden_only:
        return "active = 0"
    if not inactive:
        return "active = 1"
    return ""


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
    adopter must implement. The masks each come in two spellings: the
    kind-only form answers for every record of a kind, and the
    record-aware form (``sound_mask_for``, ``extra_mask_for``) is handed
    the record too. The digest paths only ever ask the record-aware
    form, whose defaults call the kind-only one -- so a codec with
    static masks overrides nothing new, and a codec whose masks move
    with the record overrides the ``_for`` spellings alone. ``fx_bytes``
    defaults to ``None`` because two of the three siblings have no FX
    tier, as ``extra_mask`` does for those with no remap one.

    A codec can also name the digest scheme its masks implement:
    ``digest_scheme`` is the scheme's name -- ``""`` means the codec
    implements none, so nothing is stamped into ``library_meta`` and
    no re-index is owed -- and ``digest_scheme_key`` is the
    ``library_meta`` key that scheme is stamped under.
    """

    kinds: dict[str, KindSpec]
    #: The name of the digest scheme the codec's masks implement; ""
    #: means "no scheme, never stamp or re-index".
    digest_scheme: str = ""
    #: The ``library_meta`` key the scheme is stamped under.
    digest_scheme_key: str = "digest_scheme"

    @abstractmethod
    def name(self, record: bytes, kind: str) -> str:
        """The instrument's own name for one record, before any cleanup."""

    @abstractmethod
    def sound_mask(self, kind: str) -> Mask:
        """Bits ignored when deciding whether two records sound the same.

        The static convenience form: one answer for the whole kind. The
        digest machinery never calls it directly -- it calls
        :meth:`sound_mask_for`, which defaults to this -- so a codec
        whose mask is record-dependent may raise here rather than guess
        a mode its records have not told it yet.
        """

    def sound_mask_for(self, record: bytes, kind: str) -> Mask:
        """The sound mask for one record.

        A mask can be a fact about a record, not merely a kind: part of
        it can sit where a mode bit inside the record puts it, and
        deriving it without the record would clear the wrong bits
        silently -- a drift no digest can survive, because the stored
        keys would no longer mean what the lookups ask. The default
        asks :meth:`sound_mask`, which serves every codec whose mask is
        the same for the whole kind.
        """
        return self.sound_mask(kind)

    def extra_mask(self, kind: str) -> Mask | None:
        """Bits ignored only by the looser, remap/volatile lookup.

        ``None`` means this instrument has no such tier (ensqsqed's
        case). Like :meth:`sound_mask`, this is the static convenience
        form; the looser lookup asks :meth:`extra_mask_for`.
        """
        return None

    def extra_mask_for(self, record: bytes, kind: str) -> Mask | None:
        """The extra mask for one record, or ``None`` for no looser tier.

        Symmetric with :meth:`sound_mask_for`: a remap region can be
        record-shaped too -- which bits the unit may rewrite depends on
        the same mode bits as the routing does -- and the default
        defers to the kind-only :meth:`extra_mask` for the static case.
        """
        return self.extra_mask(kind)

    def fx_bytes(self, record: bytes, kind: str) -> bytes | None:
        """The payload whose difference makes a duplicate FX-only.

        ``None`` means this instrument has no FX tier at all (also
        ensqsqed's case).
        """
        return None


def masked_sound(record: bytes, kind: str, codec: RecordCodec) -> bytes:
    """The record with the sound mask cleared, bit by bit.

    The mask is asked per record (:meth:`RecordCodec.sound_mask_for`):
    for most codecs it is a kind constant, but one whose routing bits
    sit where a mode bit puts them needs the record to say so, and the
    fingerprint is the wrong place to guess. Nothing else is touched --
    the sound bytes travel through unchanged, which is what makes the
    result a *sound* fingerprint rather than a name fingerprint. Clearing
    is byte-wise so that a mask can name any bit, not just whole bytes;
    the extra ``& 0xFF`` some callers use is redundant in Python, where a
    byte masked with a negative number is already back in range.
    """
    data = bytearray(record)
    for bit in codec.sound_mask_for(record, kind).bits():
        data[bit >> 3] &= ~(1 << (bit & 7))
    return bytes(data)


def sound_digest(record: bytes, kind: str, codec: RecordCodec) -> str:
    """SHA-256 hex of :func:`masked_sound` -- the duplicate checker's key."""
    return hashlib.sha256(masked_sound(record, kind, codec)).hexdigest()


def full_digest(record: bytes) -> str:
    """SHA-256 hex of the raw record, for exact-byte comparisons."""
    return hashlib.sha256(record).hexdigest()


def extra_digest(record: bytes, kind: str, codec: RecordCodec) -> str:
    """SHA-256 hex with the sound *and* extra masks cleared.

    The looser lookup key -- nanosyned's ``remap_digest``, generalized to
    whatever bits a codec says the unit rewrites itself. A codec with no
    extra mask has no looser key to offer, so this is an empty string
    rather than a second copy of :func:`sound_digest`: callers can then
    tell "no remap tier" from "a remap tier that matched". Where there is
    one, clearing both masks in the same bytearray keeps the extra key a
    strict weakening of the sound key -- a rename can never split a remap
    group. Both masks are asked per record, so a record-shaped remap
    region is read out of the record it belongs to.
    """
    extra = codec.extra_mask_for(record, kind)
    if extra is None:
        return ""
    data = bytearray(masked_sound(record, kind, codec))
    for bit in extra.bits():
        data[bit >> 3] &= ~(1 << (bit & 7))
    return hashlib.sha256(bytes(data)).hexdigest()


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


def tier(
    a: bytes, b: bytes, codec: RecordCodec, kind: str | None = None
) -> str:
    """The duplicate tier of two records of the same kind.

    ``"full"`` when the sound fingerprints match and the FX payloads
    agree (including both being absent); ``"fx-only"`` when the sound
    matches but the FX does not. A sound mismatch is not a tier at all:
    it means these are two different sounds, so raising is better than
    inventing a third string that no caller handles.

    A caller that already knows the kind passes it as ``kind`` and both
    records are tiered as that kind, with no width inference -- a codec
    may declare two kinds of the same width, which width alone cannot
    resolve but a supplied kind can. Without ``kind`` the kind is
    inferred from each record's exact width, and records resolving to
    different kinds are refused. With ``kind`` an unknown kind, or a
    record whose width is not that kind's declared width, is refused
    instead of being tiered under a kind it cannot belong to.
    """
    if kind is None:
        resolved = _kind_of(a, codec)
        other = _kind_of(b, codec)
        if resolved != other:
            raise ValueError(
                f"cannot tier different kinds: {resolved} and {other}"
            )
        kind = resolved
    else:
        spec = codec.kinds.get(kind)
        if spec is None:
            known = ", ".join(sorted(codec.kinds)) or "none"
            raise ValueError(
                f"unknown record kind {kind!r}; known kinds: {known}"
            )
        for record in (a, b):
            if len(record) != spec.record_bytes:
                raise ValueError(
                    f"cannot tier different kinds: a {kind} record is "
                    f"{spec.record_bytes} bytes, not {len(record)}"
                )
    if sound_digest(a, kind, codec) != sound_digest(b, kind, codec):
        raise ValueError("sounds differ; these records are not duplicates")
    return (
        "full"
        if codec.fx_bytes(a, kind) == codec.fx_bytes(b, kind)
        else "fx-only"
    )


# --- rows --------------------------------------------------------------------


@dataclass(frozen=True)
class SyxRecord:
    """One stored record and everything known about it."""

    id: int
    kind: str
    record: bytes
    name: str
    name_key: str
    sound_digest: str
    extra_digest: str
    full_digest: str
    source_kind: str
    source_path: str
    source_slot: int | None
    source_label: str
    imported_at: float
    favourite: bool
    rating: int
    tags: str
    note: str
    active: bool


def _to_record(row: sqlite3.Row) -> SyxRecord:
    """A row as a frozen value, with SQLite's integers made into booleans.

    The flags travel as 0/1 in the file, but every caller outside the store
    asks ``row.favourite``, not ``row.favourite != 0``. Converting here once
    keeps that lie in one place.
    """
    slot = row["source_slot"]
    return SyxRecord(
        id=int(row["id"]),
        kind=str(row["kind"]),
        record=bytes(row["record"]),
        name=str(row["name"]),
        name_key=str(row["name_key"]),
        sound_digest=str(row["sound_digest"]),
        extra_digest=str(row["extra_digest"]),
        full_digest=str(row["full_digest"]),
        source_kind=str(row["source_kind"]),
        source_path=str(row["source_path"]),
        source_slot=None if slot is None else int(slot),
        source_label=str(row["source_label"]),
        imported_at=float(row["imported_at"]),
        favourite=bool(row["favourite"]),
        rating=int(row["rating"]),
        tags=str(row["tags"]),
        note=str(row["note"]),
        active=bool(row["active"]),
    )


@dataclass(frozen=True)
class SyxMatch:
    """One stored row that duplicates an incoming record, and how closely.

    ``tier`` is ``"full"`` when the sound and the FX payload agree,
    ``"fx-only"`` when the sound agrees but the FX does not, and ``"remap"``
    when the only difference is in bits the codec says the unit rewrites
    itself. ``names_differ`` reports a label mismatch without treating a
    rename as a reason to call two sounds different.
    """

    row: SyxRecord
    tier: str
    names_differ: bool


@dataclass(frozen=True)
class DuplicateGroup:
    """Rows sharing one kind and sound digest, plus their survivor.

    ``others`` is in id order. :meth:`with_tiers` is where the stored rows
    are compared: grouping says which rows belong together, tiering says
    how unlike the survivor each one is.
    """

    digest: str
    kind: str
    best: SyxRecord
    others: tuple[SyxRecord, ...]

    def with_tiers(
        self, codec: RecordCodec
    ) -> tuple[tuple[SyxRecord, str], ...]:
        """Every member paired with its tier against ``best``, best first.

        The survivor is a full duplicate of itself by definition; each
        other row is tiered against it exactly as a lookup tiers an
        incoming record. The pairs keep ``others``' id order so two scans
        of the same library report the same shape. Tiering passes the
        group's own ``kind`` rather than re-deriving it from the record
        widths, which two kinds may share; a member whose stored kind
        differs from the group's is refused rather than tiered as the
        group's kind.
        """
        if self.best.kind != self.kind:
            raise ValueError(
                f"cannot tier different kinds: {self.kind} and "
                f"{self.best.kind}"
            )
        pairs: list[tuple[SyxRecord, str]] = [(self.best, "full")]
        for row in self.others:
            if row.kind != self.kind:
                raise ValueError(
                    f"cannot tier different kinds: {self.kind} and {row.kind}"
                )
            pairs.append(
                (
                    row,
                    tier(
                        self.best.record,
                        row.record,
                        codec,
                        kind=self.kind,
                    ),
                )
            )
        return tuple(pairs)


class HiddenSounds:
    """Hidden rows indexed by kind and sound digest, for a restore lookup.

    The codec is passed in rather than taken from a store, so the index is
    a plain value built from rows: each row is filed under its kind and
    the sound digest the codec computes for it. A row the codec cannot
    describe -- an undeclared kind, the wrong width or a digest that
    refuses the record -- is skipped silently rather than breaking the
    index for every other row. Each bucket keeps id order, and
    :meth:`find` returns a fresh list so callers cannot disturb it.
    """

    def __init__(
        self, rows: Sequence[SyxRecord], *, codec: RecordCodec
    ) -> None:
        self._codec = codec
        buckets: dict[tuple[str, str], list[SyxRecord]] = {}
        for row in rows:
            spec = codec.kinds.get(row.kind)
            if spec is None:
                continue
            if len(row.record) != spec.record_bytes:
                continue
            try:
                digest = sound_digest(row.record, row.kind, codec)
            except ValueError:
                continue
            buckets.setdefault((row.kind, digest), []).append(row)
        self._buckets = {
            key: sorted(bucket, key=lambda row: row.id)
            for key, bucket in buckets.items()
        }

    def __len__(self) -> int:
        """How many rows are indexed, skipped rows not counted."""
        return sum(len(bucket) for bucket in self._buckets.values())

    def find(
        self, record: bytes | Sequence[int], kind: str
    ) -> list[SyxRecord]:
        """The indexed hidden rows of ``kind`` with this sound, in id order.

        The lookup applies the same kind and width refusals as
        :meth:`SyxLibrary.insert_record`; a record the codec does not
        declare or one of the wrong width raises :class:`ValueError`
        rather than looking under a guessed kind. The returned list is
        new each call and empty when no hidden row matches.
        """
        codec = self._codec
        spec = codec.kinds.get(kind)
        if spec is None:
            raise ValueError(
                f"unknown record kind {kind!r}; "
                f"known kinds: {', '.join(sorted(codec.kinds))}"
            )
        data = bytes(record)
        if len(data) != spec.record_bytes:
            raise ValueError(
                f"a {kind} record is {spec.record_bytes} bytes, "
                f"not {len(data)}"
            )
        digest = sound_digest(data, kind, codec)
        return list(self._buckets.get((kind, digest), []))


def _survivor_key(row: SyxRecord) -> tuple[int, bool, float, int]:
    """Sort key naming a group's survivor: rating, favourite, age, id.

    Negating the rating makes a plain ``min`` pick the highest, and
    inverting the favourite flag makes it prefer the marked row. The last
    two fields are the deterministic tiebreaks.
    """
    return (-row.rating, not row.favourite, row.imported_at, row.id)


# --- duplicate policy --------------------------------------------------------


class DuplicatePolicy(Enum):
    """What an import or capture does when it meets a duplicate row.

    The values are the policy names the family's CLI flags and four-choice
    screen already use, so a caller can turn one of those choices into a
    policy without a translation table. Bypass is not "accept blindly" in
    the sense of hiding matches: it is "never ask, never skip", and a run
    with it in force simply does not look for matches.
    """

    BYPASS = "bypass"
    DISCARD_FULL = "discard-full"
    DISCARD_SOUND = "discard-sound"
    PER_HIT = "per-hit"


#: The family's wording for each tier, verbatim. A dialog composes this
#: with the row's name; keeping the sentence in one place is why the four
#: apps say the same thing about the same match.
TIER_TEXT: dict[str, str] = {
    "full": "100% duplicate (sound and FX identical)",
    "fx-only": "same sound, FX settings differ",
    "remap": "same program, sample references differ (unit ROM remap)",
}


@dataclass(frozen=True)
class Insert:
    """Store the incoming record: no hit needs a human decision."""


@dataclass(frozen=True)
class Skip:
    """Drop the incoming record because one automatic-policy hit it.

    ``match`` is the row that decided it, so a closing summary can name
    that row; ``reason`` is the sentence the user would otherwise have
    been shown.

    ``row`` is the *incoming* record the decision dropped, when the caller
    has it -- a walk does, :func:`apply_policy` alone does not. It is
    loosely typed on purpose: this module is device-agnostic and the row's
    type belongs to whichever browser is walking, so a consumer that wants
    the name and slot reads them from it and nobody here imports a UI
    class. It defaults to ``None`` so a decision made without one still
    builds the same object.
    """

    match: SyxMatch
    reason: str
    row: Any | None = None


@dataclass(frozen=True)
class Ask:
    """Hand the hits to the caller, which shows one question per hit.

    The list is a copy, so reusing a lookup list for the next record cannot
    change a decision already made.
    """

    matches: list[SyxMatch]


#: The three shapes a decision can take. A union of frozen values rather
#: than a tagged base class: callers branch on the shape they need, and a
#: type checker can see when one has been left out.
Decision = Insert | Skip | Ask


def _skip_reason(match: SyxMatch) -> str:
    """The sentence an automatic policy says it discarded, and why.

    An unknown tier is reported as itself rather than crashing a whole
    import on a label this build does not know. The rename warning is
    appended for any tier, the way the family's dialogs do: a silent
    rename is the surprise a user notices only after the run.
    """
    text = TIER_TEXT.get(match.tier, match.tier)
    if match.names_differ:
        text += "; names differ"
    return text


def apply_policy(matches: list[SyxMatch], policy: DuplicatePolicy) -> Decision:
    """The single decision a policy reaches about one incoming record.

    Bypass never asks and never skips, even if a caller hands it matches by
    mistake: a run with checking off passes none, and one stray lookup
    must not turn into a dialog. A remap hit is the same program with the
    unit's own ROM translation, so no automatic policy may discard it --
    under every checking policy it forces a question, even when another
    hit in the same list could have been dropped silently. The question
    covers the whole list, so the remap row cannot be lost behind a skip.

    Otherwise discard-full skips a ``full`` hit, discard-sound skips a
    ``full`` or ``fx-only`` hit, and per-hit asks about all of them. With
    no matches there is nothing to decide and the insert proceeds.
    """
    if not matches or policy is DuplicatePolicy.BYPASS:
        return Insert()
    if policy is DuplicatePolicy.PER_HIT or any(
        match.tier == "remap" for match in matches
    ):
        return Ask(list(matches))
    tiers = (
        ("full",)
        if policy is DuplicatePolicy.DISCARD_FULL
        else ("full", "fx-only")
    )
    for match in matches:
        if match.tier in tiers:
            return Skip(match, _skip_reason(match))
    return Insert()


class ImportRun:
    """The bookkeeping of one import or capture chain.

    Stopping mid-chain offers to keep or revert what the run has already
    written. Only rows recorded here (by id and identity) are ever
    deleted, so a row the run found already in the library cannot be lost
    by that offer. ``skipped`` and ``asked`` hold the decisions the caller
    reported, for the run's closing summary.
    """

    def __init__(self) -> None:
        self.inserted_ids: list[tuple[int, str]] = []
        self.skipped: list[Skip] = []
        self.asked: list[Ask] = []

    def record_insert(self, record_id: int, full_digest: str) -> None:
        """Remember a row this run wrote, for a later keep-or-revert.

        ``full_digest`` is the row's identity at insert time; revert only
        deletes the row if that identity still matches.
        """
        self.inserted_ids.append((record_id, full_digest))

    def revert(self, store: SyxLibrary) -> int:
        """Delete this run's rows only, and say how many were removed.

        A row already gone -- deleted outside this run -- is skipped rather
        than treated as a failed revert: the wanted end state already
        holds. A row whose identity no longer matches (e.g. replaced by
        another row reusing the id) is also skipped so the replacement is
        not deleted. Anything else propagates, so a half-finished revert
        is never reported as a clean one. Each entry is dropped from the
        ledger only once its row has been dealt with, so a failure
        mid-revert keeps exactly the unprocessed entries -- a second call
        retries those and is a no-op once every one has been dealt with.
        """
        reverted = 0
        for entry in list(self.inserted_ids):
            record_id, full_digest = entry
            try:
                row = store.get(record_id)
            except KeyError:
                self.inserted_ids.remove(entry)
                continue
            if row.full_digest != full_digest:
                self.inserted_ids.remove(entry)
                continue
            store.discard(record_id)
            reverted += 1
            self.inserted_ids.remove(entry)
        return reverted


# --- command line ------------------------------------------------------------


#: The family's wording for each policy flag, kept once so a canonical flag
#: and an adopter's alias cannot drift apart. argparse interpolates help
#: strings, so the literal percent is doubled here and prints once.
_POLICY_FLAG_NAMES: dict[DuplicatePolicy, str] = {
    DuplicatePolicy.BYPASS: "no-dupe-check",
    DuplicatePolicy.DISCARD_FULL: "discard-full",
    DuplicatePolicy.DISCARD_SOUND: "discard-sound",
}

_POLICY_HELP: dict[DuplicatePolicy, str] = {
    DuplicatePolicy.BYPASS: (
        "insert every source record, never checking for duplicates"
    ),
    DuplicatePolicy.DISCARD_FULL: (
        "silently skip records that are 100%% duplicates"
    ),
    DuplicatePolicy.DISCARD_SOUND: (
        "silently skip records that duplicate the sound, FX included or not"
    ),
}


def add_cli(
    parser: argparse.ArgumentParser,
    *,
    selection: bool = True,
    dry_run: bool = True,
    policy: bool = True,
    policy_aliases: Sequence[tuple[Sequence[str], DuplicatePolicy]] = (),
) -> None:
    """Put the family's ``db-*`` options on ``parser``, in family order.

    These are the flags the three browsers' database commands share: which
    file to open, whether to write at all, how to treat a duplicate, and --
    for the commands that *show* rows -- which rows to show. Adding them in
    one place is what keeps a listing and a send asking the same question
    the same way. ``--db`` is the one flag every command takes; the other
    three blocks are each emitted behind their own knob, and a knob turned
    off removes its block from the parser entirely -- a caller that leaves
    an option out gets no flag that is accepted and then quietly ignored.
    The rule is the same for all three knobs: no accepted-and-ignored
    flag, whatever the command could never act on.

    ``policy=False`` is for commands that never insert, so no duplicate
    policy could ever be consulted: a listing has no hit to ask about.
    The default keeps the trio on every command that stores records.

    ``dry_run=False`` is for commands that have no dry run to offer: a
    capture reads the device either way, so an accepted-and-ignored
    ``--dry-run`` would lie about what it did -- and for a command that
    owns a *different* ``--dry-run`` of its own, where the shared flag
    would not merely be ignored but collide at parser build. The default
    keeps the flag on every command that inserts on request.

    ``selection=False`` is for commands that only change rows by id: they
    get no filters that would have nothing to filter.

    ``policy_aliases`` lets an adopter keep a flag its own scripts already
    name while the library owns the policy. Each entry is ``(flags, target)``
    -- one or more option strings and the policy they select -- and every
    alias joins the *same* mutually exclusive group as the canonical trio,
    so ``--discard --no-dupe-check`` is refused by argparse instead of
    letting whichever flag parsed last silently win. The alias's help names
    the canonical flag it mirrors. An alias with no policy block to join is
    refused at parser build: an accepted-and-ignored spelling is exactly
    the trap this parameter exists to close.
    """
    parser.add_argument(
        "--db",
        default=None,
        metavar="PATH",
        help="the library file, instead of the default beside the favourites "
        "database",
    )
    if dry_run:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="list what would be inserted, and insert nothing; creates no "
            "library file",
        )
    if not policy:
        if policy_aliases:
            raise ValueError(
                "policy_aliases need a policy block; pass policy=True "
                "or drop the aliases"
            )
    else:
        policy_group = parser.add_mutually_exclusive_group()
        policy_group.add_argument(
            "--no-dupe-check",
            dest="dupe_policy",
            action="store_const",
            const=DuplicatePolicy.BYPASS.value,
            help=_POLICY_HELP[DuplicatePolicy.BYPASS],
        )
        policy_group.add_argument(
            "--discard-full",
            dest="dupe_policy",
            action="store_const",
            const=DuplicatePolicy.DISCARD_FULL.value,
            # argparse interpolates help strings, so the percent is doubled
            # here (in _POLICY_HELP) and prints once.
            help=_POLICY_HELP[DuplicatePolicy.DISCARD_FULL],
        )
        policy_group.add_argument(
            "--discard-sound",
            dest="dupe_policy",
            action="store_const",
            const=DuplicatePolicy.DISCARD_SOUND.value,
            help=_POLICY_HELP[DuplicatePolicy.DISCARD_SOUND],
        )
        for alias_flags, target in policy_aliases:
            policy_group.add_argument(
                *alias_flags,
                dest="dupe_policy",
                action="store_const",
                const=target.value,
                help=f"alias of --{_POLICY_FLAG_NAMES[target]}: "
                f"{_POLICY_HELP[target]}",
            )
    if not selection:
        return
    parser.add_argument(
        "--search",
        default=None,
        metavar="RE",
        help="show only records whose name matches RE, case-insensitively "
        "unless the pattern says otherwise (?-i:...)",
    )
    view = parser.add_mutually_exclusive_group()
    view.add_argument(
        "--favs",
        action="store_true",
        default=False,
        help="only favourites",
    )
    view.add_argument(
        "--non-favs",
        action="store_true",
        default=False,
        help="only non-favourites",
    )
    rating = parser.add_mutually_exclusive_group()
    rating.add_argument(
        "--rating-at-least",
        type=int,
        default=None,
        metavar="0-5",
        help="only rows rated this many stars or more",
    )
    rating.add_argument(
        "--rating-exactly",
        type=int,
        default=None,
        metavar="0-5",
        help="only rows rated exactly this many stars",
    )


def policy_of(args: argparse.Namespace) -> DuplicatePolicy:
    """The duplicate policy a parsed command line asks for.

    The three policy flags share one destination, so argparse has already
    refused a command line naming two of them. With none named, the family
    asks about each hit: silence is something the user chooses, not
    something an omitted flag decides for them.
    """
    value = getattr(args, "dupe_policy", None)
    if value is None:
        return DuplicatePolicy.PER_HIT
    return DuplicatePolicy(value)


@dataclass(frozen=True)
class SelectionFilter:
    """The row questions shared by the commands that show or send records.

    Each field is one question about a row; ``None`` means it was not asked.
    Keeping the combination as one value lets a listing, a browser and a
    send hand-off apply the same selection without each rebuilding the
    predicate.
    """

    search: str = ""
    favs: bool | None = None
    rating_at_least: int | None = None
    rating_equal: int | None = None
    # The compiled search, held so ``matches`` compiles once per filter
    # instead of once per row. Not part of the value: two filters with the
    # same questions are still equal, and it is not printed or passed on.
    _pattern: re.Pattern[str] | None = field(
        init=False, repr=False, compare=False, default=None
    )

    def __post_init__(self) -> None:
        if self.search:
            try:
                pattern = re.compile(self.search, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(
                    f"{self.search!r} is not a valid regular expression: {exc}"
                ) from exc
            object.__setattr__(self, "_pattern", pattern)

    def matches(self, record: SyxRecord) -> bool:
        """Whether one row answers every question this filter asks.

        Search is the store's own spelling: a regular expression read with
        :func:`re.search` against the real name alone -- tags and notes say
        something *about* a patch, not its name, and making them searchable
        would turn a note into a false hit. Matching is case-insensitive,
        as nanosyned's and x5ded's own stores spelled a search; a pattern
        that wants its case back says so inline (``(?-i:...)``). The
        pattern is compiled once, when the filter is built, and a pattern
        that does not compile is refused there -- a filter that failed
        quietly, or only on the tenth row, would make a listing or a
        delete lie about what it matched.
        """
        if self._pattern is not None and not self._pattern.search(record.name):
            return False
        return (
            (self.favs is None or self.favs == record.favourite)
            and (
                self.rating_at_least is None
                or record.rating >= self.rating_at_least
            )
            and (
                self.rating_equal is None or record.rating == self.rating_equal
            )
        )


def selection_of(args: argparse.Namespace) -> SelectionFilter:
    """The row filter described by a parsed command line.

    The favourite flags share one three-way answer, so a command line with
    neither says "both" rather than "no". An absent search becomes the
    empty pattern, which every name matches. The search is the store's
    regular-expression spelling, so a pattern that does not compile is
    refused here, before any row is read: the :class:`ValueError` names
    the pattern and the compiler's reason, and the command that builds
    its filter first therefore touches nothing.
    """
    favs: bool | None = None
    if getattr(args, "favs", False):
        favs = True
    elif getattr(args, "non_favs", False):
        favs = False
    return SelectionFilter(
        search=getattr(args, "search", None) or "",
        favs=favs,
        rating_at_least=getattr(args, "rating_at_least", None),
        rating_equal=getattr(args, "rating_exactly", None),
    )


# --- connection --------------------------------------------------------------


class _Result:
    """The rows of one statement, already fetched.

    Handing back a live cursor would let it be iterated after the lock is
    released, which is exactly the interleaving the lock exists to prevent.
    Everything is read inside the lock; what comes out is an ordinary list.
    """

    __slots__ = ("rowcount", "rows")

    def __init__(self, rows: list[Any], rowcount: int) -> None:
        self.rows = rows
        self.rowcount = rowcount

    def fetchone(self) -> Any | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[Any]:
        return self.rows

    def __iter__(self) -> Iterator[Any]:
        return iter(self.rows)


class _LockedConnection:
    """A SQLite connection usable from more than one thread.

    SQLite refuses cross-thread use by default, and that default is a silent
    mine in a Textual application: the store opens on the main thread and a
    background worker that so much as counts rows raises out of the worker.
    One lock, held across each statement *and its fetch*, makes the next
    worker find the database safe rather than fatal. Re-entrant, so a
    statement inside :meth:`transaction` takes the lock again harmlessly.
    """

    def __init__(self, path: str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._closed = False
        # Nesting depth of active transactions on this connection. Zero means
        # no transaction is open; the outermost context commits or rolls back
        # the whole thing, while nested ones use savepoints so an inner
        # failure can be contained without leaking partial writes.
        self._tx_depth = 0

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> _Result:
        with self._lock:
            cursor = self._db.execute(sql, parameters)
            return _Result(cursor.fetchall(), cursor.rowcount)

    def script(self, sql: str) -> None:
        with self._lock:
            self._db.executescript(sql)

    def commit(self) -> None:
        with self._lock:
            self._db.commit()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a block as one transaction, rolling back on any exception.

        Transactions nest safely. The outermost context is the only one that
        commits or rolls the whole transaction back; a nested context uses a
        SAVEPOINT, so an exception inside it rolls back only that inner work
        and can be caught by the caller without leaking partial writes into
        the still-open outer transaction. The RLock stays re-entrant, so a
        statement issued inside a transaction takes the lock again harmlessly.
        """
        with self._lock:
            outer = self._tx_depth == 0
            self._tx_depth += 1
            savepoint = f"sp_{self._tx_depth}"
            if outer:
                # Start a real transaction so nested savepoints (and the
                # writes made inside them) stay part of this one context
                # instead of each committing on release.
                self._db.execute("BEGIN")
            else:
                self._db.execute(f"SAVEPOINT {savepoint}")
            try:
                yield
            except BaseException:
                if outer:
                    self._db.rollback()
                else:
                    self._db.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self._db.execute(f"RELEASE SAVEPOINT {savepoint}")
                self._tx_depth -= 1
                raise
            if outer:
                self._db.commit()
            else:
                self._db.execute(f"RELEASE SAVEPOINT {savepoint}")
            self._tx_depth -= 1

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._db.close()
            self._closed = True


# --- store -------------------------------------------------------------------


def default_path(app_name: str) -> str:
    """Where an application's sysex library lives, beside its favourites.

    Every sibling keeps the library next to its favourites database, so the
    application name is the only fact needed to find both. The name is
    supplied by the caller -- a shared library cannot know which browser is
    using it, and guessing "vinsynlib" would put one app's library in
    another's data directory. Use :func:`bind` to carry the name around.
    """
    return os.path.join(favorites.data_dir(app_name), DB_NAME)


def _records_columns(db: _LockedConnection) -> set[str]:
    """The ``records`` table's column names, read from the stored schema.

    The fence asks this rather than assuming: a ``user_version`` number
    alone cannot tell one store's file from another's, but the columns
    the table actually carries can. ``PRAGMA table_info`` takes no bound
    parameter, and the table is this module's own constant, so the
    statement is a literal.
    """
    rows = db.execute("PRAGMA table_info(records)")
    return {str(row["name"]) for row in rows}


class SyxLibrary:
    """A SQLite library of stored records, in its own file.

    ``path`` is required, and deliberately so: this module is shared by
    several browsers and cannot know which one's data directory to use.
    :func:`bind` carries an application name for callers that want the
    conventional path, while ``":memory:"`` opens a throwaway store with
    no application name at all. A missing parent directory is created,
    ``:memory:`` is the one path that creates nothing, and a file written by
    a different schema is refused rather than migrated by guesswork.

    ``codec`` is the manufacturer's half of the contract: the store owns the
    annotations and the digests, but only the codec knows a record's width,
    its name and its mask. It is optional because opening a file to inspect
    or migrate it needs no codec, and :meth:`insert_record` refuses to guess
    one when it does.
    """

    def __init__(
        self, path: str | None = None, *, codec: RecordCodec | None = None
    ) -> None:
        if path is None:
            raise ValueError(
                "SyxLibrary needs a path: pass path= (use ':memory:' for a "
                "throwaway store), or use bind(app_name, codec).store() / "
                "default_path(app_name) to get the path beside the "
                "application's favorites database"
            )
        self.path = path
        self.codec = codec
        self._closed = False
        if self.path != ":memory:":
            os.makedirs(
                os.path.dirname(os.path.abspath(self.path)), exist_ok=True
            )
        self._db = _LockedConnection(self.path)
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._migrate()
            self._ensure_digest_scheme()
        except BaseException:
            self._db.close()
            raise

    def _migrate(self) -> None:
        """Create a fresh schema, migrate one we recognise, or refuse.

        ``user_version`` lives in the database header, so it is there to
        be read even when the table itself is missing. It is read *before*
        any DDL: the point of the fence is that a file this build cannot
        read is never written to.

        Two numberings meet here, and they are not one sequence. This
        build's own schema is 1, the shared store's first release;
        nanosyned's store numbered its own releases, ending at 3. The
        numbers collide, so a file is told from another by its columns,
        read before anything is written: a shared file carries
        ``extra_digest``, and nanosyned's current shape carries
        ``remap_digest``, the column only that store ever wrote. A
        ``user_version`` of 3 can only be nanosyned's -- this build has
        never written one -- but the column is what confirms it.

        A file at nanosyned's 3 is migrated in one transaction
        (:meth:`_migrate_nanosyned_v3`). The other adopters' v1 stores
        are migrated too (:meth:`_migrate_adopter_v1`), and *they* are
        why the columns, not the number, are the reader: their v1 stamp
        is this build's own 1, and only the missing ``extra_digest``
        column says the file predates the shared module.

        nanosyned's own v1 wrote exactly that same shape, so the columns
        cannot tell the two apart -- and its v1 digests were computed
        before routing left the sound mask, which is why its v3 release
        backfilled them. The migration therefore does not trust the
        stored keys blindly: with a codec in hand it recomputes every
        digest through it, inside the same transaction as the column
        addition. That recompute is the identity for an adopter whose
        codec already agrees with its file, and the repair for a stale
        nanosyned file; the same call covers both because the file
        cannot be asked which it is. Opened without a codec, the shape is
        still adopted and the stored digests are trusted, because a
        codec-less open can neither tell whose file it is nor recompute
        anything -- opening it once with the codec is the repair.

        Everything else this build did not write is refused. nanosyned's
        v2 is the number-ahead case: 2 is past this build's 1, and its
        ``remap_digest`` column would keep it out of the v1 branch even
        if it were not, so the newer-file refusal stands.

        The version can also say nothing at all. A fresh file is empty,
        so a zero stamp over a ``records`` table is not a fresh file --
        it is somebody's table this build did not write, nanosyned's
        remap shape being the case that exists in the wild. Refusing it
        is the shape rule the rest of this fence already runs, applied
        where the number alone would mislead: the marker column is the
        reader and the version number picks the migration, so a table
        the migration does not know is refused before anything is
        written. The fresh-file script is what makes the refusal
        necessary rather than tidy: it runs statement by statement in
        autocommit, so over a foreign table it would leave whatever it
        managed first committed on the file before dying on a column
        that is not there.
        """
        row = self._db.execute("PRAGMA user_version").fetchone()
        current = int(row[0]) if row is not None else 0
        columns = _records_columns(self._db)
        if current == _NANOSYNED_SCHEMA_VERSION and "remap_digest" in columns:
            self._migrate_nanosyned_v3()
            return
        if current == SCHEMA_VERSION and "extra_digest" in columns:
            # This build's own file: repair anything missing and go.
            self._db.script(_SCHEMA)
            self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._repair_pending_digests()
            self._db.commit()
            return
        if current > SCHEMA_VERSION:
            # Unrecognized v3 lands here too: numerically ahead of this
            # build's 1, and without the marker column that would make it
            # nanosyned's. Refusing it is what leaves the migration above
            # the only path a v3 file can take.
            raise RuntimeError(
                f"{self.path} was written by a newer sysex library "
                f"(schema {current}, this build understands "
                f"{SCHEMA_VERSION}). Refusing to touch it rather than risk "
                "dropping columns it has and this does not."
            )
        if (
            current == _ADOPTER_V1_SCHEMA_VERSION
            and "extra_digest" not in columns
            and "remap_digest" not in columns
            and columns >= _ADOPTER_V1_REQUIRED_COLUMNS
        ):
            self._migrate_adopter_v1()
            return
        if current:
            raise NotImplementedError(
                f"{self.path} has schema {current}, which this build does "
                f"not recognise as an older shape of its own (it writes "
                f"{SCHEMA_VERSION}). The adopters' v1 shape is recognised "
                "by its columns, not its number: a records table carrying "
                "the shared record columns and no extra_digest is migrated; "
                "this file's columns are not that shape, so it is refused "
                "rather than guessed at."
            )
        if columns and "extra_digest" not in columns:
            # A versionless file over a table this build did not write.
            # Every branch above has had its say: the number is not
            # ahead of this build's and not one of the older shapes it
            # refuses by number, so 0 is all it says -- and 0 is what a
            # stamp-less file carries. The columns are the reader here:
            # a table without this build's marker gets the refusal, not
            # a schema script written over it.
            if "remap_digest" in columns:
                shape = (
                    "remap_digest, nanosyned's own marker, stands where "
                    "extra_digest would"
                )
            else:
                shape = "its columns are not this build's"
            raise RuntimeError(
                f"{self.path} has a records table but no schema stamp "
                f"(user_version 0): {shape}. This build writes schema "
                f"{SCHEMA_VERSION} and migrates the remap shape at "
                f"{_NANOSYNED_SCHEMA_VERSION}; this numbering is not one "
                "it knows. Refusing to touch the file rather than write "
                "schema over it."
            )
        self._db.script(_SCHEMA)
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._db.commit()

    def _migrate_nanosyned_v3(self) -> None:
        """Rename nanosyned's store into the shared schema, in one piece.

        nanosyned's v3 releases wrote the extra digest under the name
        ``remap_digest`` and stamped their file 3. The digests are strings
        the store only ever compares, and the codec that produces them is
        project-side, so the migration rewrites the *shape* and never
        recomputes a value: the column is renamed to ``extra_digest``,
        nanosyned's ``records_kind_remap`` index is dropped, the shared
        ``records_kind_extra`` is built in its place, and the shared
        ``user_version`` is stamped. ``RENAME COLUMN`` re-points the old
        index's definition at the new column name, but an index keeps its
        own name through a rename -- so it is dropped and rebuilt under
        the shared one. The other four indexes already carry the shared
        names and definitions; nothing needs to move for them.

        All of it is one transaction: the migration context opens it (with
        an explicit BEGIN, since DDL and PRAGMA take no implicit one), so a
        step that fails rolls the whole rename back and the file is left
        byte for byte as it was read.

        ``RENAME COLUMN`` needs SQLite 3.25 or newer (3.35 is where
        ``DROP COLUMN`` lands, which this migration does not need). The
        runtimes that run this code ship 3.40. A runtime older than 3.25
        would need the honest column-rebuild fallback -- create the shared
        ``records`` table under a new name, ``INSERT ... SELECT`` the rows
        over with the rename, drop the old table, rename -- which is
        deliberately not written dead here.

        nanosyned's table declares ``kind`` with a ``DEFAULT 'program'``
        where the shared one has none. Every write this store makes
        supplies ``kind`` explicitly, so the default is unreachable, and
        the table is renamed in place rather than rebuilt to lose it.
        """
        with self._db.transaction():
            self._db.execute(
                "ALTER TABLE records "
                "RENAME COLUMN remap_digest TO extra_digest"
            )
            self._db.execute("DROP INDEX IF EXISTS records_kind_remap")
            self._db.execute(_CREATE_KIND_EXTRA)
            self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _migrate_adopter_v1(self) -> None:
        """Add the one shared column, and repair digests when a codec is here.

        The adopters -- ensqsqed today, x5ded later -- numbered their own
        store 1 and wrote the shared record columns under that stamp. The
        shared module then added a second, looser digest column,
        ``extra_digest``, for the bits a unit rewrites itself. Their v1
        files predate that column and have no remap tier at all, so the
        migration adds it empty, builds the index the column exists for,
        and stamps the shared version. An empty ``extra_digest`` is the
        honest value, not a placeholder -- it is exactly what
        :func:`extra_digest` returns for a codec with no extra mask, and
        the looser lookup is skipped for such a codec, so no row is
        hidden by the empty key.

        The shape is also nanosyned's v1, column for column, so the fence
        cannot tell a stale file from a valid one: nanosyned's v1 digests
        were hashed before routing bits joined the sound mask, and its
        own v3 release backfilled them for that reason. Trusting the
        stored strings would adopt such a file with keys that no
        routing-aware lookup can find, splitting its duplicates silently.
        When ``self.codec`` is present, every row's ``sound_digest``,
        ``extra_digest`` and ``full_digest`` is therefore recomputed
        through the module's own digest functions in the same transaction
        as the ``ALTER``. For an adopter whose codec is the one that
        wrote its file this is the identity -- the same mask over the
        same bytes -- so the existing files' values do not move; for a
        stale file it is the repair. A row whose ``kind`` the codec does
        not declare is refused whole before any DDL runs: the recompute
        has no mask to ask for that record, and adopting it would be the
        silent corruption this branch exists to prevent.

        With ``self.codec`` absent the migration is shape-only, as it
        always was: a codec-less open cannot tell whose v1 file it is,
        so the stored digests are trusted as the adopter codec's own.
        Opening the file once with the codec is what repairs them.

        Every other column is left alone, and so is every row value the
        digests are not derived from, including ensqsqed's reserved
        ``tier`` column: it was never written and is not read, but
        dropping a column is a rewrite this migration has no reason to
        make. The four indexes the adopters already spelled with the
        shared names need no move; only ``records_kind_extra`` is new.

        All of it is one transaction. ``ALTER TABLE`` and a ``PRAGMA`` are
        DDL, for which sqlite3 opens no implicit transaction, so the
        migration context opens it explicitly: a failure after the ``ALTER``
        leaves the file byte for byte as it was read, rather than half
        migrated. The kind check runs before that transaction, so a
        refusal writes nothing at all.
        """
        codec = self.codec
        rows: list[tuple[int, str, bytes]] = []
        if codec is not None:
            rows = [
                (int(row["id"]), str(row["kind"]), bytes(row["record"]))
                for row in self._db.execute(
                    "SELECT id, kind, record FROM records ORDER BY id"
                )
            ]
            for record_id, kind, _record in rows:
                if kind not in codec.kinds:
                    raise RuntimeError(
                        f"{self.path} holds record {record_id} of kind "
                        f"{kind!r}, which this codec does not declare "
                        f"(known kinds: {', '.join(sorted(codec.kinds))}). "
                        "Refusing to migrate the file rather than recompute "
                        "its digests with a mask that does not describe it."
                    )
        with self._db.transaction():
            self._db.execute(
                "ALTER TABLE records "
                "ADD COLUMN extra_digest TEXT NOT NULL DEFAULT ''"
            )
            self._db.execute(_CREATE_KIND_EXTRA)
            self._db.execute(_CREATE_LIBRARY_META)
            if codec is not None:
                for record_id, kind, record in rows:
                    self._db.execute(
                        "UPDATE records SET sound_digest = ?, "
                        "extra_digest = ?, full_digest = ? WHERE id = ?",
                        (
                            sound_digest(record, kind, codec),
                            extra_digest(record, kind, codec),
                            full_digest(record),
                            record_id,
                        ),
                    )
            else:
                self._db.execute(
                    "INSERT INTO library_meta (key, value) VALUES (?, ?)",
                    ("digest_repair_pending", "1"),
                )
            self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _repair_pending_digests(self) -> None:
        """Recompute digests when a codec-less migration left them pending.

        Runs only when ``library_meta`` says the repair is still owed and a
        codec is in hand. Validates every kind before writing, so an
        unknown kind refuses the file without touching it, and clears the
        marker once the repair lands. A codec-less open leaves the marker
        in place.
        """
        if self.codec is None:
            return
        pending_key = "digest_repair_pending"
        row = self._db.execute(
            "SELECT 1 FROM library_meta WHERE key = ?", (pending_key,)
        ).fetchone()
        if row is None:
            return
        codec = self.codec
        repair_rows = [
            (int(r["id"]), str(r["kind"]), bytes(r["record"]))
            for r in self._db.execute(
                "SELECT id, kind, record FROM records ORDER BY id"
            )
        ]
        for record_id, kind, _record in repair_rows:
            if kind not in codec.kinds:
                raise RuntimeError(
                    f"{self.path} holds record {record_id} of kind "
                    f"{kind!r}, which this codec does not declare "
                    f"(known kinds: "
                    f"{', '.join(sorted(codec.kinds))}). "
                    "Refusing to repair its digests rather than recompute "
                    "them with a mask that does not describe it."
                )
        with self._db.transaction():
            for record_id, kind, record in repair_rows:
                self._db.execute(
                    "UPDATE records SET sound_digest = ?, "
                    "extra_digest = ?, full_digest = ? WHERE id = ?",
                    (
                        sound_digest(record, kind, codec),
                        extra_digest(record, kind, codec),
                        full_digest(record),
                        record_id,
                    ),
                )
            self._db.execute(
                "DELETE FROM library_meta WHERE key = ?", (pending_key,)
            )

    def _ensure_digest_scheme(self) -> None:
        """Stamp the codec's digest scheme, re-indexing when it changes.

        A codec names the scheme its masks implement
        (:attr:`RecordCodec.digest_scheme`) and the
        ``library_meta`` key that scheme is stamped under
        (:attr:`RecordCodec.digest_scheme_key`). When the stored
        scheme already equals the codec's, nothing is owed. Otherwise
        the scheme is stamped under the codec's key, and the rows
        are re-indexed first when the library holds any -- a scheme
        change can move every digest, so every row's three digests
        are recomputed with this codec before the new scheme is
        recorded.

        A file migrated from nanosyned's v3 has no
        ``library_meta`` table, so the table's create statement runs
        first; it is ``IF NOT EXISTS`` and is a no-op on files that
        already have it.
        """
        codec = self.codec
        if codec is None or not codec.digest_scheme:
            return
        # A migrated file may predate the metadata table.
        self._db.execute(_CREATE_LIBRARY_META)
        row = self._db.execute(
            "SELECT value FROM library_meta WHERE key = ?",
            (codec.digest_scheme_key,),
        ).fetchone()
        if row is not None and str(row[0]) == codec.digest_scheme:
            return
        with self._db.transaction():
            probe = self._db.execute(
                "SELECT 1 FROM records LIMIT 1"
            ).fetchone()
            if probe is not None:
                # The scheme changed, so the stored digests may no
                # longer be what this codec computes.
                self.reindex()
            self._db.execute(
                "INSERT OR REPLACE INTO library_meta (key, value) "
                "VALUES (?, ?)",
                (codec.digest_scheme_key, codec.digest_scheme),
            )

    # --- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        """Commit pending work and close; safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        try:
            self._db.commit()
        finally:
            self._db.close()

    def __enter__(self) -> SyxLibrary:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """Run a multi-row operation under the lock, committed once.

        Safe to nest: an inner ``transaction()`` (including those entered by
        the public writing methods such as :meth:`insert_record`) uses a
        savepoint and commits only at the outermost boundary, so an exception
        in an outer block rolls back the inner writes too. Rollback on
        exception is preserved at every level.
        """
        with self._db.transaction():
            yield

    # --- writing -------------------------------------------------------------

    def _require_codec(self, action: str = "using records") -> RecordCodec:
        """The codec a record-level operation needs, refused when absent."""
        if self.codec is None:
            raise ValueError(
                "this library has no codec; pass codec= to SyxLibrary "
                f"before {action}"
            )
        return self.codec

    def _codec_for_insert(self) -> RecordCodec:
        """The codec an insert needs, refused clearly when absent."""
        return self._require_codec("inserting records")

    def insert_record(  # noqa: PLR0913 -- the provenance is the signature
        self,
        record: bytes | Sequence[int],
        *,
        kind: str,
        source_kind: str = "",
        source_path: str = "",
        source_slot: int | None = None,
        source_label: str = "",
        name: str | None = None,
        favourite: bool = False,
        rating: int = 0,
        tags: str = "",
        note: str = "",
    ) -> int:
        """Store one record of ``kind`` and return its new row id.

        The kind and the record's width are validated first, against the
        codec's own ``KindSpec``: a record is exactly one declared width or
        it is not that kind. A derived name is the instrument's own and is
        only ``rstrip``-ed, so a name centred on the unit keeps its leading
        spaces; a human-supplied name is stripped at both ends. The
        annotators never touch either; :meth:`set_record` recomputes them,
        and only when the record bytes themselves are replaced.
        ``name_key`` is the lower-case form of
        what is stored, which is what display groups on.

        The annotation fields default to an unmarked row. A device capture
        passes the slot's current favourite entry, so the library keeps a
        copy of the annotations the main browser already had -- a one-time
        copy, not a link between two stores.
        """
        codec = self._codec_for_insert()
        spec = codec.kinds.get(kind)
        if spec is None:
            raise ValueError(
                f"unknown record kind {kind!r}; "
                f"known kinds: {', '.join(sorted(codec.kinds))}"
            )
        data = bytes(record)
        if len(data) != spec.record_bytes:
            raise ValueError(
                f"a {kind} record is {spec.record_bytes} bytes, "
                f"not {len(data)}"
            )
        if not 0 <= rating <= MAX_RATING:
            raise ValueError(
                f"rating {rating} for a new record is outside 0-{MAX_RATING}"
            )
        if name is None:
            label = codec.name(data, kind).rstrip()
        else:
            label = name.strip()
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO records "
                "(kind, record, name, name_key, sound_digest, extra_digest, "
                " full_digest, source_kind, source_path, source_slot, "
                " source_label, imported_at, favourite, rating, tags, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    kind,
                    data,
                    label,
                    label.lower(),
                    sound_digest(data, kind, codec),
                    extra_digest(data, kind, codec),
                    full_digest(data),
                    source_kind,
                    source_path,
                    source_slot,
                    source_label,
                    time.time(),
                    1 if favourite else 0,
                    rating,
                    tags,
                    note,
                ),
            )
            row = self._db.execute(
                "SELECT last_insert_rowid() AS id"
            ).fetchone()
        if row is None:  # pragma: no cover -- the insert just ran
            raise RuntimeError("sysex library lost the row it just wrote")
        return int(row[0])

    def set_record(
        self,
        record_id: int,
        record: bytes | Sequence[int],
        *,
        kind: str | None = None,
        name: str | None = None,
    ) -> None:
        """Replace one row's record bytes and recompute everything derived.

        A byte-level rewrite -- nanosyned's Main-output compatibility pass
        is the caller that asked for this -- changes what a row *holds*
        without changing what it *is*: the kind, the provenance and the
        annotations all stay, while the name, ``name_key`` and the three
        digests are computed from the new bytes exactly as
        :meth:`insert_record` would have stored them. Recomputing, rather
        than leaving the old columns standing, is what keeps a rewritten
        row findable: a digest is a lookup key, and a key left over from
        the old bytes hides the row from every lookup that asks the new
        ones -- and the opposite edit, a rewrite that skips the update,
        would leave the store answering questions about bytes it no
        longer has.

        ``kind`` is the row's own by default; naming another kind is
        refused, because a rewrite does not convert a row between record
        shapes. ``name`` overrides the derived one, spelled the way
        :meth:`insert_record` spells it: derived names keep their leading
        centring, human ones are stripped at both ends. The checks run in
        one transaction with the update, so a missing id (:class:`KeyError`)
        or an invalid width or kind (:class:`ValueError`) leaves the row
        byte for byte as it was.
        """
        codec = self._require_codec("rewriting records")
        data = bytes(record)
        with self._db.transaction():
            stored = self.get(record_id)  # KeyError when the id is missing
            effective = stored.kind if kind is None else kind
            if kind is not None and kind != stored.kind:
                raise ValueError(
                    f"record {record_id} is a {stored.kind!r}; set_record "
                    f"rewrites its bytes, not its kind (asked for {kind!r})"
                )
            spec = codec.kinds.get(effective)
            if spec is None:
                raise ValueError(
                    f"unknown record kind {effective!r}; "
                    f"known kinds: {', '.join(sorted(codec.kinds))}"
                )
            if len(data) != spec.record_bytes:
                raise ValueError(
                    f"a {effective} record is {spec.record_bytes} bytes, "
                    f"not {len(data)}"
                )
            if name is None:
                label = codec.name(data, effective).rstrip()
            else:
                label = name.strip()
            self._db.execute(
                "UPDATE records SET record = ?, name = ?, name_key = ?, "
                "sound_digest = ?, extra_digest = ?, full_digest = ? "
                "WHERE id = ?",
                (
                    data,
                    label,
                    label.lower(),
                    sound_digest(data, effective, codec),
                    extra_digest(data, effective, codec),
                    full_digest(data),
                    record_id,
                ),
            )

    def discard(
        self, record_id: int, *, merge_into: int | None = None
    ) -> None:
        """Hard-delete one row, folding its annotations into a survivor.

        Without a survivor this is a plain delete of the one row the
        caller named, and a missing id there is a :class:`KeyError`. With
        one, the survivor keeps the higher rating, becomes a favourite if
        either row was, and takes the discarded tags, note and earlier
        ``imported_at`` only where it has none of its own -- tags are
        never concatenated, the survivor's list wins when it has one. Its
        record and therefore its digests are untouched: a merge is an
        annotation operation, not a rewrite of the sound.

        Both ids must exist and differ, or nothing is deleted. With a
        merge requested, either id missing is :class:`ValueError` naming
        the id -- the merge is refused whole, not half-done, and the
        caller can put the row that was wrong in front of the user. A
        plain delete of a missing id stays a :class:`KeyError`: there the
        caller asked for that one row, so the miss is reported as a miss.
        """
        if merge_into is not None and merge_into == record_id:
            raise ValueError(
                f"cannot merge record {record_id} into itself; "
                "that would discard the row it merges into"
            )
        with self._db.transaction():
            if merge_into is None:
                # Existence check only: the caller named one specific row
                # to delete, so a miss there is reported as a KeyError.
                self.get(record_id)
            else:
                doomed = self._row_or_refuse(record_id, role="discard")
                survivor = self._row_or_refuse(merge_into, role="merge into")
                self._db.execute(
                    "UPDATE records SET rating = ?, favourite = ?, tags = ?, "
                    "note = ?, imported_at = ? WHERE id = ?",
                    (
                        max(survivor.rating, doomed.rating),
                        1 if survivor.favourite or doomed.favourite else 0,
                        survivor.tags or doomed.tags,
                        survivor.note or doomed.note,
                        min(survivor.imported_at, doomed.imported_at),
                        survivor.id,
                    ),
                )
            self._db.execute("DELETE FROM records WHERE id = ?", (record_id,))

    def _row_or_refuse(self, record_id: int, *, role: str) -> SyxRecord:
        """One merge row, refused by id when the library does not have it.

        The refusal carries the id and the row's role in the merge, so
        either half missing reads as the same ValueError to the caller.
        """
        try:
            return self.get(record_id)
        except KeyError as exc:
            raise ValueError(
                f"no library record with id {record_id} to {role}"
            ) from exc

    def reindex(self) -> int:
        """Recompute every row's digests with the store's codec.

        The three digest columns of every row -- hidden ones too --
        are rewritten from the row's own bytes through the module's
        :func:`sound_digest`, :func:`extra_digest` and
        :func:`full_digest`, with the store's codec. Nothing else
        changes: the name, ``name_key``, annotations, ``active``
        and ``imported_at`` are not re-derived, so this is a digest
        re-index and not a rewrite -- it never calls
        :meth:`set_record`.

        A row whose kind the codec does not declare is refused
        before any row is written, and the refusal names the record
        id and the kind. Without a codec the usual codec refusal is
        raised. The updates run in one transaction, and the return
        is how many rows were visited.
        """
        codec = self._require_codec("re-indexing records")
        with self._db.transaction():
            rows = [
                (int(row["id"]), str(row["kind"]), bytes(row["record"]))
                for row in self._db.execute(
                    "SELECT id, kind, record FROM records ORDER BY id"
                )
            ]
            for record_id, kind, _record in rows:
                if kind not in codec.kinds:
                    raise ValueError(
                        f"record {record_id} has kind {kind!r}, "
                        "which this codec does not declare"
                    )
            for record_id, kind, record in rows:
                self._db.execute(
                    "UPDATE records SET sound_digest = ?, "
                    "extra_digest = ?, full_digest = ? WHERE id = ?",
                    (
                        sound_digest(record, kind, codec),
                        extra_digest(record, kind, codec),
                        full_digest(record),
                        record_id,
                    ),
                )
        return len(rows)

    def clear_records(self) -> int:
        """Delete every record row and report how many were deleted.

        Active and hidden rows are both deleted. The schema, its
        indexes and ``library_meta`` are untouched, so the store's
        own bookkeeping for the caller survives the clear.
        """
        with self._db.transaction():
            result = self._db.execute("DELETE FROM records")
        return int(result.rowcount)

    # --- reading -------------------------------------------------------------

    def get(self, record_id: int) -> SyxRecord:
        """One row by id, soft-hidden or not; a missing id is a KeyError."""
        row = self._db.execute(
            # The column list is a module constant; only the id is a value.
            f"SELECT {_COLUMNS} FROM records WHERE id = ?",  # noqa: S608
            (record_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"no library record with id {record_id}")
        return _to_record(row)

    def find_matches(
        self, record: bytes | Sequence[int], kind: str | None = None
    ) -> list[SyxMatch]:
        """Active rows that duplicate ``record``, by id.

        With no ``kind`` the codec resolves it from the record's exact
        width; an ambiguous or unknown width is refused rather than
        guessed at. Once resolved -- supplied or inferred -- that kind
        is also the kind the hits are tiered as, so two kinds sharing a
        width stay matchable when the caller names one. The first
        lookup is by ``(kind, sound_digest)``. Only
        when that finds nothing, and the codec declares an extra mask,
        does the looser ``(kind, extra_digest)`` lookup run, and those hits
        are flagged ``"remap"`` rather than tiered: the unit rewrote the
        bits that differ, so calling them a full duplicate would be a lie.
        A codec with no extra mask stores no extra key and gets no fallback.

        The incoming name is derived the way :meth:`insert_record` derives
        one, so a stored label that differs from what the record spells is
        reported in ``names_differ`` but does not change the tier.
        """
        codec = self._require_codec("matching records")
        data = bytes(record)
        if kind is None:
            kind = _kind_of(data, codec)
        else:
            spec = codec.kinds.get(kind)
            if spec is None:
                raise ValueError(
                    f"unknown record kind {kind!r}; "
                    f"known kinds: {', '.join(sorted(codec.kinds))}"
                )
            if len(data) != spec.record_bytes:
                raise ValueError(
                    f"a {kind} record is {spec.record_bytes} bytes, "
                    f"not {len(data)}"
                )
        name = codec.name(data, kind).rstrip()
        rows = self._db.execute(
            # The column list is a module constant; values are placeholders.
            f"SELECT {_COLUMNS} FROM records "  # noqa: S608
            "WHERE kind = ? AND sound_digest = ? AND active = 1 ORDER BY id",
            (kind, sound_digest(data, kind, codec)),
        ).fetchall()
        remap_only = False
        if not rows and codec.extra_mask_for(data, kind) is not None:
            rows = self._db.execute(
                f"SELECT {_COLUMNS} FROM records "  # noqa: S608
                "WHERE kind = ? AND extra_digest = ? AND active = 1 "
                "ORDER BY id",
                (kind, extra_digest(data, kind, codec)),
            ).fetchall()
            remap_only = bool(rows)
        matches: list[SyxMatch] = []
        for row in rows:
            stored = _to_record(row)
            if stored.kind != kind:
                raise ValueError(
                    f"cannot tier different kinds: {kind} and {stored.kind}"
                )
            matches.append(
                SyxMatch(
                    row=stored,
                    tier=(
                        "remap"
                        if remap_only
                        else tier(data, stored.record, codec, kind=kind)
                    ),
                    names_differ=name != stored.name,
                )
            )
        return matches

    def list_records(  # noqa: PLR0913 -- one keyword per filter is the API
        self,
        *,
        kind: str | None = None,
        search: str | None = None,
        favourites: bool | None = None,
        rating_equal: int | None = None,
        rating_at_least: int | None = None,
        order: str = "id",
        inactive: bool = False,
        hidden_only: bool = False,
    ) -> list[SyxRecord]:
        """Rows matching every given filter, in the requested order.

        ``kind=None`` means every kind. ``search`` is a Python regular
        expression read with :func:`re.search` against the stored real
        name alone -- tags and notes are annotations, not search fields,
        and treating them as such would make a note about a patch look
        like a hit on its name. Matching is case-insensitive, as
        nanosyned's and x5ded's own stores spelled a search; a pattern
        that wants its case back says so inline (``(?-i:...)``), and
        Python's own case folding is used deliberately, where SQLite's is
        ASCII-only and a name can carry any character the instrument's
        encoding produced. An expression that does not compile is refused
        with :class:`ValueError` rather than quietly treated as no
        filter.

        ``favourites`` is the three-way filter: ``None`` for all rows,
        ``True`` for favourites and ``False`` for non-favourites. Soft-hidden
        rows are left out unless ``inactive`` asks for them, but are always
        reachable by :meth:`get`. ``hidden_only`` asks for the soft-hidden
        rows alone, whatever ``inactive`` says, and every other filter
        still applies to them.
        """
        if order not in _ORDERS:
            raise ValueError(
                f"{order!r} is not an order; use one of "
                f"{', '.join(sorted(_ORDERS))}"
            )
        where: list[str] = []
        parameters: list[object] = []
        if kind is not None:
            where.append("kind = ?")
            parameters.append(kind)
        active_clause = _active_clause(
            inactive=inactive, hidden_only=hidden_only
        )
        if active_clause:
            where.append(active_clause)
        if favourites is True:
            where.append("favourite = 1")
        elif favourites is False:
            where.append("favourite = 0")
        if rating_equal is not None:
            where.append("rating = ?")
            parameters.append(rating_equal)
        if rating_at_least is not None:
            where.append("rating >= ?")
            parameters.append(rating_at_least)
        clause = " AND ".join(where) or "1 = 1"
        # Fixed clauses and a fixed order table; values are placeholders.
        sql = (
            f"SELECT {_COLUMNS} FROM records WHERE {clause} "  # noqa: S608
            f"ORDER BY {_ORDERS[order]}"
        )
        rows = [
            _to_record(row) for row in self._db.execute(sql, tuple(parameters))
        ]
        if search is not None:
            try:
                pattern = re.compile(search, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(
                    f"{search!r} is not a valid regular expression: {exc}"
                ) from exc
            rows = [row for row in rows if pattern.search(row.name)]
        return rows

    def search(self, needle: str, **filters: Any) -> list[SyxRecord]:
        """The positional spelling of :meth:`list_records`' name filter."""
        return self.list_records(search=needle, **filters)

    def count(self, *, kind: str | None = None, inactive: bool = False) -> int:
        """How many rows exist, active ones by default."""
        where: list[str] = []
        parameters: list[object] = []
        if kind is not None:
            where.append("kind = ?")
            parameters.append(kind)
        if not inactive:
            where.append("active = 1")
        clause = " AND ".join(where) or "1 = 1"
        row = self._db.execute(
            # The clauses come from the fixed list above, never from input.
            f"SELECT COUNT(*) AS total FROM records WHERE {clause}",  # noqa: S608
            tuple(parameters),
        ).fetchone()
        return 0 if row is None else int(row[0])

    def duplicate_groups(
        self, *, kind: str | None = None, inactive: bool = False
    ) -> list[DuplicateGroup]:
        """Rows sharing a kind and sound digest, one group each.

        A digest held by one row is not a duplicate and is left out.
        ``best`` is the highest rating, then a favourite, then the earliest
        ``imported_at``, then the lowest id; ``others`` keeps id order.
        Groups come back ordered by their earliest row id, so two scans of
        the same library report the same list.

        Soft-hidden rows are ignored unless ``inactive`` asks for them, the
        way :meth:`list_records` treats them. Tiers are not computed here:
        :meth:`DuplicateGroup.with_tiers` does that against the survivor.
        """
        where: list[str] = []
        parameters: list[object] = []
        if kind is not None:
            where.append("kind = ?")
            parameters.append(kind)
        if not inactive:
            where.append("active = 1")
        clause = " AND ".join(where) or "1 = 1"
        rows = [
            _to_record(row)
            for row in self._db.execute(
                # Fixed column list and clause; values are placeholders.
                f"SELECT {_COLUMNS} FROM records "  # noqa: S608
                f"WHERE {clause} ORDER BY id",
                tuple(parameters),
            )
        ]
        members: dict[tuple[str, str], list[SyxRecord]] = {}
        for row in rows:
            members.setdefault((row.kind, row.sound_digest), []).append(row)
        groups: list[DuplicateGroup] = []
        for (group_kind, digest), group in members.items():
            if len(group) < _MIN_GROUP:
                continue
            best = min(group, key=_survivor_key)
            others = tuple(row for row in group if row.id != best.id)
            groups.append(
                DuplicateGroup(
                    digest=digest,
                    kind=group_kind,
                    best=best,
                    others=others,
                )
            )
        groups.sort(
            key=lambda group: min(
                row.id for row in (group.best, *group.others)
            )
        )
        return groups

    # --- annotations ---------------------------------------------------------

    def _require(self, record_id: int) -> sqlite3.Row:
        """One row's existence (and current flag), refused by id when absent.

        The setters share this so a missing row is a :class:`KeyError` named
        for the id, whatever column is about to change. Only ``favourite`` is
        fetched because that is the one field a toggle needs to read; every
        setter writes a single column under the same lock.
        """
        row = self._db.execute(
            "SELECT id, favourite FROM records WHERE id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no library record with id {record_id}")
        return cast(sqlite3.Row, row)

    def set_favourite(self, record_id: int, favourite: bool = True) -> None:
        """Mark one row favourite or not, leaving every other field alone."""
        with self._db.transaction():
            self._require(record_id)
            self._db.execute(
                "UPDATE records SET favourite = ? WHERE id = ?",
                (1 if favourite else 0, record_id),
            )

    def toggle_favourite(self, record_id: int) -> bool:
        """Flip one row's favourite flag and report its new state.

        The whole read-modify-write happens under one transaction, so two
        workers toggling the same row cannot lose a flip. Only the flag is
        written: a row hidden with :meth:`set_active` stays hidden.
        """
        with self._db.transaction():
            row = self._require(record_id)
            favourite = not bool(row["favourite"])
            self._db.execute(
                "UPDATE records SET favourite = ? WHERE id = ?",
                (1 if favourite else 0, record_id),
            )
        return favourite

    def set_rating(self, record_id: int, rating: int) -> None:
        """Rate one row from zero to :data:`MAX_RATING`, favourite or not.

        The bounds are checked before the row is touched, so an invalid
        score leaves the stored rating exactly as it was.
        """
        if not 0 <= rating <= MAX_RATING:
            raise ValueError(
                f"rating {rating} for record {record_id} is outside "
                f"0-{MAX_RATING}"
            )
        with self._db.transaction():
            self._require(record_id)
            self._db.execute(
                "UPDATE records SET rating = ? WHERE id = ?",
                (rating, record_id),
            )

    def set_tags(self, record_id: int, tags: str) -> None:
        """Replace one row's tags, leaving its note and rating alone."""
        with self._db.transaction():
            self._require(record_id)
            self._db.execute(
                "UPDATE records SET tags = ? WHERE id = ?", (tags, record_id)
            )

    def set_note(self, record_id: int, note: str) -> None:
        """Replace one row's note, leaving its tags and rating alone."""
        with self._db.transaction():
            self._require(record_id)
            self._db.execute(
                "UPDATE records SET note = ? WHERE id = ?", (note, record_id)
            )

    def set_active(self, record_id: int, active: bool = True) -> None:
        """Soft-hide or show one row without deleting it.

        A hidden row is skipped by the default :meth:`list_records` and
        :meth:`count` but is still reachable by :meth:`get` and by a toggle:
        hiding is a view filter, not a loss of the user's work.
        """
        with self._db.transaction():
            self._require(record_id)
            self._db.execute(
                "UPDATE records SET active = ? WHERE id = ?",
                (1 if active else 0, record_id),
            )

    def hide(self, record_id: int) -> bool:
        """Hide one row and report whether it was active before.

        A missing id is a :class:`KeyError`, as :meth:`set_active` raises;
        an already-hidden row changes nothing and returns ``False``. Only
        the ``active`` column changes, so the id and annotations stay.
        """
        with self._db.transaction():
            row = self.get(record_id)
            if not row.active:
                return False
            self.set_active(record_id, False)
        return True

    def restore(self, record_id: int) -> bool:
        """Show one hidden row and report whether it was hidden before.

        The inverse of :meth:`hide`: a missing id is a :class:`KeyError`,
        an already-active row changes nothing and returns ``False``, and
        only the ``active`` column changes.
        """
        with self._db.transaction():
            row = self.get(record_id)
            if row.active:
                return False
            self.set_active(record_id, True)
        return True

    def list_hidden(self, *, kind: str | None = None) -> list[SyxRecord]:
        """The hidden rows of ``kind`` (or all), in id order."""
        return self.list_records(kind=kind, hidden_only=True, order="id")

    def hidden_sounds(
        self,
        *,
        kind: str | None = None,
        codec: RecordCodec | None = None,
    ) -> HiddenSounds:
        """The hidden rows indexed by sound, using ``codec`` or the store's.

        With neither a supplied codec nor one on the store, the usual
        codec refusal is raised rather than guessing how to fingerprint.
        """
        if codec is None:
            codec = self._require_codec("indexing hidden sounds")
        return HiddenSounds(self.list_hidden(kind=kind), codec=codec)

    # --- rendering -----------------------------------------------------------

    def display_names(self, rows: Sequence[SyxRecord]) -> dict[int, str]:
        """Real names, with ``#n`` only where a name repeats among these rows.

        The suffix is computed for the rows shown and never stored: ``n`` is
        the row's 1-based rank by id within its ``name_key`` group, and it is
        applied to every row of a duplicated name, including the first. A
        single row with a twin elsewhere in the library therefore shows
        plainly here, which is what "among the rows shown" means. Rank comes
        from id rather than from the order rows arrive in, so two renders of
        the same selection agree.
        """
        groups: dict[str, list[SyxRecord]] = {}
        for row in rows:
            groups.setdefault(row.name_key, []).append(row)
        names: dict[int, str] = {}
        for group in groups.values():
            ordered = sorted(group, key=lambda row: row.id)
            for rank, row in enumerate(ordered, start=1):
                if len(ordered) == 1:
                    names[row.id] = row.name
                else:
                    names[row.id] = f"{row.name} #{rank}"
        return names

    # --- files ---------------------------------------------------------------

    def backup_to(
        self,
        destination: str | os.PathLike[str],
        *,
        companions: Sequence[str | os.PathLike[str]] = (),
        force: bool = False,
    ) -> list[tuple[Path, Path]]:
        """Copy the store, its WAL journals and named companions.

        SQLite's online backup API makes a consistent standalone database
        snapshot, including committed WAL data. Named companions and their
        journals are copied separately. The database copy is checked with
        ``PRAGMA integrity_check`` before the backup is reported.
        """
        if self.path == ":memory:":
            return []
        target = Path(destination)
        if target.exists() and not target.is_dir():
            raise ValueError(f"{target} is not a directory")
        if target.is_dir() and any(target.iterdir()) and not force:
            raise ValueError(
                f"{target} is not empty; pass force=True to overwrite"
            )
        target.mkdir(parents=True, exist_ok=True)
        db_copy = target / Path(self.path).name
        if db_copy.resolve() == Path(self.path).resolve():
            raise ValueError("backup destination is the live database")
        if any(
            Path(f"{db_copy}{suffix}").exists() for suffix in ("-wal", "-shm")
        ):
            raise ValueError("backup destination has existing SQLite journals")
        with tempfile.NamedTemporaryFile(dir=target, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            source_db = _open_readonly(Path(self.path))
            try:
                copy_db = sqlite3.connect(temp_path)
                try:
                    source_db.backup(copy_db)
                finally:
                    copy_db.close()
            finally:
                source_db.close()
            os.replace(temp_path, db_copy)
        finally:
            temp_path.unlink(missing_ok=True)
        copied: list[tuple[Path, Path]] = [(Path(self.path), db_copy)]
        for base in map(Path, companions):
            for source in (
                base,
                Path(f"{base}-wal"),
                Path(f"{base}-shm"),
            ):
                if source.is_file():
                    copy = target / source.name
                    shutil.copy2(source, copy)
                    copied.append((source, copy))
        _verify_copy(target / Path(self.path).name)
        return copied


def _verify_copy(path: Path) -> None:
    """Open a copied database read-only and require a clean integrity check."""
    uri = f"{path.expanduser().resolve().as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        try:
            rows = connection.execute("PRAGMA integrity_check").fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"integrity check failed for {path}: {exc}"
        ) from exc
    if len(rows) != 1 or str(rows[0][0]) != "ok":
        raise RuntimeError(f"integrity check failed for {path}: {rows!r}")


# --- clearing-----------------------------------------------------------------


class LibraryClearError(RuntimeError):
    """The library could not be cleared safely; nothing was changed."""


@runtime_checkable
class Sidecar(Protocol):
    """A companion store that is backed up and cleared with its library.

    A sidecar knows the file it lives in (``path``), can report the
    counts of the live store (``stats`` with no argument) or of a
    copy at ``path`` (``stats`` with one), and can delete its
    contents (``clear``), reporting what it removed.
    """

    @property
    def path(self) -> Path:
        """The sidecar's file."""

    def stats(self, path: Path | None = None) -> Mapping[str, int]:
        """The live counts, or those of a copy at ``path``."""

    def clear(self) -> Mapping[str, int]:
        """Delete the sidecar's contents and report what was removed."""


@dataclass(frozen=True)
class ClearReport:
    """What a clear removed, and where its backup went.

    ``backup_dir`` is ``None`` for an in-memory library, which has
    no persistent file to back up. ``records`` is how many record
    rows the clear removed. ``sidecars`` holds one counts dict per
    supplied sidecar, in order. ``library_path`` is the live
    library's path.
    """

    backup_dir: Path | None
    records: int
    sidecars: tuple[dict[str, int], ...]
    library_path: str


def _clear_lock_path(library_path: str) -> Path:
    """The advisory-lock file beside a persistent library."""
    return Path(f"{library_path}.clear.lock")


@contextlib.contextmanager
def _hold_clear_lock(path: Path) -> Iterator[None]:
    """Hold the exclusive clear lock on ``path`` for the block.

    The lock is a file beside the library, taken with the stdlib's
    platform lock: ``fcntl.flock`` on POSIX, ``msvcrt.locking`` on
    Windows. The lock file itself stays on disk; only the lock is
    released, in ``finally``, so a refused or failed clear leaves
    the lock file behind and the next clear can take it.
    """
    try:
        handle = open(path, "a+")  # noqa: SIM115
    except OSError as exc:
        raise LibraryClearError(
            f"cannot open the clear lock {path}: {exc}"
        ) from exc
    try:
        try:
            if sys.platform == "win32":
                import msvcrt  # noqa: PLC0415

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # noqa: PLC0415

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LibraryClearError(
                f"library is locked by another clear ({path}): {exc}"
            ) from exc
        yield
    finally:
        try:
            if sys.platform == "win32":
                import msvcrt  # noqa: PLC0415

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl  # noqa: PLC0415

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def _clear_destination(backup_dir: str | os.PathLike[str]) -> Path:
    """Check the backup destination, or raise before anything changes.

    The destination must be absent or an empty directory: a used
    directory would mix this clear's backup with an earlier one.
    """
    destination = Path(backup_dir)
    if destination.exists() and not destination.is_dir():
        raise LibraryClearError(
            f"backup destination {destination} is not a directory"
        )
    if destination.is_dir() and any(destination.iterdir()):
        raise LibraryClearError(
            f"backup destination {destination} is not empty"
        )
    return destination


def _backup_library(
    library: SyxLibrary, destination: Path, sidecars: Sequence[Sidecar]
) -> None:
    """Copy the library and its sidecars into the empty destination."""
    companions = [sidecar.path for sidecar in sidecars]
    try:
        library.backup_to(destination, companions=companions)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        raise LibraryClearError(
            f"failed to back up the library to {destination}: {exc}"
        ) from exc


def _open_readonly(path: Path) -> sqlite3.Connection:
    """Open ``path`` read-only, so a verification cannot write to it."""
    uri = f"{path.expanduser().resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _copy_record_count(copy: Path) -> int:
    """Count the records table of the copy, which is opened read-only."""
    connection = _open_readonly(copy)
    try:
        row = connection.execute("SELECT COUNT(*) FROM records").fetchone()
        if row is None:
            raise sqlite3.DatabaseError(f"no record count in {copy}")
        return int(row[0])
    finally:
        connection.close()


def _verify_library_copy(
    destination: Path, library: SyxLibrary, live: int
) -> None:
    """The copy must hold exactly the live record count.

    The copy is opened read-only for the count, so counting it
    cannot repair or modify it; the count is the check, because the
    copy was already integrity-checked when it was written.
    """
    copy = destination / Path(library.path).name
    try:
        copied = _copy_record_count(copy)
    except sqlite3.Error as exc:
        raise LibraryClearError(
            f"cannot read records from {copy}: {exc}"
        ) from exc
    if copied != live:
        raise LibraryClearError(
            f"backup holds {copied} records, the live library holds {live}"
        )


def _verify_sidecar_copies(
    destination: Path,
    sidecars: Sequence[Sidecar],
    expected: Sequence[dict[str, int]],
) -> None:
    """Each supplied sidecar must be in the copy, with the live counts."""
    for sidecar, want in zip(sidecars, expected, strict=True):
        copy = destination / Path(sidecar.path).name
        if not copy.is_file():
            raise LibraryClearError(f"backup is missing the sidecar {copy}")
        got = dict(sidecar.stats(copy))
        if got != want:
            raise LibraryClearError(
                f"backup sidecar stats {got} do not match "
                f"the live stats {want}"
            )


def _clear_sidecars(
    sidecars: Sequence[Sidecar], destination: Path
) -> list[dict[str, int]]:
    """Clear every sidecar in order, collecting the counts removed."""
    counts: list[dict[str, int]] = []
    for sidecar in sidecars:
        try:
            removed = dict(sidecar.clear())
        except Exception as exc:
            raise LibraryClearError(
                f"failed to clear the sidecar {sidecar.path}; the "
                f"verified backup remains at {destination}: {exc}"
            ) from exc
        counts.append(removed)
    return counts


def _clear_records(library: SyxLibrary, destination: Path) -> int:
    """Clear the library rows, once the sidecars are gone."""
    try:
        records = library.clear_records()
        return int(records)
    except Exception as exc:
        raise LibraryClearError(
            f"failed to clear the library records; the verified "
            f"backup remains at {destination}: {exc}"
        ) from exc


def clear_library(
    library: SyxLibrary,
    *,
    backup_dir: str | os.PathLike[str],
    sidecars: Sequence[Sidecar] = (),
) -> ClearReport:
    """Back up, verify, then clear the library and its sidecars.

    Clearing deletes rows, so a persistent library is first copied
    -- with its sidecars -- into the (empty) ``backup_dir`` under a
    portable lock, and the copy is verified (its record count must
    match the live library, and each sidecar copy must hold the live
    sidecar's stats) before anything is deleted: the backup is the
    only complete copy, so deleting first would leave the library
    gone for good if the copy turns out wrong. Sidecars are cleared
    before the rows, because a record's ``record_wave_set`` links
    point at sidecar rows; clearing the rows first could leave
    links to sidecar rows that are then removed.

    Any backup, verification or lock refusal raises
    :class:`LibraryClearError` with the library and its sidecars
    untouched. An in-memory library has nothing persistent to back
    up or lock, so it is simply cleared; ``backup_dir`` is not
    touched and the report's ``backup_dir`` is ``None``.

    The SQLite write reservation protects library rows from concurrent
    writers through the clear. Callers must separately prevent writes to
    sidecars until the operation completes.
    """
    if library.path == ":memory:":
        counts: list[dict[str, int]] = []
        for sidecar in sidecars:
            counts.append(dict(sidecar.clear()))
        records = library.clear_records()
        return ClearReport(None, records, tuple(counts), ":memory:")
    with _hold_clear_lock(_clear_lock_path(library.path)):
        destination = _clear_destination(backup_dir)
        with library.transaction():
            # Acquire SQLite's write reservation before taking the snapshot.
            # Other connections cannot change rows until the delete commits.
            library._db.execute("UPDATE records SET id = id WHERE 0")
            live = library.count(inactive=True)
            expected = [dict(sidecar.stats()) for sidecar in sidecars]
            _backup_library(library, destination, sidecars)
            _verify_library_copy(destination, library, live)
            _verify_sidecar_copies(destination, sidecars, expected)
            counts = _clear_sidecars(sidecars, destination)
            records = _clear_records(library, destination)
        return ClearReport(destination, records, tuple(counts), library.path)


@dataclass(frozen=True)
class Bound:
    """One application's view of this module.

    The facts a project's own ``syxdb.py`` used to define for itself: the
    application name, where its library goes, and a store that already
    knows both. The codec is the one piece the shared module cannot supply:
    it is the manufacturer's half of the contract, and only the browser
    that owns the instrument can provide it.
    """

    app_name: str
    codec: RecordCodec

    def data_dir(self) -> str:
        """This application's data directory, shared with favorites."""
        return favorites.data_dir(self.app_name)

    def default_path(self) -> str:
        """Where this application's sysex library lives."""
        return default_path(self.app_name)

    def store(self, path: str | None = None) -> SyxLibrary:
        """A store for this application, at ``path`` or the bound default.

        The codec travels with it: a library opened through a binding is one
        the caller can insert into, not merely inspect.
        """
        return SyxLibrary(path or self.default_path(), codec=self.codec)


def bind(app_name: str, codec: RecordCodec) -> Bound:
    """A :class:`Bound` view for one application and its record codec."""
    return Bound(app_name=app_name, codec=codec)
