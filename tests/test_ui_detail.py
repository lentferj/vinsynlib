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

"""The record detail window and the lines comparing a similar pair."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from textual.app import App, ComposeResult
from textual.widgets import Static

from vinsynlib import similarity
from vinsynlib.ui import detail


@dataclass(frozen=True)
class Row:
    id: int
    name: str
    source_path: str = ""
    source_slot: int | None = None


def test_compare_lines_names_both_rows_and_every_difference() -> None:
    pair = similarity.SimilarPair(
        Row(3, "Pad", "/disk/a.syx", 12),
        Row(9, "Pad 2"),
        91.25,
        8.75,
        (
            similarity.Difference("amp", "level", "64", "70", 1.5),
            similarity.Difference("osc", "mode", "1", "2", 7.25),
        ),
    )
    assert detail.compare_lines(pair) == [
        "A: id 3 'Pad' · /disk/a.syx · slot 12",
        "B: id 9 'Pad 2'",
        "",
        "Similarity 91.2 / 100 — a ranking, not a probability.",
        "",
        "2 parameter(s) differ (A → B):",
        "  mode: 1 → 2",
        "  level: 64 → 70",
    ]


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


async def test_the_window_shows_the_lines_and_d_closes_it() -> None:
    screen = detail.RecordDetailScreen(["voice: Pad", "", "level 64"])
    async with DetailApp(screen).run_test() as pilot:
        await pilot.pause()
        text = screen.query_one("#record-detail-text", Static)
        assert str(text.render()) == "voice: Pad\n\nlevel 64"
        title = screen.query_one("#record-detail-title", Static)
        assert str(title.render()) == "Detail"
        await pilot.press("d")
        await pilot.pause()
        assert cast(DetailApp, pilot.app).closed
