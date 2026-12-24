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

"""Similarity edges: limits, cancel, progress, filters and the texts."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Hashable
from dataclasses import dataclass

import pytest

from vinsynlib import similarity


@dataclass(frozen=True)
class Row:
    id: int
    kind: str
    record: bytes
    sound_digest: str = ""


def byte_at(offset: int) -> Callable[[bytes], tuple[int, bool]]:
    def get(data: bytes) -> tuple[int, bool]:
        return data[offset], False

    return get


FIELDS = tuple(
    similarity.Field(
        f"p{offset}", "page", 1.0, 100, False, byte_at(offset), (offset,)
    )
    for offset in range(1, 6)
)


def one_bucket(row: Row) -> Hashable | None:
    return "all"


def spec(**changes: object) -> similarity.SimilaritySpec:
    base = similarity.SimilaritySpec(
        kind="tone",
        record_bytes=6,
        bucket_key=one_bucket,
        fields=FIELDS,
        ignored_offsets=frozenset({0}),
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def tone(*values: int) -> bytes:
    body = list(values) + [0] * (5 - len(values))
    return bytes([0, *body])


def test_exports_and_defaults() -> None:
    assert similarity.__all__ == [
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
    assert similarity.DEFAULT_MIN_SCORE == 75.0
    assert similarity.DEFAULT_LIMIT == 500
    s = spec()
    assert s.compare is None
    assert (s.unmapped_weight, s.change_floor) == (0.5, 0.35)
    assert s.max_differing_bytes == 60
    assert s.incompatible(b"a", b"b") is False
    assert similarity.Field("n", "p", 1.0, 2, True, byte_at(0)).offsets == ()
    assert similarity.SimilarityReport() == similarity.SimilarityReport(
        (), 0, 0, 0, False
    )


def test_a_wrong_width_is_refused() -> None:
    with pytest.raises(ValueError, match="a tone record is 6 bytes"):
        similarity.compare(b"\x00" * 5, tone(), spec())


def test_pairs_are_ranked_best_first_and_limited() -> None:
    rows = [
        Row(1, "tone", tone(10)),
        Row(2, "tone", tone(10, 1)),
        Row(3, "tone", tone(10, 1, 1)),
    ]
    report = similarity.find_similar(rows, spec(), limit=2)
    assert [(p.a.id, p.b.id) for p in report.pairs] == [(1, 2), (2, 3)]
    assert report.truncated == 1
    report = similarity.find_similar(rows, spec(), limit=0)
    assert report.pairs == ()
    assert report.truncated == 3


def test_ties_keep_id_order() -> None:
    rows = [Row(9, "tone", tone(1)), Row(4, "tone", tone(2))]
    rows += [Row(7, "tone", tone(5)), Row(2, "tone", tone(6))]
    report = similarity.find_similar(rows, spec(), min_score=0.0)
    scores = [round(p.score, 6) for p in report.pairs]
    assert scores == sorted(scores, reverse=True)
    tied = [(p.a.id, p.b.id) for p in report.pairs if p.score == scores[0]]
    assert tied == sorted(tied)
    for pair in report.pairs:
        assert pair.a.id < pair.b.id


def test_min_score_cuts_weak_pairs() -> None:
    heavy = tuple(dataclasses.replace(f, weight=10.0) for f in FIELDS)
    rows = [Row(1, "tone", tone(0)), Row(2, "tone", tone(100, 100, 100))]
    assert similarity.find_similar(rows, spec(fields=heavy)).pairs == ()
    report = similarity.find_similar(rows, spec(fields=heavy), min_score=0.0)
    assert report.pairs[0].score == pytest.approx(70.0)
    far = [Row(1, "tone", tone(0)), Row(2, "tone", tone(*[100] * 5))]
    report = similarity.find_similar(
        far,
        spec(
            fields=tuple(dataclasses.replace(f, weight=30.0) for f in FIELDS)
        ),
        min_score=0.0,
    )
    assert report.pairs[0].score == 0.0
    assert report.pairs[0].distance == pytest.approx(150.0)


def test_the_byte_prefilter_drops_far_pairs_unless_disabled() -> None:
    rows = [Row(1, "tone", tone(1, 1)), Row(2, "tone", tone(2, 2))]
    assert (
        similarity.find_similar(rows, spec(max_differing_bytes=1)).pairs == ()
    )
    assert similarity.find_similar(rows, spec(max_differing_bytes=2)).pairs
    assert similarity.find_similar(rows, spec(max_differing_bytes=None)).pairs


def test_ignored_bytes_do_not_count_for_the_prefilter() -> None:
    a = bytes([1, 1, 0, 0, 0, 0])
    b = bytes([2, 2, 0, 0, 0, 0])
    rows = [Row(1, "tone", a), Row(2, "tone", b)]
    assert similarity.find_similar(rows, spec(max_differing_bytes=1)).pairs


def test_incompatible_pairs_are_never_reported() -> None:
    rows = [Row(1, "tone", tone(0)), Row(2, "tone", tone(1))]
    muted = spec(incompatible=lambda a, b: (a[1] == 0) != (b[1] == 0))
    assert similarity.find_similar(rows, muted).pairs == ()


def test_progress_and_cancel() -> None:
    rows = [Row(n, "tone", tone(n)) for n in range(1, 5)]
    calls: list[tuple[int, int]] = []
    similarity.find_similar(
        rows, spec(), progress=lambda d, t: calls.append((d, t))
    )
    assert calls == [(1, 4), (2, 4), (3, 4), (4, 4)]
    answers = iter([False, True])
    report = similarity.find_similar(
        rows, spec(), cancel=lambda: next(answers)
    )
    assert report.cancelled is True
    assert {(p.a.id, p.b.id) for p in report.pairs} <= {
        (1, 2),
        (1, 3),
        (1, 4),
    }
    assert len(report.pairs) == 3
    assert report.scanned == 4


def test_other_kinds_and_widths_are_not_counted() -> None:
    rows = [
        Row(1, "tone", tone(1)),
        Row(2, "drum", tone(1)),
        Row(3, "tone", b"\x00" * 5),
    ]
    report = similarity.find_similar(rows, spec())
    assert (report.scanned, report.unverified) == (1, 0)


def test_the_reason_names_the_two_heaviest_changes() -> None:
    diffs = tuple(
        similarity.Difference("p", f"n{w}", "0", "1", float(w))
        for w in (1, 3, 2, 4)
    )
    pair = similarity.SimilarPair(1, 2, 90.0, 10.0, diffs)
    assert pair.reason == "n4: 0 → 1; n3: 0 → 1; +2 more"
    assert similarity.SimilarPair(1, 2, 100.0, 0.0).reason == (
        "no parameter differs"
    )
    assert pair.has_invalid is False
    flagged = similarity.SimilarPair(
        1, 2, 99.0, 1.0, (similarity.Difference("p", "n", "1", "2", 1, True),)
    )
    assert flagged.has_invalid is True
    assert flagged.reason == "n: 1 → 2 (out of range)"


def test_unverified_rows_are_counted_not_paired() -> None:
    def half(row: Row) -> Hashable | None:
        return None if row.id % 2 else "even"

    rows = [Row(n, "tone", tone(n)) for n in range(1, 5)]
    report = similarity.find_similar(rows, spec(bucket_key=half))
    assert (report.scanned, report.unverified) == (2, 2)
    assert [(p.a.id, p.b.id) for p in report.pairs] == [(2, 4)]
