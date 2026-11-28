# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""The library browser and the device adapters it hands off to.

The screen owns the flow; the project owns the device. A bank of rows goes
out, a preview verdict comes back, and no MIDI is imported or performed
here. Keeping the seam as Protocols rather than a base class lets each
instrument declare only the capabilities it actually has. A read-mostly
instrument such as rxved can be a :class:`CaptureSource` and never
implement :class:`Sender` or :class:`Previewer` at all -- the screen asks
before it offers a key, instead of assuming a write path that the hardware
does not have.

The hand-off is deliberately a frozen snapshot. The library never writes
to a device and a send never writes to the store; the project's own import
executor takes the bank from here with its usual gate, backup and
read-back verify. Rows carry the library's ``favourite`` and ``rating``
annotations, and the bank carries ``library_selection``, so a downstream
mapping screen may offer the same filters it would in the library while a
file import stays filter-free.

Preview outcomes are data, not a message string: a load that reads back
differently only in ROM-remap bits is a remap, not a mismatch, and a locked
write gate refuses before anything is sent. The caller decides what to
show; the adapter only says what happened and whether it auditioned.

The adapters themselves are plain Protocols with no Textual types; the
browser built on them has Textual in its class bases. Importing this
module therefore needs the ``ui`` extra, which is the price of keeping
the screen here beside the contracts it hands off to.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol, cast, runtime_checkable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.markup import escape as markup_escape
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from .. import favorites as favorites_module
from ..syxdb import SyxLibrary
from .modals import ChoiceScreen, RatingFilter, RatingFilterScreen
from .prompt import PromptScreen
from .protocol import AppProtocol

__all__ = [
    "PREVIEW_FAILED",
    "PREVIEW_MISMATCH",
    "PREVIEW_REFUSED",
    "PREVIEW_REMAP",
    "PREVIEW_VERIFIED",
    "CaptureSource",
    "LibraryScreen",
    "PreviewResult",
    "Previewer",
    "Sender",
    "SourceBank",
    "SourceRow",
]

#: The read-back matched the record byte for byte.
PREVIEW_VERIFIED = "verified"
#: The read-back differs only where the unit rewrites sample references.
PREVIEW_REMAP = "remap"
#: The read-back differs somewhere that matters.
PREVIEW_MISMATCH = "mismatch"
#: The write gate was locked; nothing was sent.
PREVIEW_REFUSED = "refused"
#: The exchange itself failed before a verdict could be reached.
PREVIEW_FAILED = "failed"


@dataclass(frozen=True)
class SourceRow:
    """One row of a send hand-off, copied out of the library.

    ``slot`` is the library's source slot when there is one; a row built
    from a file import may have none. The annotations travel with the
    bytes so the receiving screen can narrow a library selection without
    reaching back into the store.
    """

    name: str
    record: bytes
    kind: str
    slot: int | None = None
    favourite: bool = False
    rating: int = 0


@dataclass(frozen=True)
class SourceBank:
    """A labelled, immutable bank of rows handed to :class:`Sender`.

    ``library_selection`` says the rows came from the library rather than
    a file, so a downstream screen may offer the library's favourite and
    rating filters on this bank only.
    """

    label: str
    rows: tuple[SourceRow, ...] = ()
    library_selection: bool = False


@dataclass(frozen=True)
class PreviewResult:
    """What a preview did, as one of the module's outcome constants.

    ``detail`` carries the remap summary, the first differing offset, or
    the arming key that a refusal names. ``played`` records whether an
    audition actually happened, so a failed audition is not reported as
    a successful one.
    """

    outcome: str
    detail: str = ""
    played: bool = False


@runtime_checkable
class CaptureSource(Protocol):
    """Project-side capture: the device reads have already happened.

    The library calls this to learn what the project found, never to
    drive the exchange. ``items`` is ``(slot, name, record, kind)`` in
    device order; a read-mostly adapter may implement only this protocol.
    """

    def label(self) -> str: ...

    def items(self) -> list[tuple[int, str, bytes, str]]: ...


@runtime_checkable
class Sender(Protocol):
    """The project's whole write flow, gates included.

    A bank arrives as a frozen snapshot; this adapter decides how it is
    planned, backed up, written, verified and undone. Instruments with no
    write path simply do not implement this protocol.
    """

    def send(self, bank: SourceBank) -> None: ...


