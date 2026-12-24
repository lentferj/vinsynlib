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

"""Legend cap edges: exports, types, defaults and KeyHints unchanged."""

from __future__ import annotations

from textual.app import App, ComposeResult

from vinsynlib.keys import CANONICAL_LEGEND
from vinsynlib.ui import hints


def test_exports() -> None:
    assert hints.__all__ == [
        "KeyHints",
        "Legend",
        "LegendCapExceeded",
        "enforce_cap",
        "wrap_blocks",
    ]
    assert issubclass(hints.LegendCapExceeded, ValueError)


def test_enforce_cap_always_returns_a_tuple() -> None:
    assert hints.enforce_cap(["a", "b"]) == ("a", "b")
    assert hints.enforce_cap(iter(["a", "b", "c"]), cap=2) == ("a", "b")
    assert hints.enforce_cap([], cap=0) == ()


def test_strict_at_exactly_the_cap_is_fine() -> None:
    assert hints.enforce_cap(["a", "b"], cap=2, strict=True) == ("a", "b")


def test_no_blocks_means_the_canonical_legend_untrimmed() -> None:
    legend = hints.Legend(cap=2)
    assert legend.blocks == CANONICAL_LEGEND
    assert legend.cap == 2


def test_the_default_cap_is_ten() -> None:
    legend = hints.Legend(tuple(str(n) for n in range(15)))
    assert legend.cap == 10
    assert len(legend.blocks) == 10


def test_keyhints_still_takes_any_number_of_blocks() -> None:
    blocks = tuple(str(n) for n in range(15))
    assert hints.KeyHints(blocks).blocks == blocks
    assert hints.KeyHints.MAX_LINES == 2


class LegendApp(App[None]):
    def compose(self) -> ComposeResult:
        yield hints.Legend(("a one", "b two"), cap=10, id="legend")


async def test_the_legend_mounts_and_renders() -> None:
    async with LegendApp().run_test() as pilot:
        legend = pilot.app.query_one("#legend", hints.Legend)
        assert "a one" in str(legend.render())
