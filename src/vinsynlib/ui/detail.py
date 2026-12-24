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
# This module's behaviour and public API are ported from
# tg500ed/recorddetail.py (RecordDetailScreen) and
# tg500ed/screens/library_dedupe.py (compare_lines)
# (tg500ed, GPL-2.0-or-later).

"""The lines are the project's, the window and the pair layout are shared."""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from ..similarity import SimilarPair
from .hints import Legend

__all__ = ["RecordDetailScreen", "compare_lines"]


def compare_lines(
    pair: SimilarPair, *, preamble: Sequence[str] = ()
) -> list[str]:
    """The full comparison of one pair, as plain lines."""

    def describe(label: str, row: object) -> str:
        row_id = getattr(row, "id", "?")
        name = getattr(row, "name", "")
        source_path = str(getattr(row, "source_path", "") or "")
        source_slot = getattr(row, "source_slot", None)
        text = f"{label}: id {row_id} '{name}'"
        if source_path:
            text += f" · {source_path}"
            if source_slot is not None:
                text += f" · slot {source_slot}"
        return text

    lines = [
        describe("A", pair.a),
        describe("B", pair.b),
        "",
        f"Similarity {pair.score:.1f} / 100 — a ranking, not a probability.",
        *[str(line) for line in preamble],
        "",
    ]
    if not pair.differences:
        lines.append("No parameter differs.")
        return lines
    lines.append(f"{len(pair.differences)} parameter(s) differ (A → B):")
    for diff in sorted(pair.differences, key=lambda d: -d.weight):
        lines.append(f"  {diff.text()}")
    if pair.has_invalid:
        lines.append("")
        lines.append(
            "A value marked out of range is outside what the manual allows; "
            "what the unit does with it is not documented."
        )
    return lines


class RecordDetailScreen(ModalScreen[None]):
    """A scrollable, read-only view of one record's detail lines."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close"),
        Binding("d", "close", "Close"),
        Binding("down", "scroll_down", "Down", show=False),
        Binding("up", "scroll_up", "Up", show=False),
        Binding("pagedown", "page_down", "Page down", show=False),
        Binding("pageup", "page_up", "Page up", show=False),
        Binding("home", "scroll_home", "Top", show=False),
        Binding("end", "scroll_end", "Bottom", show=False),
    ]

    DEFAULT_CSS = """
    RecordDetailScreen { align: center middle; }
    #record-detail-dialog {
        width: 96%; max-width: 110; height: 90%;
        padding: 1 2; border: thick $accent; background: $surface;
    }
    #record-detail-title { height: auto; text-style: bold; }
    #record-detail-scroll { height: 1fr; }
    #record-detail-text { width: 100%; height: auto; }
    """

    def __init__(self, lines: Sequence[str], *, title: str = "Detail") -> None:
        super().__init__()
        self._lines = [str(line) for line in lines]
        self._title = str(title)

    @property
    def lines(self) -> list[str]:
        """The detail lines, as a new list."""
        return list(self._lines)

    def compose(self) -> ComposeResult:
        """Build the title, the scrollable text and the key legend."""
        with Vertical(id="record-detail-dialog"):
            yield Static(self._title, id="record-detail-title", markup=False)
            with VerticalScroll(id="record-detail-scroll"):
                yield Static(
                    "\n".join(self._lines),
                    id="record-detail-text",
                    markup=False,
                )
            yield Legend(("↑↓ PgUp/PgDn scroll", "d / esc / q close"), cap=4)

    def on_mount(self) -> None:
        """Focus the scroll area so the keys work at once."""
        self.query_one("#record-detail-scroll", VerticalScroll).focus()

    def _scroll(self) -> VerticalScroll:
        return self.query_one("#record-detail-scroll", VerticalScroll)

    def action_close(self) -> None:
        """Dismiss the window."""
        self.dismiss(None)

    def action_scroll_down(self) -> None:
        """Scroll one line down."""
        self._scroll().scroll_down()

    def action_scroll_up(self) -> None:
        """Scroll one line up."""
        self._scroll().scroll_up()

    def action_page_down(self) -> None:
        """Scroll one page down."""
        self._scroll().scroll_page_down()

    def action_page_up(self) -> None:
        """Scroll one page up."""
        self._scroll().scroll_page_up()

    def action_scroll_home(self) -> None:
        """Scroll to the top."""
        self._scroll().scroll_home()

    def action_scroll_end(self) -> None:
        """Scroll to the bottom."""
        self._scroll().scroll_end()