@runtime_checkable
class Previewer(Protocol):
    """Load, read back and classify a record without storing anything.

    The adapter owns the write-gate check and reports a
    :data:`PREVIEW_REFUSED` result when it is locked.
    """

    def preview(self, record: bytes, kind: str) -> PreviewResult: ...


def _literal(text: Any) -> str:
    """Stored text as markup that renders as itself, never as a tag."""
    return markup_escape(str(text))


def _added_text(record: Any) -> str:
    """The import time in local wall-clock form, blank when unset."""
    if not record.imported_at:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(record.imported_at))


def _coerce_library(value: Any) -> Any:
    """Turn a store or a path into an open store.

    Duck-typed on ``list_records`` so a store built by another import of
    :mod:`vinsynlib.syxdb` still counts as one. A path is opened without a
    codec: reads work, inserts wait for an adopter to pass a store that
    knows the record layout. ``None`` is a wiring mistake, not a request
    for the default path -- unlike the sibling apps, this shared module
    has no application name to choose one, so the error names the remedy.
    An arbitrary object is never ``str()``-ed into a file name.
    """
    if callable(getattr(value, "list_records", None)):
        return value
    if value is None:
        raise ValueError(
            "library is required: pass a store or a path to SyxLibrary; "
            "this shared module has no app name to choose a default path"
        )
    try:
        path = os.fspath(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"library must be a store or a path, not "
            f"{type(value).__name__}; pass a store or an os.PathLike path"
        ) from exc
    return SyxLibrary(path)


