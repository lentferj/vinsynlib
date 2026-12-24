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
# tg500ed/screens/help.py (format_help) and tg500ed/app.py (HelpModal)
# (tg500ed, GPL-2.0-or-later).

"""Structured help: a layout and a window, with no prose of their own.

Help is kept as data -- section titles and ``(keys, description)`` rows --
so the same content can be rendered as plain text, shown in a window, or
tested without a terminal.  The layout wraps long descriptions under their
own column instead of hard-wrapping the source text, which keeps the key
column scannable.  This module ships no help content; each caller passes
its own sections.
"""

from __future__ import annotations

from textwrap import wrap
from typing import ClassVar, TypeAlias

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from .hints import Legend

__all__ = ["HelpModal", "HelpSections", "format_help", "render_help"]

HelpSections: TypeAlias = tuple[tuple[str, tuple[tuple[str, str], ...]], ...]

#: Key field width and the column where descriptions start.
_KEY_WIDTH = 14
_KEY_COLUMN = _KEY_WIDTH + 2


def format_help(sections: HelpSections, *, width: int = 78) -> str:
    """Render ``sections`` as plain text with aligned, wrapped descriptions.

    Sections are separated by a blank line.  Each row is a key padded to a
    fixed column followed by its description; descriptions wrap under that
    column.  A key of 14 or more characters gets its own line, and a row
    whose key is ``""`` is a paragraph.  Every line is rstrip-ed and the
    result ends with a single newline.
    """
    lines: list[str] = []
    desc_width = max(20, width - _KEY_COLUMN)
    for title, rows in sections:
        if lines:
            lines.append("")
        lines.append(title)
        for key, description in rows:
            parts = wrap(description, width=desc_width) or [""]
            if key == "":
                lines.extend(" " * _KEY_COLUMN + part for part in parts)
            elif len(key) >= _KEY_WIDTH:
                lines.append("  " + key)
                lines.extend(" " * _KEY_COLUMN + part for part in parts)
            else:
                prefix = "  " + key.ljust(_KEY_WIDTH)
                lines.append(prefix + parts[0])
                lines.extend(" " * _KEY_COLUMN + part for part in parts[1:])
    return "\n".join(line.rstrip() for line in lines) + "\n"


def render_help(
    sections: HelpSections,
    *,
    footer: str | None = None,
    width: int = 78,
) -> str:
    """``format_help`` plus an optional wrapped footer."""
    text = format_help(sections, width=width)
    if footer:
        text += "\n" + "\n".join(wrap(footer, width=width)) + "\n"
    return text


class HelpModal(ModalScreen[None]):
    """The key map, opened with ``?``.

    It shows the caller's ``sections`` and nothing else: this window ships no
    prose of its own.  The caller supplies the content and, optionally, a
    title and a footer.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close", show=False),
        Binding("q", "close", "Close", show=False),
        Binding("question_mark", "close", "Close", show=False),
    ]

    DEFAULT_CSS = """
    HelpModal { align: center middle; }
    #help-scroll {
        width: 90%;
        max-width: 120;
        height: auto;
        max-height: 85%;
        padding: 1 2;
        border: round $panel;
    }
    #help { width: 100%; height: auto; }
    #help-title { width: 90%; max-width: 120; text-style: bold; }
    """

    def __init__(
        self,
        sections: HelpSections,
        *,
        title: str = "",
        footer: str | None = None,
    ) -> None:
        super().__init__()
        self._sections = sections
        self._title = title
        self._footer = footer

    @property
    def sections(self) -> HelpSections:
        """The sections this window renders."""
        return self._sections

    def compose(self) -> ComposeResult:
        if self._title:
            yield Static(self._title, id="help-title", markup=False)
        with VerticalScroll(id="help-scroll"):
            yield Static(
                render_help(self._sections, footer=self._footer),
                id="help",
                markup=False,
            )
        yield Legend(("↑↓ scroll", "? / esc / q close"))

    def on_mount(self) -> None:
        self.query_one("#help-scroll", VerticalScroll).focus()

    def action_close(self) -> None:
        self.dismiss(None)
