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
#
# Moved from tg500ed's tg500/similarity.py (GPL-2.0-or-later).

"""Rank near-duplicate records for a person to review.

Exact duplicate detection hashes a record whole, so a value nudged by one
step is a different sound to it.  This module ranks those near-misses.
Records are grouped by a caller-supplied bucket key, then compared through
a caller-supplied field table, ignored-byte set and optional byte-region
comparison; nothing about any instrument lives here.

The distance between two records is a weighted sum over their differing
fields and unmapped bytes.  The score is ``100 - distance`` clamped at
zero: a ranking out of 100, not a probability.  Pairs whose non-empty
``sound_digest`` is equal are left to the exact duplicate check.  The
engine never decides anything -- it returns scored pairs, their
differences and a reason for a person to look at.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DEFAULT_LIMIT",
    "DEFAULT_MIN_SCORE",
    "Difference",
    "Field",
    "SimilarPair",
    "SimilarityReport",
    "SimilaritySpec",
    "compare",
    "find_similar",
]

#: Pairs scoring below this are not reported unless the caller asks.
DEFAULT_MIN_SCORE = 75.0

#: The most pairs a report keeps, best first.
DEFAULT_LIMIT = 500


@dataclass(frozen=True)
class Field:
    """One parameter's comparison recipe: value, weight and range."""

    name: str
    page: str
    weight: float
    span: int
    categorical: bool
    #: ``(value, invalid)`` decoded from a record by the project.
    get: Callable[[bytes], tuple[int, bool]]
    #: The record bytes this field reads; bytes no field lists are unmapped.
    offsets: tuple[int, ...] = ()


@dataclass(frozen=True)
class Difference:
    """One field or byte that differs between two records."""

    page: str
    name: str
    a: str
    b: str
    weight: float
    #: True when either value is outside what the format allows.
    invalid: bool = False

    def text(self) -> str:
        """The change in one line, marking an out-of-range side."""
        suffix = " (out of range)" if self.invalid else ""
        return f"{self.name}: {self.a} → {self.b}{suffix}"


@dataclass(frozen=True)
class SimilarPair:
    """Two records that probably sound alike, and why they are not equal."""

    a: Any
    b: Any
    score: float
    distance: float
    differences: tuple[Difference, ...] = ()

    @property
    def reason(self) -> str:
        """The heaviest changes in one line."""
        ordered = sorted(self.differences, key=lambda d: -d.weight)
        shown = [d.text() for d in ordered[:2]]
        more = len(ordered) - len(shown)
        if more > 0:
            shown.append(f"+{more} more")
        return "; ".join(shown) if shown else "no parameter differs"

    @property
    def has_invalid(self) -> bool:
        """Whether any reported difference has an out-of-range value."""
        return any(d.invalid for d in self.differences)


@dataclass(frozen=True)
class SimilarityReport:
    """The outcome of one scan."""

    pairs: tuple[SimilarPair, ...] = ()
    #: Records that joined a bucket.
    scanned: int = 0
    #: Records whose bucket key could not be determined.
    unverified: int = 0
    #: Pairs above the cutoff that did not fit the limit.
    truncated: int = 0
    cancelled: bool = False


def _never_incompatible(a: bytes, b: bytes) -> bool:
    """Default compatibility check: every pair may be compared."""
    return False


@dataclass(frozen=True)
class SimilaritySpec:
    """Everything the engine needs to know about one kind of record."""

    kind: str
    record_bytes: int
    bucket_key: Callable[[Any], Hashable | None]
    fields: Sequence[Field] = ()
    ignored_offsets: frozenset[int] = frozenset()
    compare: (
        Callable[[bytes, bytes], tuple[float, tuple[Difference, ...]]] | None
    ) = None
    incompatible: Callable[[bytes, bytes], bool] = _never_incompatible
    unmapped_weight: float = 0.5
    change_floor: float = 0.35
    max_differing_bytes: int | None = 60


def _cost(
    fld: Field, a: int, b: int, invalid: bool, spec: SimilaritySpec
) -> float:
    """What one changed field costs."""
    if invalid or fld.categorical:
        return fld.weight
    moved = min(1.0, abs(a - b) / max(1, fld.span))
    return fld.weight * (spec.change_floor + (1 - spec.change_floor) * moved)


