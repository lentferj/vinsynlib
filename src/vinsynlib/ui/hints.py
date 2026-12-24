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

"""The footer legend, in one widget.

Every one of these programs replaced Textual's ``Footer`` with a legend
that wraps rather than truncates -- a footer that silently drops its last
keys teaches the user those keys do not exist. The widget was then copied
into all nine, along with the text-wrapping helper it calls, which was
itself copied from rxved, which copied it from s3ked.

Because an uncapped legend can eat half the screen on a narrow terminal,
the widget now truncates at ``MAX_LINES`` lines, keeping the first lines
and ending with an explicit pointer (``MORE``) to the full list. The
pointer keeps the original concern addressed: no key is dropped silently,
the user is told where the rest live. Wrapping, not dropping, is still
the rule the cap is cut by -- only whole hints are ever dropped, and a
legend that already fits is left untouched.

The line cap (``MAX_LINES``) keeps a legend short on a narrow terminal; the
hint cap (``Legend``) keeps a window's list of keys short to begin with.
With ``strict``, a caller that promised a short legend fails loudly rather
than having its hints trimmed.

Three different constructors had grown up along the way: one read a module
global, one took the blocks as an argument, one built them from the
bindings. This one takes them as an argument and can build them if it is
not given any, so all three call sites work and none of them is the
special case.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from textual.app import ComposeResult
from textual.widgets import Static

from ..keys import CANONICAL_LEGEND, LEGEND_SEPARATOR, wrap_blocks

__all__ = [
    "KeyHints",
    "Legend",
    "LegendCapExceeded",
    "enforce_cap",
    "wrap_blocks",
]


class KeyHints(Static):
    """The legend, wrapped to the window and capped at ``MAX_LINES`` lines.

    A legend that already fits is rendered unchanged. One that would take
    more than ``MAX_LINES`` lines is cut to ``MAX_LINES`` *whole* hints,
    the last of which ends with ``MORE`` so the user knows the rest
    exist. The cut is made between blocks, never inside one.
    """

    # Cap on rendered lines. A class attribute so an app can override it.
    MAX_LINES = 2
    # Pointer appended to the last rendered line when truncating. Keep it
    # shorter than the narrowest width you support (the widget clamps at
    # 20): a pointer wider than the line is cut, because nothing else --
    # least of all a hint shown half-done -- is sacrificed for it.
    MORE = "… ? for all keys"

    DEFAULT_CSS = (
        "KeyHints { height: auto; background: $panel; padding: 0 1; }"
    )

    def __init__(
        self,
        blocks: Sequence[str] | None = None,
        *,
        separator: str = LEGEND_SEPARATOR,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._blocks = (
            tuple(blocks) if blocks is not None else CANONICAL_LEGEND
        )
        self._separator = separator

    @property
    def blocks(self) -> tuple[str, ...]:
        """The hints, in the order they are shown."""
        return self._blocks

    def on_mount(self) -> None:
        self._render_hints()

    def on_resize(self) -> None:
        self._render_hints()

    def _render_hints(self) -> None:
        # NOT named _render: Widget._render is Textual's own, and shadowing
        # it makes every layout pass ask a None for its height.
        width = max(self.size.width - 2, 20)
        text = wrap_blocks(self._blocks, width, self._separator)
        lines = text.split("\n")
        max_lines = max(self.MAX_LINES, 1)
        if len(lines) <= max_lines:
            self.update(text)
            return
        more = self.MORE
        kept = lines[: max_lines - 1]
        # The blocks the cap leaves no room for: wrap_blocks is walked
        # again, counting line breaks, so the kept lines stay
        # byte-identical to an uncapped render and the first dropped
        # block is found exactly. Cutting between blocks (rather than
        # slicing the wrapped text and backing off to a separator) is
        # what keeps a hint from ever being shown half-done, even when
        # the separator occurs inside the text of a hint.
        remaining: list[str] = []
        line = 0
        current = ""
        for block in self._blocks:
            if line >= max_lines - 1:
                remaining.append(block)
                continue
            candidate = (
                block if not current else current + self._separator + block
            )
            if len(candidate) > width and current:
                line += 1
                current = block
                if line >= max_lines - 1:
                    remaining.append(block)
        # Pack as many whole hints as fit beside the pointer. The first
        # hint that does not fit ends the line: it is not cut, and a
        # later hint must not jump ahead of it.
        room = max(width - len(more) - 1, 0)
        current = ""
        for block in remaining:
            candidate = (
                block if not current else current + self._separator + block
            )
            if len(candidate) > room:
                break
            current = candidate
        final = current + " " + more if current else more
        # Only a pointer wider than the line can still overflow; cut it
        # rather than let it wrap and cost another line.
        kept.append(final[:width])
        self.update("\n".join(kept))


def compose(blocks: Sequence[str], **kwargs: Any) -> ComposeResult:
    """A legend inside a ``compose``, for callers that want the widget."""
    yield KeyHints(blocks, **kwargs)


class LegendCapExceeded(ValueError):
    """A legend has more hints than its cap."""


def enforce_cap(
    blocks: Iterable[str], *, cap: int = 10, strict: bool = False
) -> tuple[str, ...]:
    """Return ``blocks`` trimmed to at most ``cap`` whole hints.

    With ``strict=True`` an over-long list raises :class:`LegendCapExceeded`
    instead of being trimmed. Trimming keeps order and whole hints only.
    """
    items = tuple(blocks)
    if len(items) <= cap:
        return items
    if strict:
        raise LegendCapExceeded(f"legend has {len(items)} hints, cap is {cap}")
    return items[:cap]


class Legend(KeyHints):
    """A legend widget that applies the hint cap at construction time."""

    def __init__(
        self,
        blocks: Sequence[str] | None = None,
        *,
        cap: int = 10,
        strict: bool = False,
        **kwargs: Any,
    ) -> None:
        chosen = (
            None
            if blocks is None
            else enforce_cap(blocks, cap=cap, strict=strict)
        )
        super().__init__(blocks=chosen, **kwargs)
        self._cap = cap

    @property
    def cap(self) -> int:
        """The maximum number of hints this legend accepts."""
        return self._cap
