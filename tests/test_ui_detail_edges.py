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

"""Detail edges: preamble, no differences, invalid note, keys, copies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib import similarity
from vinsynlib.ui import detail
from vinsynlib.ui.hints import KeyHints


@dataclass(frozen=True)
class Row:
    id: int
    name: str
    source_path: str = ""
    source_slot: int | None = None


INVALID_NOTE = (
    "A value marked out of range is outside what the manual allows; "
    "what the unit does with it is not documented."
)


def test_exports() -> None:
    assert detail.__all__ == ["RecordDetailScreen", "compare_lines"]


def test_the_preamble_follows_the_score() -> None:
    pair = similarity.SimilarPair(Row(1, "A"), Row(2, "B"), 100.0, 0.0)
    assert detail.compare_lines(
        pair, preamble=["Both voices play the same waveform."]
    ) == [
        "A: id 1 'A'",
        "B: id 2 'B'",
        "",
        "Similarity 100.0 / 100 — a ranking, not a probability.",
        "Both voices play the same waveform.",
        "",
        "No parameter differs.",
    ]


def test_an_out_of_range_value_gets_the_note() -> None:
    diff = similarity.Difference(
        "lfo", "depth", "1", "invalid (200)", 3.0, True
    )
    pair = similarity.SimilarPair(
        Row(1, "A", "", 4), Row(2, "B"), 97.0, 3.0, (diff,)
    )
    lines = detail.compare_lines(pair)
    assert lines[0] == "A: id 1 'A'"
    assert lines[-3:] == [
        "  depth: 1 → invalid (200) (out of range)",
        "",
        INVALID_NOTE,
    ]


def test_equal_weights_keep_their_order() -> None:
    diffs = tuple(
        similarity.Difference("p", name, "0", "1", 1.0) for name in "xyz"
    )
    pair = similarity.SimilarPair(Row(1, "A"), Row(2, "B"), 97.0, 3.0, diffs)
    assert detail.compare_lines(pair)[-3:] == [
        "  x: 0 → 1",
        "  y: 0 → 1",
        "  z: 0 → 1",
    ]


def test_rows_of_any_shape_are_described() -> None:
    pair = similarity.SimilarPair(object(), object(), 80.0, 20.0)
    lines = detail.compare_lines(pair)
    assert lines[:2] == ["A: id ? ''", "B: id ? ''"]


def test_lines_are_a_copy_of_strings() -> None:
    source = ["a", "b"]
    screen = detail.RecordDetailScreen(source, title="Voice")
    lines = screen.lines
    lines.append("c")
    source.append("d")
    assert screen.lines == ["a", "b"]


class DetailApp(App[None]):
    def __init__(self, screen: detail.RecordDetailScreen) -> None:
        super().__init__()
        self.detail = screen
        self.closed = False

    def compose(self) -> ComposeResult:
        yield from []

    def on_mount(self) -> None:
        def closed(_: None) -> None:
            self.closed = True

        self.push_screen(self.detail, closed)


@pytest.mark.parametrize("key", ["escape", "q", "d"])
async def test_each_close_key(key: str) -> None:
    screen = detail.RecordDetailScreen(["x"])
    async with DetailApp(screen).run_test() as pilot:
        await pilot.pause()
        await pilot.press(key)
        await pilot.pause()
        assert cast(DetailApp, pilot.app).closed


async def test_scroll_keys_move_and_keep_the_window_open() -> None:
    screen = detail.RecordDetailScreen(
        [f"line {n}" for n in range(200)], title="Voice: [Pad]"
    )
    async with DetailApp(screen).run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        scroll = screen.query_one("#record-detail-scroll")
        assert scroll.has_focus
        await pilot.press("end")
        await pilot.pause()
        bottom = scroll.scroll_y
        assert bottom > 0
        await pilot.press("pageup", "up")
        await pilot.pause()
        assert scroll.scroll_y < bottom
        await pilot.press("home")
        await pilot.pause()
        assert scroll.scroll_y == 0
        await pilot.press("pagedown", "down")
        await pilot.pause()
        assert scroll.scroll_y > 0
        title = screen.query_one("#record-detail-title", Static)
        assert str(title.render()) == "Voice: [Pad]"
        legend = screen.query_one(KeyHints)
        assert "d / esc / q close" in legend.blocks
        assert not cast(DetailApp, pilot.app).closed
