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
# This module's behaviour and public API are ported from tg500ed.ui.busy
# (tg500ed, GPL-2.0-or-later) and kwsed.busy (kwsed, GPL-2.0-or-later).

"""A reusable "please wait" popup with the blue travelling dots.

Nothing in here knows about an instrument, MIDI or a store, so the module
stays generic.  It offers two layers:

* :class:`BusyScreen` -- the modal itself: a title, the animated indicator
  and a message line that can be updated while work runs.  It swallows the
  keys that would otherwise reach the application underneath.
* :func:`run_busy` -- the one-call helper: show the popup, run ``work``
  (in a thread, so the dots animate, or inline for work that must stay on
  the UI thread, such as SQLite connections or widget building), take the
  popup down, then hand the result or the error to ``on_done`` on the UI
  thread.

Use the thread mode for device and network reads.  Use ``thread=False`` for
anything that touches widgets or a thread-bound database connection; the
popup is painted once before the work starts, but the dots stand still while
the UI thread is blocked.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any, ClassVar, TypeVar

from textual import events
from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import LoadingIndicator, Static

__all__ = ["BUSY_GROUP", "BusyScreen", "run_busy"]

#: Worker group of every :func:`run_busy` job, so a test (or a shutdown
#: handler) can wait for exactly these and nothing else.
BUSY_GROUP = "busy"

T = TypeVar("T")

_log = logging.getLogger(__name__)


class BusyScreen(ModalScreen[None]):
    """A modal that shows the animated indicator while work is under way.

    ``prefix`` names the widget ids (``<prefix>-dialog``, ``-title``,
    ``-spinner``, ``-status``), so a subclass keeps its own ids and CSS hooks.
    """

    prefix: ClassVar[str] = "busy"

    DEFAULT_CSS = """
    BusyScreen { align: center middle; }
    BusyScreen > Vertical {
        width: 68; height: auto; padding: 1 2; border: thick $accent;
    }
    BusyScreen .busy-title { height: auto; text-style: bold; }
    BusyScreen LoadingIndicator { height: 3; }
    BusyScreen .busy-status { height: auto; color: $text-muted; }
    BusyScreen .busy-status.attention {
        background: $warning; color: #101010; text-style: bold;
    }
    BusyScreen .busy-status.refused {
        background: $error; color: $text; text-style: bold;
    }
    """

    def __init__(
        self,
        message: str = "Working ...",
        *,
        title: str = "Please wait",
        waiting: str | None = None,
        swallow: Sequence[str] = ("escape", "q", "w"),
    ) -> None:
        super().__init__()
        self._message = str(message)
        self._title = str(title)
        self._waiting = waiting
        self._swallow = tuple(swallow)
        self._leave_when_resumed = False

    def compose(self) -> ComposeResult:
        prefix = self.prefix
        with Vertical(id=f"{prefix}-dialog"):
            yield Static(
                self._title,
                id=f"{prefix}-title",
                classes="busy-title",
                markup=False,
            )
            yield LoadingIndicator(id=f"{prefix}-spinner")
            yield Static(
                self._message,
                id=f"{prefix}-status",
                classes="busy-status attention",
                markup=False,
            )

    @property
    def message(self) -> str:
        """The current status line, as last set."""
        return self._message

    @property
    def swallow(self) -> tuple[str, ...]:
        """Keys swallowed while the popup is up."""
        return self._swallow

    def set_message(self, text: str) -> None:
        """Replace the message line; safe to call before the screen mounts."""
        self._message = str(text)
        try:
            self.query_one(f"#{self.prefix}-status", Static).update(
                self._message
            )
        except Exception as exc:
            _log.debug("busy status widget is not mounted", exc_info=exc)

    def action_wait(self) -> None:
        """Tell the user the work is still in progress."""
        self.set_message(self._waiting or "Still working; please wait ...")

    def on_key(self, event: events.Key) -> None:
        """Swallow configured keys so they cannot reach the app below."""
        if event.key in self._swallow:
            event.stop()
            event.prevent_default()
            self.action_wait()

    def close_when_resumed(self) -> None:
        """Leave as soon as this screen is on top again."""
        self._leave_when_resumed = True

    def on_screen_resume(self, _event: events.ScreenResume) -> None:
        """Pop once a covering screen has gone, if we were asked to leave."""
        if self._leave_when_resumed and self.app.screen is self:
            self.app.pop_screen()


def run_busy(  # noqa: C901, PLR0913 - the popup's few knobs are keyword-only
    app: App[Any],
    work: Callable[[], T],
    on_done: Callable[[T | None, BaseException | None], None] | None = None,
    *,
    title: str = "Please wait",
    message: str = "Working ...",
    thread: bool = True,
    screen_class: type[BusyScreen] = BusyScreen,
    swallow: Sequence[str] = ("escape", "q", "w"),
) -> BusyScreen:
    """Show the busy popup, run ``work``, take it down, then call ``on_done``.

    ``on_done(result, error)`` runs on the UI thread after the popup is gone;
    exactly one of the two is meaningful (``error`` is ``None`` on success).
    With ``thread=True`` the work runs in a worker thread and must not touch
    widgets; with ``thread=False`` it runs on the UI thread after the popup
    has been painted once.  Returns the popup, so a long job can call its
    :meth:`BusyScreen.set_message` (from a thread, via ``call_from_thread``).
    """
    screen = screen_class(message, title=title, swallow=swallow)
    app.push_screen(screen)

    def finish(result: T | None, error: BaseException | None) -> None:
        try:
            # Pop synchronously when on top; never dismiss() (it would pop
            # whatever screen is on top, which may be another modal).
            if app.screen is screen:
                app.pop_screen()
            elif screen in app.screen_stack:
                screen.close_when_resumed()
        except Exception as exc:
            _log.debug("busy screen could not be taken down", exc_info=exc)
        if on_done is not None:
            on_done(result, error)
        elif error is not None:
            _log.error("busy work failed with no on_done handler: %s", error)

    if thread:

        def threaded() -> None:
            try:
                result = work()
            except BaseException as exc:  # reported to on_done, never lost
                app.call_from_thread(finish, None, exc)
                return
            app.call_from_thread(finish, result, None)

        app.run_worker(
            threaded, thread=True, exit_on_error=False, group=BUSY_GROUP
        )
    else:

        async def inline() -> None:
            # Yield to the event loop so the popup paints before the UI
            # thread blocks on the work.
            await asyncio.sleep(0.05)
            try:
                result = work()
            except Exception as exc:
                finish(None, exc)
                return
            except BaseException as exc:
                finish(None, exc)
                raise
            finish(result, None)

        app.run_worker(inline(), exit_on_error=False, group=BUSY_GROUP)
    return screen
