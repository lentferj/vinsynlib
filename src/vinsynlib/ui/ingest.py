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
# tg500ed.screens.library_ingest_progress
# (tg500ed, GPL-2.0-or-later).

"""The ingest progress window.

It shows a progress bar, the current item and a status line while an
import runs.  The stop request is cooperative: ``esc`` or ``q`` asks the
worker to stop after the current unit, and the window stays open until
the caller closes it when the worker is done.  Every update is safe
before mount and after removal.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import ProgressBar, Static

from .hints import Legend
from .status import status_class

__all__ = ["IngestProgressScreen"]

_log = logging.getLogger(__name__)


class IngestProgressScreen(ModalScreen[None]):
    """Show ``done/total``, the current item and a progress bar."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "request_stop", "Stop"),
        Binding("q", "request_stop", "Stop"),
    ]

    CSS = """
    IngestProgressScreen { align: center middle; }
    #ingest-progress-dialog {
        width: 78; height: auto; padding: 1 2; border: thick $accent;
    }
    #ingest-progress-title { height: auto; text-style: bold; }
    #ingest-progress-bar { height: auto; padding: 1 0; }
    #ingest-progress-current { height: auto; }
    #ingest-progress-status { height: auto; padding-top: 1; }
    #ingest-progress-status.attention {
        background: $warning; color: #101010; text-style: bold;
    }
    #ingest-progress-status.refused {
        background: $error; color: $text; text-style: bold;
    }
    """

    def __init__(
        self,
        verb: str = "importing",
        on_stop: Callable[[], None] | None = None,
        *,
        unit_word: str = "file",
    ) -> None:
        super().__init__()
        self.done: int = 0
        self.total: int = 0
        self.current: str = ""
        self._verb = str(verb) if str(verb) else "importing"
        self._on_stop = on_stop
        self._unit_word = str(unit_word)
        self._should_stop = False
        self._status = ""
        self._leave_when_resumed = False

    @property
    def verb(self) -> str:
        return self._verb

    @verb.setter
    def verb(self, value: str) -> None:
        self._verb = str(value)
        self._redraw()

    @property
    def unit_word(self) -> str:
        return self._unit_word

    @property
    def should_stop(self) -> bool:
        return self._should_stop

    def compose(self) -> ComposeResult:
        with Vertical(id="ingest-progress-dialog"):
            yield Static("", id="ingest-progress-title", markup=False)
            yield ProgressBar(
                total=max(self.total, 1),
                show_eta=True,
                id="ingest-progress-bar",
            )
            yield Static("", id="ingest-progress-current", markup=False)
            yield Static("", id="ingest-progress-status", markup=False)
            yield Legend((f"esc / q stop after this {self._unit_word}",))

    def on_mount(self) -> None:
        self._redraw()

    def _redraw(self) -> None:
        try:
            self.query_one("#ingest-progress-title", Static).update(
                f"{self._verb} {self.done}/{self.total}"
            )
            self.query_one("#ingest-progress-current", Static).update(
                self.current or "preparing ..."
            )
            status = self.query_one("#ingest-progress-status", Static)
            text = self._status
            status.update(text)
            kind = status_class(text)
            if self._should_stop and not kind:
                kind = "attention"
            status.remove_class("attention")
            status.remove_class("refused")
            if kind:
                status.add_class(kind)
            bar = self.query_one("#ingest-progress-bar", ProgressBar)
            bar.update(
                total=max(self.total, 1),
                progress=min(self.done, max(self.total, 1)),
            )
        except NoMatches:
            return

    def set_progress(
        self, done: int, total: int, current: str | Path = ""
    ) -> None:
        """Update the counters and the current item; safe after removal."""
        self.done = max(0, int(done))
        self.total = max(0, int(total))
        self.current = str(current)
        self._redraw()

    def set_status(self, text: str) -> None:
        """Replace the status line; safe before mount and after removal."""
        self._status = str(text)
        self._redraw()

    def request_stop(self) -> None:
        """Record a cooperative stop request; ``on_stop`` fires only once."""
        if self._should_stop:
            return
        self._should_stop = True
        self.set_status(f"stopping after the current {self._unit_word} ...")
        if self._on_stop is not None:
            try:
                self._on_stop()
            except Exception as exc:
                _log.error("ingest stop callback failed: %s", exc)

    def action_request_stop(self) -> None:
        self.request_stop()

    def dismiss_if_present(self) -> bool:
        """Close this window without popping another screen.

        Returns ``True`` when this call closed the screen and ``False``
        when it was not on top (or not mounted).  If it is in the stack
        below another screen it is marked to close when resumed.
        """
        try:
            app = self.app
        except RuntimeError:
            return False
        if app.screen is self:
            app.pop_screen()
            return True
        if self in app.screen_stack:
            self._leave_when_resumed = True
            return False
        return False

    def on_screen_resume(self, _event: object = None) -> None:
        """Pop once a covering screen has gone, if we were asked to leave."""
        if self._leave_when_resumed and self.app.screen is self:
            self.app.pop_screen()
