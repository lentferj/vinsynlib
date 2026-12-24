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

"""The similarity engine: field-table scoring, buckets and the report."""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass

import pytest

from vinsynlib import similarity

# An invented eight-byte "tone": 0-1 name, 2 wave (the bucket), 3 level,
# 4 mode (a choice of four), 5 depth (0-100 valid), 6-7 undocumented.


@dataclass(frozen=True)
class Row:
    id: int
    kind: str
    record: bytes
    sound_digest: str = ""


def byte_at(
    offset: int, valid_max: int = 127
) -> Callable[[bytes], tuple[int, bool]]:
    def get(data: bytes) -> tuple[int, bool]:
        return data[offset], data[offset] > valid_max

    return get


FIELDS = (
    similarity.Field(
        "level", "amp", 5.0, 127, False, byte_at(3), offsets=(3,)
    ),
    similarity.Field("mode", "osc", 8.0, 3, True, byte_at(4), offsets=(4,)),
    similarity.Field(
        "depth", "lfo", 3.0, 100, False, byte_at(5, 100), offsets=(5,)
    ),
)


def wave(row: Row) -> Hashable | None:
    return None if row.record[2] == 0xFF else row.record[2]


SPEC = similarity.SimilaritySpec(
    kind="tone",
    record_bytes=8,
    bucket_key=wave,
    fields=FIELDS,
    ignored_offsets=frozenset({0, 1, 2}),
)


def tone(level: int = 64, mode: int = 1, depth: int = 10) -> bytes:
    return bytes([65, 65, 7, level, mode, depth, 0, 0])


def test_a_quantity_costs_its_floor_plus_how_far_it_moved() -> None:
    distance, diffs = similarity.compare(tone(0), tone(127), SPEC)
    assert distance == pytest.approx(5.0)
    distance, diffs = similarity.compare(tone(10), tone(10), SPEC)
    assert (distance, diffs) == (0.0, ())
    distance, diffs = similarity.compare(tone(0), tone(1), SPEC)
    assert distance == pytest.approx(5.0 * (0.35 + 0.65 / 127))
    assert diffs == (
        similarity.Difference("amp", "level", "0", "1", distance),
    )


def test_a_choice_costs_its_full_weight() -> None:
    distance, diffs = similarity.compare(tone(mode=1), tone(mode=2), SPEC)
    assert distance == pytest.approx(8.0)
    assert diffs[0].name == "mode"


def test_an_out_of_range_value_is_flagged_and_costs_full_weight() -> None:
    distance, diffs = similarity.compare(tone(depth=10), tone(depth=120), SPEC)
    assert distance == pytest.approx(3.0)
    assert diffs == (
        similarity.Difference(
            "lfo", "depth", "10", "invalid (120)", 3.0, invalid=True
        ),
    )
    assert diffs[0].text() == "depth: 10 → invalid (120) (out of range)"


def test_an_undocumented_byte_still_counts() -> None:
    a = tone()
    b = bytearray(a)
    b[6] = 9
    distance, diffs = similarity.compare(a, bytes(b), SPEC)
    assert distance == pytest.approx(0.5)
    assert diffs == (similarity.Difference("other", "byte 6", "0", "9", 0.5),)


def test_ignored_bytes_never_count() -> None:
    a = tone()
    b = bytearray(a)
    b[0] = 90
    b[2] = 8
    assert similarity.compare(a, bytes(b), SPEC) == (0.0, ())


def test_find_similar_pairs_within_a_wave_only() -> None:
    rows = [
        Row(3, "tone", tone(level=70)),
        Row(1, "tone", tone(level=64)),
        Row(2, "tone", bytes([65, 65, 8, 64, 1, 10, 0, 0])),
        Row(4, "tone", bytes([65, 65, 0xFF, 64, 1, 10, 0, 0])),
        Row(5, "patch", tone()),
    ]
    report = similarity.find_similar(rows, SPEC)
    assert report.scanned == 3
    assert report.unverified == 1
    assert report.truncated == 0
    assert report.cancelled is False
    (pair,) = report.pairs
    assert (pair.a.id, pair.b.id) == (1, 3)
    expected = 5.0 * (0.35 + 0.65 * 6 / 127)
    assert pair.distance == pytest.approx(expected)
    assert pair.score == pytest.approx(100.0 - expected)
    assert pair.reason == "level: 64 → 70"


def test_rows_the_exact_check_already_pairs_are_left_to_it() -> None:
    rows = [
        Row(1, "tone", tone(), sound_digest="same"),
        Row(2, "tone", tone(), sound_digest="same"),
    ]
    assert similarity.find_similar(rows, SPEC).pairs == ()


def test_a_project_compare_replaces_the_field_table() -> None:
    def by_bytes(
        a: bytes, b: bytes
    ) -> tuple[float, tuple[similarity.Difference, ...]]:
        return 2.5, (similarity.Difference("region", "body", "x", "y", 2.5),)

    spec = similarity.SimilaritySpec(
        kind="tone", record_bytes=8, bucket_key=wave, compare=by_bytes
    )
    assert similarity.compare(tone(), tone(level=1), spec)[0] == 2.5
    report = similarity.find_similar(
        [Row(1, "tone", tone()), Row(2, "tone", tone(level=1))], spec
    )
    assert report.pairs[0].score == pytest.approx(97.5)
