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

"""The exact duplicate modal and the store helpers behind it.

The screen works through a store's public duplicate API only: it reads
:meth:`duplicate_groups`, tiers a group with the store's own codec, and
mutates through ``discard``/``hide``.  It carries no manufacturer bytes,
widths or defaults, so a caller supplies the store and its codec.
"""

from __future__ import annotations

import contextlib
import math
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from .confirm import ConfirmScreen
from .detail import RecordDetailScreen
from .detail import compare_lines as _default_compare_lines
from .help import HelpModal
from .library import Previewer, PreviewResult, markup_escape
from .modals import ChoiceScreen
from .prompt import PromptScreen

if TYPE_CHECKING:
    from ..config import Settings
    from ..syxdb import SyxRecord

__all__ = [
    "DedupeScreen",
    "discard",
    "duplicate_groups",
    "keep_best",
    "merge",
]


def duplicate_groups(library: Any) -> list[Any]:
    """The store's duplicate groups, with ``None`` read as none at all."""
    result = library.duplicate_groups()
    if result is None:
        return []
    return list(result)


def merge(lib: Any, id: Any, into: Any) -> None:
    """Discard row ``id``, folding its annotations into ``into``."""
    lib.discard(id, merge_into=into)


def discard(lib: Any, id: Any) -> None:
    """Hard-delete one row through the store's one-row discard."""
    lib.discard(id)


def keep_best(lib: Any, group: Any) -> int:
    """Fold every non-survivor in ``group`` into its best row.

    Per-row key/value refusals skip that one row; a SQLite failure is a
    store failure and propagates.  The survivor is never discarded even if
    a malformed group lists it among ``others``.  Returns how many discards
    succeeded.
    """
    best = group.best
    count = 0
    for other in group.others:
        if other.id == best.id:
            continue
        try:
            lib.discard(other.id, merge_into=best.id)
        except (KeyError, ValueError):
            continue
        count += 1
    return count


def _signature(group: Any) -> tuple[Any, ...]:
    """The identity a confirmation captures before any mutation."""
    return (
        group.kind,
        group.digest,
        group.best.id,
        tuple(other.id for other in group.others),
    )


class _SelectionChanged(Exception):
    """The confirmed group is absent from a fresh store report."""


@dataclass(frozen=True)
class _TableRow:
    """One displayed row, tied to its original group and signature."""

    group: Any
    record: Any
    signature: tuple[Any, ...]


def _row_cells(
    index: int, row: Any, tier: Any, extra: str | None = None
) -> list[str]:
    """The display cells, stored text escaped once at this boundary.

    Six cells, or seven when ``extra`` (already escaped) follows the id.
    """
    source = (
        getattr(row, "source_label", "")
        or getattr(row, "source_path", "")
        or ""
    )
    cells = [
        markup_escape(str(index)),
        markup_escape(str(row.id)),
    ]
    if extra is not None:
        cells.append(extra)
    cells.extend(
        [
            markup_escape(str(row.name)),
            markup_escape(str(row.kind)),
            markup_escape(str(tier)),
            markup_escape(str(source)),
        ]
    )
    return cells


_MAX_SCORE = 100.0
"""The top of the similarity score scale a batch-hide threshold lives on."""


def _batch_suffix(unchanged: list[Any], failures: list[str]) -> str:
    """The no-change and failure counts a batch hide appends, or ''."""
    parts: list[str] = []
    if unchanged:
        parts.append(f"{len(unchanged)} no change (already hidden)")
    if failures:
        more = ", …" if len(failures) > 1 else ""
        parts.append(f"{len(failures)} failed (first: {failures[0]}{more})")
    return "".join(f"; {part}" for part in parts)


def _parse_threshold(text: str) -> float | None:
    """A score threshold from 0 to 100, or None when the text is not one.

    Accepts ``89``, ``89.5`` and ``89 %``; NaN, infinities and anything
    outside 0-100 are refused.
    """
    cleaned = str(text).strip()
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0.0 or value > _MAX_SCORE:
        return None
    return value


def _format_threshold(value: float) -> str:
    """One decimal, or more when one decimal would misstate the value."""
    text = f"{value:.1f}"
    if float(text) != value:
        text = f"{value:g}"
    return text


def _default_threshold(score: Any) -> str:
    """A one-decimal default that never excludes the pair it came from."""
    try:
        value = float(score)
    except (TypeError, ValueError):
        return "90.0"
    if not math.isfinite(value):
        return "90.0"
    value = min(max(value, 0.0), _MAX_SCORE)
    text = f"{value:.1f}"
    if float(text) > value:
        text = f"{math.floor(value * 10) / 10:.1f}"
    return text


def _pair_score(pair: Any) -> float | None:
    """A pair's score as a finite float, or None when it has none."""
    score: Any = getattr(pair, "score", None)
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