class LibraryScreen(ModalScreen[None]):
    """A browser over the persistent sysex library.

    Every project-specific piece arrives in the constructor. The store is
    coerced once; device adapters and the gate stay opaque seams that later
    steps use without assuming a write path. The annotation keys write only
    to the store, and every one of them refuses while a chain owns the
    screen. Rows are read on the main thread -- there is no worker here --
    and a rebuild keeps the highlighted record rather than the row number,
    so toggling an annotation does not jump the cursor.
    """

    BINDINGS: ClassVar[list[Any]] = [
        Binding("f", "toggle_favourite", "Favourite"),
        Binding("asterisk", "set_rating", "Rating"),
        Binding("t", "edit_tags", "Tags"),
        Binding("n", "edit_note", "Note"),
        Binding("slash", "search", "Search"),
        Binding("V", "rating_filter", "Rating filter"),
        Binding("v", "cycle_view", "View"),
        Binding("s", "cycle_sort", "Sort"),
        Binding("escape", "close", "Close"),
        Binding("q", "quit", "Close"),
    ]

    DEFAULT_CSS = """
    LibraryScreen { align: center middle; }
    LibraryScreen #library-title { height: auto; padding: 0 1; }
    LibraryScreen > Vertical#library-dialog {
        width: 100%; height: 100%; border: thick $accent;
        background: $surface; padding: 1 2;
    }
    LibraryScreen #library-table { height: 1fr; }
    LibraryScreen #library-detail {
        height: auto; padding: 0 1; border-top: solid $panel;
    }
    LibraryScreen #library-status { height: auto; padding: 0 1; }
    LibraryScreen #library-status.refused {
        background: $error; color: $text; text-style: bold;
    }
    """

    def __init__(  # noqa: PLR0913 -- one keyword per injected application seam
        self,
        library: Any,
        *,
        favorites: Any = None,
        write_gate: Any = None,
        send_handler: Callable[[SourceBank], None] | None = None,
        previewer: Previewer | None = None,
        capture_source: CaptureSource | None = None,
        ui_state_path: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._library = _coerce_library(library)
        self._favorites = favorites
        self._write_gate = write_gate
        self._send_handler = send_handler
        self._previewer = previewer
        self._capture_source = capture_source
        self._ui_state_path = ui_state_path
        self._rows: list[Any] = []
        self._display: dict[int, str] = {}
        # The view is a question about the rows, not a mutation of them: all
        # three spellings map straight onto list_records' three-way flag.
        self._view = "all"
        self._search: str = ""
        self._rating_filter: RatingFilter | None = None
        self._order = "id"
        # Only a live chain sets this; opening the library never does.
        self._chain_live = False

    @property
    def chain_live(self) -> bool:
        """Whether an interactive chain owns the screen right now."""
        return self._chain_live

    def compose(self) -> ComposeResult:
        with Vertical(id="library-dialog"):
            yield Static("", id="library-title")
            table: DataTable[Any] = DataTable(
                id="library-table", cursor_type="row"
            )
            table.add_column("id", key="id")
            table.add_column("name", key="name")
            table.add_column("★", key="rating", width=5)
            table.add_column("♥", key="fav", width=3)
            table.add_column("kind", key="kind")
            table.add_column("source", key="source")
            table.add_column("slot", key="slot")
            table.add_column("added", key="added")
            yield table
            yield Static("", id="library-detail")
            yield Static("", id="library-status")

    def on_mount(self) -> None:
        self._refill_keeping_place()
        self.query_one("#library-table", DataTable).focus()

    # --- data -------------------------------------------------------------

    def _visible_records(self) -> list[Any]:
        """The rows the current view, search and rating filter admit.

        All three questions go to the store, so the table, the detail line
        and a later send see the same selection. A rating filter with zero
        stars is no filter at all -- that is how :class:`RatingFilterScreen`
        spells "clear" -- and an empty search is likewise every name.
        """
        favourites: bool | None = None
        if self._view == "favs":
            favourites = True
        elif self._view == "non-favs":
            favourites = False
        rating_equal: int | None = None
        rating_at_least: int | None = None
        flt = self._rating_filter
        if flt is not None and flt.stars > 0:
            if flt.at_least:
                rating_at_least = flt.stars
            else:
                rating_equal = flt.stars
        return cast(
            list[Any],
            self._library.list_records(
                search=self._search or None,
                favourites=favourites,
                rating_equal=rating_equal,
                rating_at_least=rating_at_least,
                order=self._order,
            ),
        )

    def _visible_rows(self) -> list[Any]:
        """The skeleton's spelling of :meth:`_visible_records`."""
        return self._visible_records()

    def _cursor_record(self) -> Any | None:
        table = self.query_one("#library-table", DataTable)
        row = table.cursor_row
        if not self._rows or row is None or row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def _cursor_id(self) -> int | None:
        record = self._cursor_record()
        return None if record is None else record.id

    def _rating_cell(self, record: Any) -> str:
        """The shared star rendering, or ``--`` when no favorites is wired."""
        if self._favorites is None:
            return "--"
        render = getattr(self._favorites, "rating_cell", None)
        if callable(render):
            return str(render(record.rating))
        return favorites_module.rating_cell(record.rating)

    def _refill_keeping_place(self) -> None:
        """Re-read the store, rebuild the table and keep the same record.

        ``clear`` discards both the cursor and the viewport, so both are
        captured first. The record id is the anchor: a row that moved in
        the ordering is followed, while a row that vanished falls back to
        its old index. The scroll offset is restored only when the rebuild
        left the row count and the cursor index unchanged -- otherwise
        the old offset would frame the wrong part of the new list.
        """
        table: DataTable[Any] = self.query_one("#library-table", DataTable)
        cursor_id = self._cursor_id()
        old_row = table.cursor_row or 0
        old_count = table.row_count
        old_scroll = table.scroll_y

        rows = self._visible_rows()
        self._rows = rows
        names = getattr(self._library, "display_names", None)
        self._display = names(rows) if callable(names) else {}

        table.clear()
        for record in rows:
            name = self._display.get(record.id, record.name)
            added = _added_text(record)
            slot = (
                "" if record.source_slot is None else str(record.source_slot)
            )
            table.add_row(
                str(record.id),
                _literal(name),
                self._rating_cell(record),
                "♥" if record.favourite else "",
                _literal(record.kind),
                _literal(record.source_kind or "-"),
                slot,
                added,
                key=str(record.id),
            )

        target_row = old_row
        if cursor_id is not None:
            for index, record in enumerate(rows):
                if record.id == cursor_id:
                    target_row = index
                    break
        if rows:
            table.move_cursor(row=min(target_row, len(rows) - 1))
            if old_count == len(rows) and target_row == old_row:
                with contextlib.suppress(Exception):
                    table.scroll_to(y=old_scroll, animate=False, force=True)
        self._update_detail()
        self._refresh_title()

    def _refresh_title(self) -> None:
        """Name the view, search, rating filter and order above the rows.

        A short suffix on the title is enough to tell a narrowed view from
        the whole library; the alternative -- a silent filter -- is how a
        user comes to believe rows have been deleted.
        """
        parts = [f"{len(self._rows)} row(s)"]
        if self._view == "favs":
            parts.append("favourites only")
        elif self._view == "non-favs":
            parts.append("non-favourites only")
        if self._search:
            parts.append(f"search {_literal(self._search)}")
        flt = self._rating_filter
        if flt is not None and flt.stars > 0:
            parts.append(f"rating {'≥' if flt.at_least else '='} {flt.stars}")
        parts.append(f"sort {self._order}")
        self.query_one("#library-title", Static).update(
            "[b]Sysex library[/b] — " + " · ".join(parts)
        )

    def _update_detail(self) -> None:
        """Show the highlighted record's provenance below the table."""
        detail = self.query_one("#library-detail", Static)
        record = self._cursor_record()
        if record is None:
            detail.update(
                "no records" if not self._rows else "no record selected"
            )
            return
        added = _added_text(record)
        parts = [
            f"id {record.id}",
            f"name {_literal(self._display.get(record.id, record.name))}",
            f"source {_literal(record.source_kind or '-')}",
        ]
        if record.source_path:
            parts.append(f"path {_literal(record.source_path)}")
        if record.source_label:
            parts.append(f"label {_literal(record.source_label)}")
        if record.source_slot is not None:
            parts.append(f"slot {record.source_slot}")
        parts.extend(
            (
                f"added {added}",
                f"tags {_literal(record.tags or '-')}",
                f"note {_literal(record.note or '-')}",
            )
        )
        detail.update(" · ".join(parts))

    def on_data_table_row_highlighted(
        self, event: DataTable.RowHighlighted
    ) -> None:
        if event.data_table is self.query_one("#library-table", DataTable):
            self._update_detail()

    # --- status -----------------------------------------------------------

    def _say(self, message: str, *, refused: bool = False) -> None:
        status = self.query_one("#library-status", Static)
        status.update(message)
        if refused:
            status.add_class("refused")
        else:
            status.remove_class("refused")
        app = self.app
        if isinstance(app, AppProtocol):
            app.notify_status(message, refused=refused)

    # --- keys -------------------------------------------------------------

    def _refuse_if_busy(self) -> bool:
        """Whether a live chain owns the screen; names the refusal when so.

        An interactive chain (import, capture, dedupe) owns the library until
        it finishes. Annotation keys must not write under it, and a modal
        opened before it started must not write when its callback lands.
        """
        if self._chain_live:
            self._say("busy — a chain is live; action refused", refused=True)
            return True
        return False

    def _require_favorites(self) -> bool:
        """Whether the favourite and rating keys have a store to speak for.

        The library rows themselves carry both flags, but a browser built
        without a favourites store has no place to show or source them; say
        so rather than writing annotations the user cannot see.
        """
        if self._favorites is None:
            self._say("no favourites store", refused=True)
            return True
        return False

    def _selected_record(self) -> Any | None:
        record = self._cursor_record()
        if record is None:
            self._say("no record selected", refused=True)
        return record

    def action_toggle_favourite(self) -> None:
        """Flip the highlighted row's favourite flag (``f``)."""
        if self._refuse_if_busy() or self._require_favorites():
            return
        record = self._selected_record()
        if record is None:
            return
        try:
            state = self._library.toggle_favourite(record.id)
        except (KeyError, ValueError) as exc:
            self._say(_literal(exc), refused=True)
            return
        name = _literal(self._display.get(record.id, record.name))
        self._refill_keeping_place()
        self._say(f"{name}: {'favourite on' if state else 'favourite off'}")

    def action_set_rating(self) -> None:
        """Pick a rating from 0 to 5 for the highlighted row (``*``)."""
        if self._refuse_if_busy() or self._require_favorites():
            return
        record = self._selected_record()
        if record is None:
            return
        choices = [
            "0 (none)" if stars == 0 else f"{stars} {'★' * stars}"
            for stars in range(6)
        ]

        def done(value: int | None) -> None:
            if value is None:
                return
            if self._refuse_if_busy():
                return
            try:
                self._library.set_rating(record.id, value)
            except (KeyError, ValueError) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refill_keeping_place()
            name = _literal(record.name)
            self._say(f"{name}: rating {value if value else 'cleared'}")

        self.app.push_screen(
            ChoiceScreen("Rating (0-5)", choices, current=record.rating), done
        )

    def action_edit_tags(self) -> None:
        """Replace the highlighted row's tags (``t``)."""
        if self._refuse_if_busy():
            return
        record = self._selected_record()
        if record is None:
            return

        def done(text: str | None) -> None:
            if text is None:
                return
            if self._refuse_if_busy():
                return
            try:
                self._library.set_tags(record.id, text)
            except (KeyError, ValueError) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refill_keeping_place()
            self._say(f"{_literal(record.name)}: tags updated")

        self.app.push_screen(
            PromptScreen("Tags (comma separated):", record.tags), done
        )

    def action_edit_note(self) -> None:
        """Replace the highlighted row's note (``n``)."""
        if self._refuse_if_busy():
            return
        record = self._selected_record()
        if record is None:
            return

        def done(text: str | None) -> None:
            if text is None:
                return
            if self._refuse_if_busy():
                return
            try:
                self._library.set_note(record.id, text)
            except (KeyError, ValueError) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refill_keeping_place()
            self._say(f"{_literal(record.name)}: note updated")

        self.app.push_screen(PromptScreen("Note:", record.note), done)

    def action_search(self) -> None:
        """Narrow by name (``/``); an empty prompt clears the search."""
        if self._refuse_if_busy():
            return

        def done(text: str | None) -> None:
            if text is None:
                return
            if self._refuse_if_busy():
                return
            needle = text.strip()
            self._search = needle
            self._refill_keeping_place()
            self._say(
                f"search: {_literal(needle)}" if needle else "search cleared"
            )

        self.app.push_screen(
            PromptScreen("Search by name:", self._search), done
        )

    def action_rating_filter(self) -> None:
        """Edit the rating filter (``V``); escape leaves it unchanged."""
        if self._refuse_if_busy():
            return
        current = self._rating_filter or RatingFilter(stars=0, at_least=True)

        def done(value: RatingFilter | None) -> None:
            if value is None:
                return
            if self._refuse_if_busy():
                return
            self._rating_filter = value if value.stars > 0 else None
            self._refill_keeping_place()
            flt = self._rating_filter
            if flt is None:
                self._say("rating filter cleared")
            else:
                how = "at least" if flt.at_least else "exactly"
                self._say(f"rating filter: {how} {flt.stars} star(s)")

        self.app.push_screen(RatingFilterScreen(current), done)

    def action_cycle_view(self) -> None:
        """Cycle all → favourites → non-favourites → all (``v``)."""
        if self._refuse_if_busy():
            return
        views = ("all", "favs", "non-favs")
        self._view = views[(views.index(self._view) + 1) % len(views)]
        self._refill_keeping_place()
        labels = {
            "all": "all records",
            "favs": "favourites only",
            "non-favs": "non-favourites only",
        }
        self._say(f"view: {labels[self._view]}")

    # The siblings spell this two ways; both mean the one key.
    action_cycle_views = action_cycle_view

    def action_cycle_sort(self) -> None:
        """Cycle id → name → rating → added → id (``s``)."""
        if self._refuse_if_busy():
            return
        orders = ("id", "name", "rating", "added")
        self._order = orders[(orders.index(self._order) + 1) % len(orders)]
        self._refill_keeping_place()
        self._say(f"sort: {self._order}")

    action_sort_cycle = action_cycle_sort

    def action_close(self) -> None:
        """Back out one layer of view state, then close (``escape``)."""
        if self._search:
            self._search = ""
            self._refill_keeping_place()
            self._say("search cleared")
            return
        if self._rating_filter is not None and self._rating_filter.stars > 0:
            self._rating_filter = None
            self._refill_keeping_place()
            self._say("rating filter cleared")
            return
        if self._view != "all":
            self._view = "all"
            self._refill_keeping_place()
            self._say("view: all records")
            return
        if self._chain_live:
            self._say("busy — a chain is live; close refused", refused=True)
            return
        self.dismiss(None)

    def action_quit(self) -> None:
        """Close outright (``q``), but never in the middle of a chain."""
        if self._chain_live:
            self._say("busy — a chain is live; close refused", refused=True)
            return
        self.dismiss(None)

    def on_unmount(self) -> None:
        self._chain_live = False