def compare(
    a: bytes, b: bytes, spec: SimilaritySpec
) -> tuple[float, tuple[Difference, ...]]:
    """The weighted distance between two records and what differs."""
    if len(a) != spec.record_bytes or len(b) != spec.record_bytes:
        raise ValueError(f"a {spec.kind} record is {spec.record_bytes} bytes")
    if spec.compare is not None:
        return spec.compare(a, b)
    differences: list[Difference] = []
    distance = 0.0
    covered: set[int] = set()
    for fld in spec.fields:
        covered.update(fld.offsets)
        value_a, bad_a = fld.get(a)
        value_b, bad_b = fld.get(b)
        if value_a == value_b and bad_a == bad_b:
            continue
        invalid = bad_a or bad_b
        cost = _cost(fld, value_a, value_b, invalid, spec)
        distance += cost
        differences.append(
            Difference(
                page=fld.page,
                name=fld.name,
                a=f"invalid ({value_a})" if bad_a else str(value_a),
                b=f"invalid ({value_b})" if bad_b else str(value_b),
                weight=cost,
                invalid=invalid,
            )
        )
    for offset in range(spec.record_bytes):
        if offset in covered or offset in spec.ignored_offsets:
            continue
        if a[offset] != b[offset]:
            distance += spec.unmapped_weight
            differences.append(
                Difference(
                    page="other",
                    name=f"byte {offset}",
                    a=str(a[offset]),
                    b=str(b[offset]),
                    weight=spec.unmapped_weight,
                )
            )
    return distance, tuple(differences)


def _same_exact_sound(a: Any, b: Any) -> bool:
    """Whether the exact duplicate check already pairs these two rows."""
    digest = getattr(a, "sound_digest", "")
    return bool(digest) and digest == getattr(b, "sound_digest", "")


def _differing_bytes(
    a: bytes, b: bytes, ignored: frozenset[int], record_bytes: int
) -> int:
    """How many bytes outside the ignored set differ."""
    count = 0
    for offset in range(record_bytes):
        if offset not in ignored and a[offset] != b[offset]:
            count += 1
    return count


def _bucket_rows(
    rows: Iterable[Any], spec: SimilaritySpec
) -> tuple[dict[Hashable, list[tuple[Any, bytes]]], int, int]:
    """Group matching rows: ``(buckets, scanned, unverified)``."""
    buckets: dict[Hashable, list[tuple[Any, bytes]]] = {}
    unverified = 0
    scanned = 0
    for row in rows:
        if row.kind != spec.kind:
            continue
        data = bytes(row.record)
        if len(data) != spec.record_bytes:
            continue
        key = spec.bucket_key(row)
        if key is None:
            unverified += 1
            continue
        scanned += 1
        buckets.setdefault(key, []).append((row, data))
    return buckets, scanned, unverified


def _score_pair(
    first: tuple[Any, bytes],
    second: tuple[Any, bytes],
    spec: SimilaritySpec,
    min_score: float,
) -> SimilarPair | None:
    """One candidate pair's result, or ``None`` when it is skipped."""
    ordered = sorted((first, second), key=lambda item: item[0].id)
    (row_a, data_a), (row_b, data_b) = ordered
    if spec.incompatible(data_a, data_b):
        return None
    if _same_exact_sound(row_a, row_b):
        return None
    max_bytes = spec.max_differing_bytes
    if (
        max_bytes is not None
        and _differing_bytes(
            data_a, data_b, spec.ignored_offsets, spec.record_bytes
        )
        > max_bytes
    ):
        return None
    distance, differences = compare(data_a, data_b, spec)
    score = max(0.0, 100.0 - distance)
    if score < min_score:
        return None
    return SimilarPair(row_a, row_b, score, distance, differences)


def find_similar(  # noqa: PLR0913 -- the scan options are the call contract
    rows: Iterable[Any],
    spec: SimilaritySpec,
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    limit: int = DEFAULT_LIMIT,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SimilarityReport:
    """Rank pairs of records that probably sound alike.

    ``rows`` are records read through ``id``, ``kind``, ``record`` and
    ``sound_digest``; rows of another kind or wrong width are ignored.
    ``limit`` applies to this call alone: a caller that merges several
    calls (one per kind) passes its own limit to each and cuts the merged
    list itself.  ``cancel`` is polled between records and a true answer
    returns what has been found so far with ``cancelled`` set.
    ``progress(done, total)`` is called as records are compared; ``total``
    is the number of rows that got a bucket key (the report's ``scanned``),
    so it excludes rows whose ``bucket_key`` returned ``None``.  Nothing is
    written anywhere.
    """
    buckets, scanned, unverified = _bucket_rows(rows, spec)
    done = 0
    found: list[SimilarPair] = []
    for members in buckets.values():
        for index, first in enumerate(members):
            if cancel is not None and cancel():
                return _report(
                    found, scanned, unverified, limit, cancelled=True
                )
            done += 1
            if progress is not None:
                progress(done, scanned)
            for second in members[index + 1 :]:
                pair = _score_pair(first, second, spec, min_score)
                if pair is not None:
                    found.append(pair)
    return _report(found, scanned, unverified, limit, cancelled=False)


def _report(
    found: Sequence[SimilarPair],
    scanned: int,
    unverified: int,
    limit: int,
    *,
    cancelled: bool,
) -> SimilarityReport:
    """Sort, cut to the limit and package the outcome."""
    ordered = sorted(
        found, key=lambda pair: (-pair.score, pair.a.id, pair.b.id)
    )
    kept = ordered[: max(0, limit)]
    return SimilarityReport(
        pairs=tuple(kept),
        scanned=scanned,
        unverified=unverified,
        truncated=len(ordered) - len(kept),
        cancelled=cancelled,
    )