class DedupeScreen(ModalScreen[None]):
    """Browse duplicate groups, fold duplicates, or hide one row.

    Clickless keys: ``k``/``b``/``enter`` keep the best row of the selected
    group, ``m`` merges the selected duplicate into its survivor, ``d``
    discards the selected row, ``H`` hides it without confirmation, ``r``
    reloads, and ``escape``/``q``/``backspace`` close.  Hard mutations ask
    through :class:`~vinsynlib.ui.confirm.ConfirmScreen`.  In the similar
    view ``B`` batch-hides one side of every shown pair at or above a score.

    ``extra_column`` is an optional ``(label, fn)`` pair, as on
    :class:`~vinsynlib.ui.library.LibraryScreen`: one more column after each
    id column, filled with ``fn(record)``.  As on the library screen the
    label and the cell are the consumer's own markup, rendered as given;
    an exception from ``fn`` renders as an empty cell.
    """

    BINDINGS: ClassVar[list[Any]] = [
        Binding("k", "keep_best", "Keep best"),
        Binding("b", "keep_best", "Keep best"),
        Binding("enter", "keep_best", "Keep best", priority=True),
        Binding("m", "merge", "Merge"),
        Binding("d", "discard", "Discard"),
        Binding("1", "hide_first", "Hide first", show=False),
        Binding("2", "hide_second", "Hide second", show=False),
        Binding("H", "hide", "Hide"),
        Binding("B", "batch_hide", "Batch hide"),
        Binding("s", "toggle_similar", "Similar sounds"),
        Binding("slash", "search", "Search", key_display="/"),
        Binding("left", "side_left", "Side left", show=False),
        Binding("right", "side_right", "Side right", show=False),
        Binding("tab", "side_toggle", "Toggle side", show=False),
        Binding("r", "reload", "Reload"),
        Binding("l", "preview", "Preview"),
        Binding("a", "toggle_auto_preview", "Auto-preview"),
        Binding("p", "toggle_auto_play", "Auto-play"),
        Binding("w", "toggle_write_gate", "Write gate"),
        Binding("question_mark", "help", "Help"),
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close"),
        Binding("backspace", "close", "Close"),
    ]

    DEFAULT_CSS = """
    DedupeScreen { align: center middle; }
    DedupeScreen > Vertical#dedupe-dialog {
        width: 100%; height: 100%; border: thick $accent;
        background: $surface; padding: 1 2;
    }
    DedupeScreen #dedupe-title {
        height: auto; padding: 0 1; text-style: bold;
    }
    DedupeScreen #dedupe-table { height: 1fr; }
    DedupeScreen #dedupe-status { height: auto; padding: 0 1; }
    DedupeScreen #dedupe-status.refused {
        background: $error; color: $text; text-style: bold;
    }
    DedupeScreen #dedupe-hint {
        height: auto; padding: 0 1; color: $text-muted;
    }
    """

    def __init__(  # noqa: PLR0913
        self,
        library: Any,
        *,
        similar_provider: (
            Callable[
                [
                    tuple[Any, ...],
                    Callable[[], bool],
                    Callable[[int, int], None],
                ],
                Any,
            ]
            | None
        ) = None,
        similar_kind: str | None = None,
        compare_lines: Callable[[Any], list[str]] | None = None,
        previewer: Previewer | None = None,
        preview_request: Callable[[Any], Any] | None = None,
        auto_preview: bool = True,
        write_gate: Any = None,
        arm_write: Callable[[Callable[[], Any]], Any] | None = None,
        on_changed: Callable[[], Any] | None = None,
        ui_state: tuple[Settings, str] | None = None,
        help_sections: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]
        | None = None,
        discard_guard: Callable[[SyxRecord], str | None] | None = None,
        title: str = "Library dedupe",
        extra_column: tuple[str, Callable[[Any], str]] | None = None,
    ) -> None:
        super().__init__()
        self._library = library
        self._extra_column = extra_column
        self._write_gate = write_gate
        self._on_changed = on_changed
        self._discard_guard = discard_guard
        self._title = str(title)
        self._status = ""
        self._rows: list[_TableRow] = []
        self._pending: object | None = None
        self._mounted = False
        self._unmounted = False
        # similar mode
        self._similar_provider = similar_provider
        self._similar_kind = similar_kind
        self._compare_lines = compare_lines or _default_compare_lines
        self._mode = "exact"
        self._side = "a"
        self._search = ""
        self._all_pairs: list[Any] = []
        self._pairs: list[Any] = []
        self._scan_token: object | None = None
        self._scan_cancel: threading.Event | None = None
        self._search_generation = 0
        self._scan_generation = 0
        # preview / host
        self._previewer = previewer
        self._preview_request = preview_request
        self._auto_preview_permission = bool(auto_preview)
        self._auto_preview = False
        self._auto_play = False
        self._preview_in_flight = False
        self._preview_timer: Any = None
        self._request_source: tuple[bytes, str] | None = None
        self._preview_anchor: tuple[Any, ...] | None = None
        self._preview_pending: tuple[Any, ...] | None = None
        self._arm_write = arm_write
        self._ui_state = ui_state
        self._help_sections = help_sections
        if ui_state is not None:
            settings, path = ui_state
            value = settings.load_ui_state(
                "library.autoplay", path, default=False
            )
            self._auto_play = value is True
            if self._auto_preview_permission:
                value = settings.load_ui_state(
                    "library.autopreview", path, default=False
                )
                self._auto_preview = value is True

    # --- construction and loading ------------------------------------------

    def compose(self) -> ComposeResult:
        with Vertical(id="dedupe-dialog"):
            yield Static(
                markup_escape(self._title),
                id="dedupe-title",
            )
            table: DataTable[Any] = DataTable(
                id="dedupe-table", cursor_type="row"
            )
            self._add_exact_columns(table)
            yield table
            yield Static("", id="dedupe-status")
            yield Static(self._hint_text(), id="dedupe-hint")

    def _hint_text(self) -> str:
        if self._mode == "similar":
            parts = [
                "enter: compare | 1/2: hide first/second | H: hide side | "
                "B: batch hide | left/right/tab: side | /: search | "
                "r: rescan | s: exact"
            ]
            if self._auto_preview_permission:
                parts.append("a: auto-preview")
            if self._help_sections is not None:
                parts.append("?: help")
            parts.append("esc/q/backspace: clear/back/close")
            return " | ".join(parts)
        parts = [
            "k/b/enter: keep best | m: merge | d: discard | H: hide | "
            "r: reload"
        ]
        if self._similar_provider is not None:
            parts.append("s: similar")
        if self._auto_preview_permission:
            parts.append("a: auto-preview")
        if self._help_sections is not None:
            parts.append("?: help")
        parts.append("esc/q/backspace: close")
        return " | ".join(parts)

    def _refresh_hint(self) -> None:
        if not self._mounted:
            return
        try:
            self.query_one("#dedupe-hint", Static).update(self._hint_text())
        except Exception:
            return

    def _extra_label(self) -> str | None:
        if self._extra_column is None:
            return None
        return str(self._extra_column[0])

    def _extra_cell(self, record: Any) -> str | None:
        """The extra cell as given (consumer markup, as on the library
        screen), '' when ``fn`` fails, None when unwired."""
        if self._extra_column is None:
            return None
        try:
            return str(self._extra_column[1](record))
        except Exception:
            return ""

    def _add_exact_columns(self, table: DataTable[Any]) -> None:
        table.add_column("group", key="group")
        table.add_column("id", key="id")
        label = self._extra_label()
        if label is not None:
            table.add_column(label, key="extra")
        table.add_column("name", key="name")
        table.add_column("kind", key="kind")
        table.add_column("tier", key="tier")
        table.add_column("source", key="source")

    def _add_similar_columns(self, table: DataTable[Any]) -> None:
        table.add_column("score", key="score")
        label = self._extra_label()
        table.add_column("id", key="id_a")
        if label is not None:
            table.add_column(label, key="extra_a")
        table.add_column("first", key="first")
        table.add_column("id", key="id_b")
        if label is not None:
            table.add_column(label, key="extra_b")
        table.add_column("second", key="second")
        table.add_column("what differs", key="differs")

    def _reset_table_columns(self, *, similar: bool) -> None:
        table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        table.clear(columns=True)
        if similar:
            self._add_similar_columns(table)
        else:
            self._add_exact_columns(table)

    def on_mount(self) -> None:
        self._mounted = True
        self._unmounted = False
        self._load(update_status=True)
        table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        if table.row_count:
            table.move_cursor(row=0)
        table.focus()
        self._cancel_preview_timer()
        self._reset_preview_anchor()

    def on_data_table_row_highlighted(self, event: Any) -> None:
        table = getattr(event, "data_table", None)
        if table is None or getattr(table, "id", None) != "dedupe-table":
            return
        self._schedule_auto_preview()

    def on_unmount(self) -> None:
        self._mounted = False
        self._unmounted = True
        self._invalidate_pending()
        self._cancel_scan()
        self._cancel_preview_timer()

    def _live(self) -> bool:
        if self._unmounted or not self._mounted:
            return False
        try:
            return bool(self.is_mounted)
        except Exception:
            return False

    def _invalidate_pending(self) -> None:
        self._pending = None

    def _say(self, message: str, *, refused: bool = False) -> None:
        self._status = str(message)
        if not self._mounted:
            return
        try:
            status = self.query_one("#dedupe-status", Static)
        except Exception:
            return
        status.update(markup_escape(self._status))
        if refused:
            status.add_class("refused")
        else:
            status.remove_class("refused")

    def _load(self, *, update_status: bool) -> str | None:
        """Re-read the store, rebuild the table, and report an error status.

        A successful rebuild leaves the status line alone unless
        ``update_status`` asks for the fresh summary, which lets a mutation
        show its own success sentence.  Any load failure writes its refusal
        and returns that message so a mutation never overwrites it.
        """
        self._invalidate_pending()
        table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        old_index, old_id = self._cursor_anchor(table)
        table.clear()
        self._rows = []

        try:
            codec = getattr(self._library, "codec", None)
        except Exception as exc:
            message = f"dedupe refused: {exc}"
            self._cancel_preview_timer()
            self._reset_preview_anchor()
            self._say(message, refused=True)
            return message
        if codec is None:
            message = "dedupe refused: no library codec"
            self._cancel_preview_timer()
            self._reset_preview_anchor()
            self._say(message, refused=True)
            return message

        try:
            groups, rows, valid_groups, failures = self._read_groups(
                codec, table
            )
        except Exception as exc:
            table.clear()
            self._rows = []
            self._cancel_preview_timer()
            self._reset_preview_anchor()
            message = f"dedupe refused: {exc}"
            self._say(message, refused=True)
            return message

        self._rows = rows
        self._restore_cursor(table, old_index, old_id)
        self._cancel_preview_timer()
        self._reset_preview_anchor()
        summary = self._summary(rows, groups, valid_groups, failures)
        if update_status:
            self._say(summary, refused=bool(failures))
        return None

    def _cursor_anchor(self, table: DataTable[Any]) -> tuple[int, Any]:
        old_index = table.cursor_row or 0
        old_id: Any = None
        if 0 <= old_index < len(self._rows):
            old_id = self._rows[old_index].record.id
        return old_index, old_id

    def _restore_cursor(
        self, table: DataTable[Any], old_index: int, old_id: Any
    ) -> None:
        if not self._rows:
            return
        target = min(max(old_index, 0), len(self._rows) - 1)
        if old_id is not None:
            for position, row_info in enumerate(self._rows):
                if row_info.record.id == old_id:
                    target = position
                    break
        table.move_cursor(row=target)

    def _summary(
        self,
        rows: list[_TableRow],
        groups: list[Any],
        valid_groups: int,
        failures: list[str],
    ) -> str:
        if not groups:
            summary = "no duplicates"
        else:
            summary = f"{valid_groups} duplicate group(s), {len(rows)} row(s)"
        if failures:
            summary += "; " + "; ".join(failures)
        return summary

    def _read_groups(
        self, codec: Any, table: DataTable[Any]
    ) -> tuple[list[Any], list[_TableRow], int, list[str]]:
        """Read and tier each group, retaining original group numbers."""
        groups = duplicate_groups(self._library)
        failures: list[str] = []
        rows: list[_TableRow] = []
        valid_groups = 0
        for index, group in enumerate(groups, start=1):
            digest = group.digest
            try:
                pairs = list(group.with_tiers(codec))
                best_id = group.best.id
                pairs.sort(
                    key=lambda pair: (pair[0].id != best_id, pair[0].id)
                )
            except (KeyError, ValueError) as exc:
                failures.append(f"skipped group {index} ({digest}): {exc}")
                continue
            valid_groups += 1
            signature = _signature(group)
            for row, tier in pairs:
                rows.append(
                    _TableRow(
                        group=group,
                        record=row,
                        signature=signature,
                    )
                )
                table.add_row(
                    *_row_cells(index, row, tier, self._extra_cell(row))
                )
        return groups, rows, valid_groups, failures

    # --- selection and confirmation ----------------------------------------

    def _cursor_row(self) -> _TableRow | None:
        if not self._live():
            return None
        try:
            table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        except Exception:
            return None
        index = table.cursor_row
        if index is None or index < 0 or index >= len(self._rows):
            return None
        return self._rows[index]

    def _ready(self) -> bool:
        return self._live() and self._pending is None

    def _consume(self, token: object) -> bool:
        if not self._live():
            return False
        if self._pending is not token:
            return False
        self._pending = None
        return True

    def _push_confirmation(
        self,
        prompt: str,
        confirm: str,
        on_yes: Callable[[], None],
    ) -> None:
        token = object()
        self._pending = token

        def decided(answer: bool | None) -> None:
            if not self._consume(token):
                return
            if answer:
                on_yes()

        self.app.push_screen(
            ConfirmScreen(
                markup_escape(prompt),
                confirm=confirm,
                cancel="Keep",
                danger=True,
            ),
            decided,
        )

    def _require_fresh(self, signature: tuple[Any, ...]) -> None:
        """Require the captured group still in a fresh store report.

        Malformed fresh groups are skipped exactly as the load skips them,
        so a bad earlier group cannot hide a later matching signature.
        """
        fresh = duplicate_groups(self._library)
        codec = getattr(self._library, "codec", None)
        if codec is None:
            raise ValueError("no library codec")
        for group in fresh:
            try:
                _ = tuple(group.with_tiers(codec))
                current = _signature(group)
            except (KeyError, ValueError):
                continue
            if current == signature:
                return
        raise _SelectionChanged

    def _guard_blocks(self, operation: str, ids: list[Any]) -> bool:
        """Check discard guard for ids. Say refusal and return True to stop."""
        guard = self._discard_guard
        if guard is None:
            return False
        for row_id in ids:
            message = self._guard_message(operation, row_id, guard)
            if message is None:
                continue
            if message and self._live():
                self._say(message, refused=True)
            return True
        return False

    def _guard_message(  # noqa: PLR0911
        self,
        operation: str,
        row_id: Any,
        guard: Callable[[SyxRecord], str | None],
    ) -> str | None:
        """Refusal message, '' to stop silently, or None to continue."""
        record, refusal = self._guard_record(operation, row_id)
        if refusal is not None:
            return refusal
        if record is None or not self._live():
            return ""
        try:
            reason = guard(record)
        except Exception as exc:
            if not self._live():
                return ""
            return (
                f"{operation} refused: row {row_id}: "
                f"discard guard failed: {exc}"
            )
        if not self._live():
            return ""
        if reason is None:
            return None
        return f"{operation} refused: row {row_id}: {reason}"

    def _guard_record(
        self, operation: str, row_id: Any
    ) -> tuple[Any | None, str | None]:
        try:
            record = self._library.get(row_id)
        except Exception as exc:
            return None, (
                f"{operation} refused: row {row_id}: "
                f"cannot read current row: {exc}"
            )
        if not self._live():
            return None, ""
        if record is None:
            return None, (
                f"{operation} refused: row {row_id}: "
                "cannot read current row: row not found"
            )
        if record.id != row_id:
            return None, (
                f"{operation} refused: row {row_id}: "
                "cannot read current row: current row id changed"
            )
        return record, None

    def _fresh_refusal(
        self, operation: str, signature: tuple[Any, ...]
    ) -> bool:
        try:
            self._require_fresh(signature)
        except _SelectionChanged:
            self._say(f"{operation} refused: selection changed", refused=True)
            self._load(update_status=False)
            return True
        except Exception as exc:
            self._say(f"{operation} refused: {exc}", refused=True)
            return True
        return False

    # --- mutation completion -----------------------------------------------

    def _call_on_changed(self) -> str | None:
        if self._on_changed is None:
            return None
        if not self._live():
            return None
        try:
            self._on_changed()
        except Exception as exc:
            return f"on_changed refused: {exc}"
        return None

    def _after_success(self, status: str, *, notify: bool = True) -> None:
        if not self._live():
            return
        reload_error = self._load(update_status=False)
        if not self._live():
            return
        callback_error = self._call_on_changed() if notify else None
        if reload_error is not None:
            return
        if callback_error is not None:
            self._say(callback_error, refused=True)
            return
        self._say(status, refused=False)

    def _after_partial_keep(self, failure: Exception, successes: int) -> None:
        self._say(f"keep best refused: {failure}", refused=True)
        if successes <= 0 or not self._live():
            return
        reload_error = self._load(update_status=False)
        if not self._live():
            return
        callback_error = self._call_on_changed()
        if reload_error is not None:
            return
        if callback_error is not None:
            self._say(callback_error, refused=True)

    def _run_keep_best(self, group: Any) -> tuple[int, Exception | None]:
        best = group.best
        successes = 0

        def work() -> None:
            nonlocal successes
            for other in group.others:
                if other.id == best.id:
                    continue
                try:
                    self._library.discard(other.id, merge_into=best.id)
                except (KeyError, ValueError):
                    continue
                successes += 1

        failure: Exception | None = None
        try:
            work()
        except Exception as exc:
            failure = exc
        return successes, failure

    # --- preview host ------------------------------------------------------

    def _preview_transport_available(self) -> bool:
        return self._preview_request is not None or self._previewer is not None

    def _current_preview_record(self) -> Any | None:
        if self._is_similar():
            return self._selected_record()
        row = self._cursor_row()
        return None if row is None else row.record

    def _preview_source_from_record(
        self, record: Any | None
    ) -> tuple[bytes, str] | None:
        if record is None:
            return None
        try:
            return (bytes(record.record), str(record.kind))
        except Exception:
            return None

    def preview_source(self) -> tuple[bytes, str] | None:
        """Selected source, frozen while a callback request is outstanding."""
        if self._request_source is not None:
            return self._request_source
        return self._preview_source_from_record(self._current_preview_record())

    def play_after_load(self) -> bool:
        """Whether a preview should audition after load."""
        return bool(self._auto_play)

    def _gate_check_refusal(self) -> str | None:
        gate = self._write_gate
        no_gate = "no write gate: the application did not pass one"
        if gate is None:
            return no_gate
        check = getattr(gate, "check", None)
        if callable(check):
            try:
                reason = check()
            except Exception as exc:
                return f"gate refused: {exc}"
            return None if not reason else str(reason)
        armed = getattr(gate, "armed", None)
        if armed is None:
            return no_gate
        if armed:
            return None
        refuse = getattr(gate, "refuse", None)
        reason = "write gate is locked"
        if callable(refuse):
            try:
                reason = str(refuse("the preview"))
            except Exception as exc:
                reason = f"gate refused: {exc}"
        return reason

    def preview_refusal(self) -> str | None:
        """Why a preview cannot start now, or None when allowed."""
        if not self._live():
            return "preview: no row selected"
        if self._pending is not None:
            return "preview: busy"
        source = self._preview_source_from_record(
            self._current_preview_record()
        )
        if source is None:
            return "preview: no row selected"
        reason = self._gate_check_refusal()
        if reason is None:
            return None
        return f"preview: {reason}"

    def _cancel_preview_timer(self) -> None:
        timer = self._preview_timer
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.stop()
            self._preview_timer = None
        self._preview_pending = None

    def _preview_anchor_now(self) -> tuple[Any, ...] | None:
        if not self._live():
            return None
        if self._is_similar():
            pair = self._current_pair()
            if pair is None:
                return None
            return ("similar", self._pair_key(pair), self._side)
        row = self._cursor_row()
        if row is None:
            return None
        return ("exact", row.record.id)

    def _reset_preview_anchor(self) -> None:
        self._preview_anchor = self._preview_anchor_now()
        self._preview_pending = None

    def _schedule_auto_preview(self) -> None:
        if not self._auto_preview_permission or not self._auto_preview:
            return
        if not self._live():
            return
        current = self._preview_anchor_now()
        if current == self._preview_anchor:
            # returning to original target cancels stale timer
            self._cancel_preview_timer()
            self._preview_pending = None
            return
        if (
            self._preview_timer is not None
            and self._preview_pending == current
        ):
            return
        self._cancel_preview_timer()
        self._preview_pending = current
        try:
            self._preview_timer = self.set_timer(0.5, self._fire_auto_preview)
        except Exception:
            self._preview_timer = None
            self._preview_pending = None

    def _fire_auto_preview(self) -> None:
        self._preview_timer = None
        pending = self._preview_pending
        self._preview_pending = None
        if not self._auto_preview_permission or not self._auto_preview:
            return
        try:
            front = self.app.screen is not self
        except Exception:
            return
        if front:
            return
        if (
            not self._live()
            or self._pending is not None
            or self._preview_in_flight
            or not self._preview_transport_available()
        ):
            return
        current = self._preview_anchor_now()
        if pending is not None and current != pending:
            return
        refusal = self.preview_refusal()
        if refusal is not None:
            self._preview_anchor = current
            return
        self._preview_anchor = current
        self._start_preview_request()

    def _start_preview_request(self) -> None:
        """Dispatch a preview request. Caller has already guarded."""
        source = self._preview_source_from_record(
            self._current_preview_record()
        )
        if source is None:
            self._say("preview: no row selected", refused=True)
            return
        if not self._preview_transport_available():
            self._say("no previewer", refused=True)
            return
        self._preview_in_flight = True
        self._request_source = source
        if self._preview_request is not None:
            try:
                self._preview_request(self)
            except Exception as exc:
                # callback exception wins even after a synchronous result
                self._preview_in_flight = False
                self._request_source = None
                if self._live():
                    self._say(f"preview failed: {exc}", refused=True)
            return
        # synchronous previewer path
        previewer = self._previewer
        if previewer is None:
            self._preview_in_flight = False
            self._request_source = None
            self._say("no previewer", refused=True)
            return
        try:
            result = previewer.preview(
                source[0], source[1], play=self.play_after_load()
            )
        except Exception as exc:
            self._preview_in_flight = False
            self._request_source = None
            if self._live():
                self._say(f"preview failed: {exc}", refused=True)
            return
        self.show_preview_result(result)

    def show_preview_result(self, result: PreviewResult) -> None:
        """Render one structured preview result and clear in-flight state."""
        self._preview_in_flight = False
        self._request_source = None
        if not self._live():
            return
        outcome = str(result.outcome)
        detail = str(result.detail)
        played = bool(result.played)
        refused = True
        if outcome == "verified":
            message = "preview: loaded and verified"
            if detail and not played:
                message += f"; {detail}"
            refused = False
        elif outcome == "remap":
            message = f"preview: loaded; {detail}"
            refused = False
        elif outcome == "mismatch":
            message = f"preview mismatch: {detail}"
        elif outcome == "refused":
            message = f"preview: {detail}"
        elif outcome == "failed":
            message = f"preview failed: {detail}"
        elif outcome == "unverified":
            message = "preview: sent, not read back"
            refused = False
        else:
            message = f"preview: {outcome}: {detail}"
        self._say(message, refused=refused)

    # --- similar mode helpers ----------------------------------------------

    def check_action(
        self, action: str, parameters: tuple[object, ...]
    ) -> bool | None:
        if action == "toggle_similar" and self._similar_provider is None:
            return False
        if (
            action == "toggle_auto_preview"
            and not self._auto_preview_permission
        ):
            return False
        if action == "help" and self._help_sections is None:
            return False
        if action == "batch_hide" and self._similar_provider is None:
            # Like toggle_similar: without a provider there is no similar
            # view, so a batch hide can never apply.
            return False
        return super().check_action(action, parameters)

    def _is_similar(self) -> bool:
        return self._mode == "similar"

    def _update_title(self) -> None:
        if not self._mounted:
            return
        if self._is_similar():
            title = "Similar sounds — review only"
            if self._search:
                title += f" · search {self._search}"
        else:
            title = self._title
        try:
            self.query_one("#dedupe-title", Static).update(
                markup_escape(title)
            )
        except Exception:
            return

    def _cancel_scan(self) -> None:
        cancel = self._scan_cancel
        token = self._scan_token
        if cancel is not None:
            cancel.set()
        self._scan_cancel = None
        if token is not None:
            self._scan_token = None

    def _scan_active(self) -> bool:
        return self._scan_cancel is not None and self._scan_token is not None

    def _set_search(self, text: str) -> None:
        """Compile and apply a trimmed regex filter, or raise re.error."""
        pattern = text.strip()
        if pattern == "":
            self._search = ""
            self._apply_search_filter()
            return
        compiled = re.compile(pattern, re.IGNORECASE)
        self._search = pattern
        self._apply_search_filter(compiled)

    def _apply_search_filter(
        self, compiled: re.Pattern[str] | None = None
    ) -> None:
        if not self._search:
            self._pairs = list(self._all_pairs)
        else:
            if compiled is None:
                compiled = re.compile(self._search, re.IGNORECASE)
            pairs: list[Any] = []
            for pair in self._all_pairs:
                names = (
                    str(getattr(pair.a, "name", "")),
                    str(getattr(pair.b, "name", "")),
                )
                if any(compiled.search(name) for name in names):
                    pairs.append(pair)
            self._pairs = pairs
        self._refresh_similar_table()

    def _refresh_similar_table(
        self, *, reset_preview_anchor: bool = True
    ) -> None:
        if not self._mounted or not self._is_similar():
            return
        try:
            table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        except Exception:
            return
        old_index = table.cursor_row or 0
        old_pair = self._current_pair()
        old_key = self._pair_key(old_pair) if old_pair is not None else None
        table.clear()
        for pair in self._pairs:
            table.add_row(*self._similar_cells(pair))
        if not self._pairs:
            self._after_similar_table_refresh()
            if reset_preview_anchor:
                self._cancel_preview_timer()
                self._reset_preview_anchor()
            return
        target = min(max(old_index, 0), len(self._pairs) - 1)
        if old_key is not None:
            for pos, pair in enumerate(self._pairs):
                if self._pair_key(pair) == old_key:
                    target = pos
                    break
        table.move_cursor(row=target)
        self._after_similar_table_refresh()
        if reset_preview_anchor:
            self._cancel_preview_timer()
            self._reset_preview_anchor()

    def _after_similar_table_refresh(self) -> None:
        return

    def _pair_key(self, pair: Any) -> tuple[Any, Any, Any]:
        return (
            getattr(pair.a, "id", None),
            getattr(pair.b, "id", None),
            getattr(pair, "score", None),
        )

    def _similar_cells(self, pair: Any) -> list[str]:
        a_name = str(getattr(pair.a, "name", ""))
        b_name = str(getattr(pair.b, "name", ""))
        if self._side == "a":
            a_name = "▶ " + a_name
            b_name = "  " + b_name
        else:
            a_name = "  " + a_name
            b_name = "▶ " + b_name
        score = getattr(pair, "score", 0.0)
        cells = [
            markup_escape(f"{float(score):.1f}"),
            markup_escape(str(getattr(pair.a, "id", ""))),
        ]
        extra_a = self._extra_cell(pair.a)
        if extra_a is not None:
            cells.append(extra_a)
        cells.extend(
            [
                markup_escape(a_name),
                markup_escape(str(getattr(pair.b, "id", ""))),
            ]
        )
        extra_b = self._extra_cell(pair.b)
        if extra_b is not None:
            cells.append(extra_b)
        cells.extend(
            [
                markup_escape(b_name),
                markup_escape(str(getattr(pair, "reason", ""))),
            ]
        )
        return cells

    def _current_pair(self) -> Any | None:
        if not self._is_similar() or not self._live():
            return None
        try:
            table: DataTable[Any] = self.query_one("#dedupe-table", DataTable)
        except Exception:
            return None
        index = table.cursor_row
        if index is None or index < 0 or index >= len(self._pairs):
            return None
        return self._pairs[index]

    def _selected_record(self, pair: Any | None = None) -> Any | None:
        if pair is None:
            pair = self._current_pair()
        if pair is None:
            return None
        return pair.a if self._side == "a" else pair.b

    def _enter_similar_mode(self) -> None:
        if not self._live() or self._similar_provider is None:
            return
        self._cancel_preview_timer()
        self._mode = "similar"
        self._side = "a"
        self._search = ""
        self._all_pairs = []
        self._pairs = []
        self._invalidate_pending()
        self._reset_table_columns(similar=True)
        self._update_title()
        self._refresh_hint()
        self._cancel_preview_timer()
        self._reset_preview_anchor()
        self._start_scan()

    def _return_to_exact(self, *, reload: bool = True) -> None:
        self._cancel_scan()
        self._cancel_preview_timer()
        self._mode = "exact"
        self._side = "a"
        self._search = ""
        self._all_pairs = []
        self._pairs = []
        self._invalidate_pending()
        self._reset_table_columns(similar=False)
        self._update_title()
        self._refresh_hint()
        if reload:
            self._load(update_status=True)
        else:
            self._load(update_status=False)
        self._cancel_preview_timer()
        self._reset_preview_anchor()

    def _start_scan(self) -> None:
        if not self._live() or self._similar_provider is None:
            return
        self._cancel_scan()
        self._cancel_preview_timer()
        self._reset_preview_anchor()
        provider = self._similar_provider
        token = object()
        cancel = threading.Event()
        self._scan_token = token
        self._scan_cancel = cancel
        self._scan_generation += 1

        try:
            if self._similar_kind is None:
                rows = tuple(self._library.list_records())
            else:
                rows = tuple(
                    self._library.list_records(kind=self._similar_kind)
                )
        except Exception as exc:
            self._scan_token = None
            self._scan_cancel = None
            self._say(f"similar scan refused: {exc}", refused=True)
            return

        total = len(rows)
        self._say(f"scanning {total} record(s) for similar sounds… esc stops")

        call_from_thread = self.app.call_from_thread

        def progress(done: int, total_count: int) -> None:
            try:
                call_from_thread(self._scan_progress, token, done, total_count)
            except Exception:
                return

        def work() -> None:
            try:
                report = provider(rows, cancel.is_set, progress)
            except Exception as exc:
                try:
                    call_from_thread(self._scan_failed, token, str(exc))
                except Exception:
                    return
                return
            try:
                call_from_thread(self._scan_done, token, report)
            except Exception:
                return

        self.run_worker(
            work, thread=True, exclusive=False, group="dedupe-similar"
        )

    def _scan_progress(self, token: object, done: int, total: int) -> None:
        if (
            token is not self._scan_token
            or not self._live()
            or not self._is_similar()
        ):
            return
        self._say(f"scanning for similar sounds: {done}/{total}… esc stops")

    def _scan_failed(self, token: object, message: str) -> None:
        if (
            token is not self._scan_token
            or not self._live()
            or not self._is_similar()
        ):
            return
        self._scan_token = None
        self._scan_cancel = None
        self._say(f"similar scan refused: {message}", refused=True)

    def _scan_done(self, token: object, report: Any) -> None:
        if (
            token is not self._scan_token
            or not self._live()
            or not self._is_similar()
        ):
            return
        self._scan_token = None
        self._scan_cancel = None
        self._all_pairs = list(getattr(report, "pairs", ()))
        try:
            self._apply_search_filter()
        except Exception:
            self._pairs = list(self._all_pairs)
            self._refresh_similar_table()
        scanned = getattr(report, "scanned", 0)
        status = (
            f"{len(self._all_pairs)} similar pair(s) among {scanned} record(s)"
        )
        suffixes: list[str] = []
        truncated = int(getattr(report, "truncated", 0) or 0)
        unverified = int(getattr(report, "unverified", 0) or 0)
        cancelled = bool(getattr(report, "cancelled", False))
        if truncated:
            suffixes.append(f"{truncated} lower-ranked pair(s) not shown")
        if unverified:
            suffixes.append(f"{unverified} record(s) skipped: not verifiable")
        if cancelled:
            suffixes.append("scan stopped")
        if suffixes:
            status += "; " + "; ".join(suffixes)
        if self._search:
            status = (
                f"search {self._search}: {len(self._pairs)} of "
                f"{len(self._all_pairs)} pair(s); esc clears it"
            )
        self._say(status)
        self._update_title()

    # --- actions -----------------------------------------------------------

    def action_preview(self) -> None:
        """Preview the selected row or focused similar side (``l``)."""
        self._cancel_preview_timer()
        if not self._live():
            return
        if self._preview_in_flight:
            self._say("preview: busy", refused=True)
            return
        if not self._preview_transport_available():
            self._say("no previewer", refused=True)
            return
        refusal = self.preview_refusal()
        if refusal is not None:
            self._say(refusal, refused=True)
            return
        self._start_preview_request()

    def action_toggle_auto_preview(self) -> None:
        """Toggle auto-preview (``a``)."""
        if not self._auto_preview_permission or not self._live():
            return
        new_value = not self._auto_preview
        self._auto_preview = new_value
        self._cancel_preview_timer()
        self._reset_preview_anchor()
        save_error: Exception | None = None
        if self._ui_state is not None:
            settings, path = self._ui_state
            try:
                settings.save_ui_state("library.autopreview", new_value, path)
                settings.save_ui_state(
                    "library.autoplay", bool(self._auto_play), path
                )
            except Exception as exc:
                save_error = exc
        if save_error is not None:
            self._say(
                f"auto-preview changed for this session; ui state refused: "
                f"{save_error}",
                refused=True,
            )
            return
        self._say(
            "auto-preview on" if self._auto_preview else "auto-preview off"
        )

    def action_toggle_auto_play(self) -> None:
        """Toggle auto-play (``p``)."""
        if not self._live():
            return
        new_value = not self._auto_play
        self._auto_play = new_value
        save_error: Exception | None = None
        if self._ui_state is not None:
            settings, path = self._ui_state
            try:
                if self._auto_preview_permission:
                    settings.save_ui_state(
                        "library.autopreview", bool(self._auto_preview), path
                    )
                settings.save_ui_state("library.autoplay", new_value, path)
            except Exception as exc:
                save_error = exc
        if save_error is not None:
            self._say(
                f"auto-play changed for this session; ui state refused: "
                f"{save_error}",
                refused=True,
            )
            return
        self._say("auto-play on" if self._auto_play else "auto-play off")

    def _gate_is_locked(self, gate: Any) -> bool:
        check = getattr(gate, "check", None)
        if callable(check):
            try:
                return bool(check())
            except Exception:
                return True
        armed = getattr(gate, "armed", None)
        if armed is not None:
            return not bool(armed)
        return True

    def _say_gate_state(self, gate: Any) -> None:
        if not self._live():
            return
        describe = getattr(gate, "describe", None)
        if callable(describe):
            try:
                self._say(str(describe()))
            except Exception as exc:
                self._say(f"write gate refused: {exc}", refused=True)
            return
        armed = getattr(gate, "armed", None)
        if armed is True:
            self._say("write gate ARMED")
        else:
            self._say("write gate locked")

    def action_toggle_write_gate(self) -> None:
        """Arm or lock the write gate (``w``)."""
        if not self._live():
            return
        gate = self._write_gate
        if gate is None:
            self._say("no write gate", refused=True)
            return

        def done() -> None:
            self._say_gate_state(gate)

        try:
            if self._gate_is_locked(gate) and self._arm_write is not None:
                self._arm_write(done)
                return
            toggle = getattr(gate, "toggle", None)
            if not callable(toggle):
                self._say("no write gate to toggle", refused=True)
                return
            toggle()
            done()
        except Exception as exc:
            if self._live():
                self._say(f"write gate refused: {exc}", refused=True)

    def action_help(self) -> None:
        """Show help (``?``)."""
        if not self._live() or self._help_sections is None:
            return
        self.app.push_screen(
            HelpModal(self._help_sections, title="Dedupe — keys")
        )

    def action_toggle_similar(self) -> None:
        if not self._live():
            return
        if self._similar_provider is None:
            return
        if self._is_similar():
            self._return_to_exact(reload=True)
            return
        self._enter_similar_mode()

    def action_reload(self) -> None:
        if not self._live():
            return
        if self._is_similar():
            if self._similar_provider is None:
                self._say(
                    "similar scan refused: no similarity provider",
                    refused=True,
                )
                return
            self._start_scan()
            return
        self._load(update_status=True)

    def action_close(self) -> None:
        if not self._live():
            return
        if self._is_similar():
            if self._search:
                self._search = ""
                try:
                    self._apply_search_filter()
                except Exception:
                    self._pairs = list(self._all_pairs)
                    self._refresh_similar_table()
                self._update_title()
                self._say("search cleared")
                return
            self._return_to_exact(reload=True)
            return
        self._invalidate_pending()
        self.dismiss(None)

    def _open_comparison(self) -> None:
        pair = self._current_pair()
        if pair is None:
            self._say("compare: no pair selected", refused=True)
            return
        try:
            lines = self._compare_lines(pair)
            title = (
                f"Compare {getattr(pair.a, 'id', '?')} and "
                f"{getattr(pair.b, 'id', '?')}"
            )
            self.app.push_screen(RecordDetailScreen(lines, title=title))
        except Exception as exc:
            self._say(f"compare refused: {exc}", refused=True)

    def action_keep_best(self) -> None:  # noqa: C901
        if self._is_similar():
            if not self._ready():
                return
            self._open_comparison()
            return
        if not self._ready():
            return
        row = self._cursor_row()
        if row is None:
            self._say("no duplicate group selected", refused=True)
            return
        group = row.group
        best = group.best
        signature = row.signature
        discard_ids = [
            other.id for other in group.others if other.id != best.id
        ]
        if self._guard_blocks("keep best", discard_ids) or not self._live():
            return
        duplicate_count = len(discard_ids)
        prompt = (
            f"Keep best row {best.id} '{best.name}', discard "
            f"{duplicate_count} duplicate(s)?"
        )

        def on_yes() -> None:
            if not self._live():
                return
            if (
                self._guard_blocks("keep best", discard_ids)
                or not self._live()
            ):
                return
            if self._fresh_refusal("keep best", signature):
                return
            if not self._live():
                return
            successes, failure = self._run_keep_best(group)
            if failure is not None:
                self._after_partial_keep(failure, successes)
                return
            self._after_success(
                f"keep best: discarded {successes} duplicate(s)",
                notify=successes > 0,
            )

        self._push_confirmation(prompt, "Discard", on_yes)

    def action_merge(self) -> None:  # noqa: C901
        if self._is_similar():
            self._say(
                "similar view is review only: enter compares, 1/2 hide a "
                "record, s goes back to exact duplicates",
                refused=True,
            )
            return
        if not self._ready():
            return
        row = self._cursor_row()
        if row is None or row.record.id == row.group.best.id:
            self._say(
                "merge: select a duplicate, not the survivor",
                refused=True,
            )
            return
        row_id = row.record.id
        name = row.record.name
        best_id = row.group.best.id
        signature = row.signature
        if self._guard_blocks("merge", [row_id]) or not self._live():
            return
        prompt = (
            f"Merge row {row_id} '{name}' into survivor {best_id}? "
            "Annotations are folded in."
        )

        def on_yes() -> None:
            if not self._live():
                return
            if self._guard_blocks("merge", [row_id]) or not self._live():
                return
            if self._fresh_refusal("merge", signature):
                return
            if not self._live():
                return
            try:
                merge(self._library, row_id, best_id)
            except Exception as exc:
                self._say(f"merge refused: {exc}", refused=True)
                return
            self._after_success(f"merged row {row_id} into {best_id}")

        self._push_confirmation(prompt, "Merge", on_yes)

    def action_discard(self) -> None:  # noqa: C901
        if self._is_similar():
            self._say(
                "similar view is review only: enter compares, 1/2 hide a "
                "record, s goes back to exact duplicates",
                refused=True,
            )
            return
        if not self._ready():
            return
        row = self._cursor_row()
        if row is None:
            self._say("discard: no row selected", refused=True)
            return
        row_id = row.record.id
        name = row.record.name
        signature = row.signature
        if self._guard_blocks("discard", [row_id]) or not self._live():
            return
        prompt = f"Discard row {row_id} '{name}'? This cannot be undone."

        def on_yes() -> None:
            if not self._live():
                return
            if self._guard_blocks("discard", [row_id]) or not self._live():
                return
            if self._fresh_refusal("discard", signature):
                return
            if not self._live():
                return
            try:
                discard(self._library, row_id)
            except Exception as exc:
                self._say(f"discard refused: {exc}", refused=True)
                return
            self._after_success(f"discarded row {row_id}")

        self._push_confirmation(prompt, "Discard", on_yes)

    def _reload_exact_backing_groups(self) -> str | None:
        """Reload exact duplicate rows without disturbing the current table."""
        try:
            codec = getattr(self._library, "codec", None)
        except Exception as exc:
            return f"dedupe refused: {exc}"
        if codec is None:
            return "dedupe refused: no library codec"
        try:
            groups = duplicate_groups(self._library)
            rows: list[_TableRow] = []
            for group in groups:
                try:
                    pairs = list(group.with_tiers(codec))
                    best_id = group.best.id
                    pairs.sort(
                        key=lambda pair: (pair[0].id != best_id, pair[0].id)
                    )
                except (KeyError, ValueError):
                    continue
                signature = _signature(group)
                for row, _tier in pairs:
                    rows.append(
                        _TableRow(group=group, record=row, signature=signature)
                    )
        except Exception as exc:
            return f"dedupe refused: {exc}"
        self._rows = rows
        return None

    def _hide_record_in_similar(self, target: Any) -> None:
        if not self._live():
            return
        row_id = getattr(target, "id", None)
        name = getattr(target, "name", "")
        # cancel scan before pruning so a late result cannot resurrect it
        self._cancel_scan()
        try:
            result = self._library.hide(row_id)
        except Exception as exc:
            self._say(f"hide refused: {exc}", refused=True)
            return
        if result is False:
            self._say("hide: no change")
            return
        # reload exact backing groups
        reload_error = self._reload_exact_backing_groups()
        # prune ALL pairs containing the id
        self._all_pairs = [
            p
            for p in self._all_pairs
            if getattr(p.a, "id", None) != row_id
            and getattr(p.b, "id", None) != row_id
        ]
        # reapply regex (also refreshes table and clamps cursor)
        try:
            self._apply_search_filter()
        except Exception:
            self._pairs = list(self._all_pairs)
            self._refresh_similar_table()
        callback_error = self._call_on_changed()
        if reload_error is not None:
            self._say(reload_error, refused=True)
            return
        if callback_error is not None:
            self._say(callback_error, refused=True)
            return
        self._say(
            f"hid row {row_id} '{name}'; restore it from the library: "
            "v to the hidden view, then H"
        )

    def action_hide(self) -> None:
        if not self._ready():
            return
        if self._is_similar():
            self._action_hide_similar()
        else:
            self._action_hide_exact()

    def _action_hide_similar(self) -> None:
        pair = self._current_pair()
        if pair is None:
            self._say("hide: no pair selected", refused=True)
            return
        target = self._selected_record(pair)
        if target is None:
            self._say("hide: no pair selected", refused=True)
            return
        self._hide_record_in_similar(target)

    def _action_hide_exact(self) -> None:
        row = self._cursor_row()
        if row is None:
            self._say("hide: no row selected", refused=True)
            return
        row_id = row.record.id
        name = row.record.name
        signature = row.signature
        if self._fresh_refusal("hide", signature):
            return
        if not self._live():
            return
        try:
            result = self._library.hide(row_id)
        except Exception as exc:
            self._say(f"hide refused: {exc}", refused=True)
            return
        if result is False:
            self._say("hide: no change")
            return
        self._after_success(
            f"hid row {row_id} '{name}'; restore it from the library: "
            "v to the hidden view, then H"
        )

    def action_hide_first(self) -> None:
        if not self._live():
            return
        if not self._is_similar():
            self._say(
                "1/2 hide a record in the similar view (s)", refused=True
            )
            return
        if not self._ready():
            return
        pair = self._current_pair()
        if pair is None:
            self._say("hide: no pair selected", refused=True)
            return
        self._hide_record_in_similar(pair.a)

    def action_hide_second(self) -> None:
        if not self._live():
            return
        if not self._is_similar():
            self._say(
                "1/2 hide a record in the similar view (s)", refused=True
            )
            return
        if not self._ready():
            return
        pair = self._current_pair()
        if pair is None:
            self._say("hide: no pair selected", refused=True)
            return
        self._hide_record_in_similar(pair.b)

    # --- batch hide --------------------------------------------------------

    def _batch_refusal(self) -> str | None:
        if not self._is_similar():
            return "B batch-hides in the similar view (s)"
        if self._scan_active():
            return "batch hide refused: the similar scan is still running"
        if not self._ready():
            return "batch hide refused: busy"
        if not self._pairs:
            return "batch hide refused: no pairs shown"
        return None

    def _batch_step(self, token: object) -> bool:
        """Consume one batch prompt's token; False when the answer is stale."""
        return self._consume(token) and self._is_similar()

    def action_batch_hide(self) -> None:
        """Hide one side of every shown pair at or above a score (``B``).

        Asks the side, then the threshold, then confirms with the record
        and pair counts.  Only the shown pairs count, so a ``/`` search
        narrows the batch.  Pairs run from the lower id to the higher, so
        hiding side 2 never hides the lowest id of a connected cluster (it
        is never a ``b``) and hiding side 1 never hides the highest.
        """
        if not self._live():
            return
        refusal = self._batch_refusal()
        if refusal is not None:
            self._say(refusal, refused=True)
            return
        token = object()
        self._pending = token
        pair = self._current_pair()
        default = _default_threshold(
            None if pair is None else getattr(pair, "score", None)
        )

        def chose(index: int | None) -> None:
            if not self._batch_step(token):
                return
            if index is None:
                self._say("batch hide cancelled")
                return
            self._ask_batch_threshold("a" if index == 0 else "b", default)

        self.app.push_screen(
            ChoiceScreen(
                "Batch hide: which side",
                [
                    "first (1) — keeps the higher id",
                    "second (2) — keeps the lower id",
                ],
                0 if self._side == "a" else 1,
            ),
            chose,
        )

    def _ask_batch_threshold(self, side: str, text: str) -> None:
        token = object()
        self._pending = token
        number = 1 if side == "a" else 2

        def entered(value: str | None) -> None:
            if not self._batch_step(token):
                return
            if value is None:
                self._say("batch hide cancelled")
                return
            threshold = _parse_threshold(value)
            if threshold is None:
                self._say(
                    f"batch hide refused: '{value.strip()}' is not a score "
                    "from 0 to 100",
                    refused=True,
                )
                self._ask_batch_threshold(side, value)
                return
            self._confirm_batch_hide(side, threshold)

        self.app.push_screen(
            PromptScreen(
                f"Hide side {number} of every shown pair scoring at least "
                "(0-100):",
                text,
            ),
            entered,
        )

    def _confirm_batch_hide(self, side: str, threshold: float) -> None:
        number = 1 if side == "a" else 2
        shown_threshold = _format_threshold(threshold)
        matched: list[Any] = []
        for pair in self._pairs:
            score = _pair_score(pair)
            if score is not None and score >= threshold:
                matched.append(pair)
        targets: list[Any] = []
        seen: set[Any] = set()
        for pair in matched:
            record = pair.a if side == "a" else pair.b
            row_id = getattr(record, "id", None)
            if row_id in seen:
                continue
            seen.add(row_id)
            targets.append(row_id)
        if not targets:
            self._say(
                f"batch hide: no shown pair scores at least {shown_threshold}"
            )
            return
        prompt = (
            f"Hide {len(targets)} record(s): side {number} of "
            f"{len(matched)} shown pair(s) scoring at least "
            f"{shown_threshold}?"
        )

        def on_yes() -> None:
            if not self._live() or not self._is_similar():
                return
            self._run_batch_hide(targets, number, shown_threshold)

        self._push_confirmation(prompt, "Hide", on_yes)

    def _hide_batch(
        self, ids: list[Any]
    ) -> tuple[list[Any], list[Any], list[str]]:
        """Hide each id: (hidden, already hidden, failure texts)."""
        hidden: list[Any] = []
        unchanged: list[Any] = []
        failures: list[str] = []
        for row_id in ids:
            try:
                result = self._library.hide(row_id)
            except Exception as exc:
                failures.append(f"row {row_id}: {exc}")
                continue
            if result is False:
                unchanged.append(row_id)
            else:
                hidden.append(row_id)
        return hidden, unchanged, failures

    def _hide_batch_in_store(
        self, ids: list[Any]
    ) -> tuple[list[Any], list[Any], list[str]]:
        """Hide the ids in one store transaction when the store offers one.

        Per-row failures are counted by :meth:`_hide_batch`; an exception
        from the transaction itself propagates.
        """
        transaction = getattr(self._library, "transaction", None)
        if not callable(transaction):
            return self._hide_batch(ids)
        with transaction():
            return self._hide_batch(ids)

    def _prune_pairs(self, gone: set[Any]) -> None:
        """Drop every pair holding a gone id, then re-apply the search."""
        if not gone:
            return
        self._all_pairs = [
            p
            for p in self._all_pairs
            if getattr(p.a, "id", None) not in gone
            and getattr(p.b, "id", None) not in gone
        ]
        try:
            self._apply_search_filter()
        except Exception:
            self._pairs = list(self._all_pairs)
            self._refresh_similar_table()

    def _run_batch_hide(
        self, ids: list[Any], number: int, shown_threshold: str
    ) -> None:
        # cancel scan before pruning so a late result cannot resurrect rows
        self._cancel_scan()
        try:
            hidden, unchanged, failures = self._hide_batch_in_store(ids)
        except Exception as exc:
            # The store failed the batch as a whole (and may have rolled it
            # back), so what landed is unknown: refresh, never guess.
            if not self._live():
                return
            self._reload_exact_backing_groups()
            callback_error = self._call_on_changed()
            message = f"batch hide refused: {exc}; r rescans"
            if callback_error is not None:
                message += f"; {callback_error}"
            self._say(message, refused=True)
            return
        if not self._live():
            return
        suffix = _batch_suffix(unchanged, failures)
        reload_error: str | None = None
        if hidden:
            reload_error = self._reload_exact_backing_groups()
        self._prune_pairs(set(hidden) | set(unchanged))
        if not hidden:
            self._say(f"batch hide: no change{suffix}", refused=bool(failures))
            return
        callback_error = self._call_on_changed()
        status = (
            f"batch hid {len(hidden)} record(s) (side {number}, score ≥ "
            f"{shown_threshold}); restore them from the library: v to the "
            f"hidden view, then H{suffix}"
        )
        if reload_error is not None:
            self._say(f"{reload_error}; {status}", refused=True)
            return
        if callback_error is not None:
            self._say(f"{callback_error}; {status}", refused=True)
            return
        self._say(status, refused=bool(failures))

    def _refuse_side_if_exact(self) -> bool:
        if not self._is_similar():
            self._say("choose a side in the similar view (s)", refused=True)
            return True
        return False

    def action_side_left(self) -> None:
        if not self._live() or self._refuse_side_if_exact():
            return
        self._side = "a"
        self._refresh_similar_table(reset_preview_anchor=False)
        if self._preview_timer is None:
            self._schedule_auto_preview()

    def action_side_right(self) -> None:
        if not self._live() or self._refuse_side_if_exact():
            return
        self._side = "b"
        self._refresh_similar_table(reset_preview_anchor=False)
        if self._preview_timer is None:
            self._schedule_auto_preview()

    def action_side_toggle(self) -> None:
        if not self._live() or self._refuse_side_if_exact():
            return
        self._side = "b" if self._side == "a" else "a"
        self._refresh_similar_table(reset_preview_anchor=False)
        if self._preview_timer is None:
            self._schedule_auto_preview()

    def action_search(self) -> None:
        if not self._live():
            return
        if not self._is_similar():
            self._say(
                "search narrows the similar view: press s first",
                refused=True,
            )
            return
        self._search_generation += 1
        generation = self._search_generation
        current = self._search

        def on_done(value: str | None) -> None:
            # Guard stale prompt callbacks with generation/mounted/mode checks.
            if generation != self._search_generation:
                return
            if not self._live() or not self._is_similar():
                return
            if value is None:
                return
            pattern = value.strip()
            if pattern == "":
                self._search = ""
                self._apply_search_filter()
                self._update_title()
                self._say("search cleared")
                return
            try:
                compiled = re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                self._say(
                    f"'{pattern}' is not a valid regular expression: {exc}",
                    refused=True,
                )
                return
            self._search = pattern
            self._apply_search_filter(compiled)
            self._update_title()
            self._say(
                f"search {self._search}: {len(self._pairs)} of "
                f"{len(self._all_pairs)} pair(s); esc clears it"
            )

        self.app.push_screen(
            PromptScreen("Search record names (regex):", current),
            on_done,
        )
