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
file import stays filter-free. A capture is the mirror image: its items
carry whatever the project annotates its slots with, and the screen copies
those annotations verbatim into the rows it stores, while the adapter's
optional ``failures`` channel names the slots that did not answer.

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
import inspect
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol, cast, runtime_checkable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from .. import config as config_module
from .. import favorites as favorites_module
from ..syxdb import (
    TIER_TEXT,
    Ask,
    Decision,
    DuplicatePolicy,
    ImportRun,
    Skip,
    SyxLibrary,
    apply_policy,
)
from .confirm import ConfirmScreen
from .modals import ChoiceScreen, RatingFilter, RatingFilterScreen
from .prompt import PromptScreen
from .protocol import AppProtocol


def markup_escape(text: str) -> str:
    """Escape stored text for the markup parser, on every Textual version.

    ``textual>=0.80`` is supported, but 0.80 has no ``textual.markup``
    module, so the escape is implemented here instead of imported. It
    mirrors the Rich/Textual escape the newer versions use -- backslashes
    preceding a bracket are doubled, as is a lone trailing backslash --
    while escaping every ``[`` rather than only tag-shaped ones, so a
    stored name can never start markup on either parser. Backslashes
    elsewhere are left alone: doubling the ones in a path would render
    it doubled, because neither parser consumes ``\\`` away from a
    bracket.
    """

    def escape_bracket(match: re.Match[str]) -> str:
        backslashes = match.group(1)
        return f"{backslashes}{backslashes}\\["

    escaped = re.sub(r"(\\*)(\[)", escape_bracket, text)
    if escaped.endswith("\\") and not escaped.endswith("\\\\"):
        return escaped + "\\"
    return escaped


__all__ = [
    "KEY_HINTS",
    "PREVIEW_FAILED",
    "PREVIEW_MISMATCH",
    "PREVIEW_REFUSED",
    "PREVIEW_REMAP",
    "PREVIEW_VERIFIED",
    "CaptureItem",
    "CaptureSource",
    "DryRunResult",
    "LibraryScreen",
    "PreviewResult",
    "Previewer",
    "Sender",
    "SourceBank",
    "SourceRow",
    "dry_run_import",
]

#: The browser's own key legend, in the order the keys are bound. A screen
#: that advertises a key it has not wired is worse than one that says
#: nothing, so this list is kept beside the bindings rather than guessed at
#: by a consumer building a help screen.
KEY_HINTS: tuple[str, ...] = (
    "f favourite",
    "* rating",
    "t tags",
    "n note",
    "/ search",
    "V rating filter",
    "v view",
    "s sort",
    "w write gate",
    "I import",
    "c capture",
    "D dedupe",
    "i send",
    "l preview",
    "a auto-preview",
    "p auto-play",
    "E erase",
    "esc close",
)

#: The owner name stamped into the ui-state file when the screen was given
#: no settings object of its own. It only decides whose file this is; the
#: path itself is always handed in by the application, and a consumer
#: running the screen inside its own application hands in that
#: application's :class:`~vinsynlib.config.Settings` instead -- see the
#: ``ui_state_settings`` constructor seam.
_UI_STATE_APP = "vinsynlib"

#: The one-line busy refusal the screen's own keys render while an
#: interactive chain owns it. It lives here rather than inside
#: :meth:`LibraryScreen._refuse_if_busy` because the public
#: :meth:`LibraryScreen.refuse_if_busy` returns the very sentence the
#: private renders -- one spelling, so the two cannot drift.
_BUSY_REFUSAL = "busy — a chain is live; action refused"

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
    reaching back into the store, and a capture's ``tags`` and ``note``
    ride the same walk into ``insert_record`` -- defaults keep file-sourced
    rows unannotated rather than inventing text.
    """

    name: str
    record: bytes
    kind: str
    slot: int | None = None
    favourite: bool = False
    rating: int = 0
    tags: str = ""
    note: str = ""
    # Provenance is part of the row so a device capture can travel through
    # the same insert chain as a file import without a second walk. Defaults
    # keep file-sourced rows marked as neither device nor labelled. The
    # path is the file's own, when there is one: a capture has no file, and
    # a bank chosen inside a container may have only a label, so it is a
    # separate field rather than folded into the label.
    source_kind: str = ""
    source_label: str = ""
    source_path: str = ""


@dataclass(frozen=True)
class CaptureItem:
    """One item a capture found, with the annotations to store beside it.

    Every field is the capture source's to supply: the device facts
    (``slot``, ``name``, ``record``, ``kind``) and the annotations to copy
    onto the new row (``favourite``, ``rating``, ``tags``, ``note``), read
    from whatever the project annotates its slots with -- a copy made at
    capture time, so changing either store later does not follow the
    other. The screen copies the annotation fields verbatim into the
    inserted row's ``insert_record`` call; it reads nothing back, fills
    in nothing, and decides nothing about them.

    ``source_label`` is the one provenance fact an item may name for
    itself. A sweep can read more than one bank in a single press, and
    "which bank this row came from" is not the sweep's label: the item's
    own label wins, and an item that names none keeps the sweep's --
    :meth:`CaptureSource.label` -- so a one-region source still says only
    that. The path stays the screen's to leave empty: a capture has no
    file behind it.
    """

    slot: int
    name: str
    record: bytes
    kind: str
    favourite: bool = False
    rating: int = 0
    tags: str = ""
    note: str = ""
    source_label: str = ""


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
    drive the exchange. ``items`` is a list of :class:`CaptureItem` in
    device order, each carrying its slot's annotations, so the screen can
    store a captured row exactly as the project's own favourites describe
    it. An item may also name the bank or region it came from, and its
    row keeps that name as the label; one that names none keeps
    :meth:`label`'s. A read-mostly adapter may implement only this
    protocol.

    A source may also name why slots are missing through an optional
    ``failures`` channel returning ``(slot, sentence)`` pairs for the most
    recent sweep. The screen reads the channel duck-typed after
    ``items()`` -- a callable ``failures()`` is called, a plain
    ``failures`` sequence attribute is read as it stands, and absence is
    an honest "nothing failed" -- and copies the sentences verbatim into
    the capture report. There is no third spelling to add: the adapter
    chooses whichever its existing sweep already keeps.
    """

    def label(self) -> str: ...

    def items(self) -> list[CaptureItem]: ...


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
    :data:`PREVIEW_REFUSED` result when it is locked. Auditioning is the
    caller's choice: the adapter must not play the record when ``play`` is
    false.
    """

    def preview(
        self, record: bytes, kind: str, *, play: bool = False
    ) -> PreviewResult: ...


class _ImportConfirmScreen(ConfirmScreen):
    """One duplicate question, with a stop key that is not a discard.

    The base dialog treats ``escape`` as "no". An import needs a third
    answer: ``q``/``escape`` ends the whole chain with a keep-or-revert
    offer, while ``n`` only drops the incoming row. The distinction lives
    on the screen instance, so a callback can tell a stop from a discard
    without reading the dismissed value twice.
    """

    BINDINGS: ClassVar[list[Any]] = [
        Binding("y", "confirm", "Insert"),
        Binding("n", "cancel", "Discard"),
        Binding("escape", "stop", "Stop import"),
        Binding("q", "stop", "Stop import"),
    ]

    def __init__(self, prompt: str) -> None:
        super().__init__(prompt, confirm="Insert", cancel="Discard")
        self.stopped = False

    def action_stop(self) -> None:
        self.stopped = True
        self.dismiss(False)


class DryRunResult(ImportRun):
    """An ImportRun ledger for a walk that wrote nothing.

    There are no inserted ids to revert, so ``would_insert`` carries the
    count a CLI reports in their place. The ``skipped`` and ``asked``
    ledgers are the real ones a live run fills; callers can read both
    shapes the same way.
    """

    def __init__(self) -> None:
        super().__init__()
        self.would_insert = 0

    def record_would_insert(self) -> None:
        """Count a row the walk would have stored, without storing it."""
        self.would_insert += 1


def _policy_decision(
    library: Any, row: SourceRow, policy: DuplicatePolicy
) -> Decision:
    """The one decision the live walk and the dry run both reach per row.

    The lookup -- skipped entirely under bypass, exactly as a live run
    does -- and the policy applied to its matches. Both callers branch on
    the returned :data:`Decision` and keep their own ledgers: a dry run
    counts what it would store, the walk stores it. One spelling of
    lookup-and-decide is why the two cannot drift.
    """
    matches = (
        []
        if policy is DuplicatePolicy.BYPASS
        else library.find_matches(row.record, row.kind)
    )
    return apply_policy(matches, policy)


def dry_run_import(
    library: Any, rows: list[SourceRow], policy: DuplicatePolicy
) -> DryRunResult:
    """Walk an import and report its decisions without writing a row.

    Duplicate lookup still runs, so a dry run answers the question that
    matters: how many rows would be stored, skipped or asked about. An
    ``Ask`` is counted when it would be raised, not answered -- the whole
    point of a dry run is that no human is asked anything. Bypass skips
    lookup entirely, exactly as a live run does.

    The walk simulates its own accumulation: a row that would be stored
    is also stored in a scratch in-memory library, so a later incoming
    row is matched against the rows this run has already accepted, not
    only against the store as it stood at the start. Without that, a
    bank containing the same patch twice reports both copies as new,
    while a live run inserts the first and skips (or asks about) the
    second. An ``Ask`` is not stored in the scratch either -- a dry run
    cannot assume the human's answer, so it cannot put the row where a
    later lookup would find it. With no codec there is no scratch (and
    no accumulation to simulate): the lookup itself refuses, exactly as
    a live run's does, before any decision is reached.
    """
    result = DryRunResult()
    if policy is DuplicatePolicy.BYPASS:
        for _row in rows:
            result.record_would_insert()
        return result
    codec = getattr(library, "codec", None)
    scratch = (
        SyxLibrary(":memory:", codec=codec) if codec is not None else None
    )
    accepted = 0
    try:
        for row in rows:
            matches = library.find_matches(row.record, row.kind)
            if scratch is not None and accepted:
                matches += scratch.find_matches(row.record, row.kind)
                # One store's lookup falls back to the extra digest only
                # when its sound lookup found nothing, so a remap hit
                # from either side must yield to a sound hit from the
                # other -- combined, the pair is one lookup, not two.
                if any(match.tier != "remap" for match in matches):
                    matches = [
                        match for match in matches if match.tier != "remap"
                    ]
            decision = apply_policy(matches, policy)
            if isinstance(decision, Skip):
                # The decision carries the stored row that matched; the
                # incoming row is added here, where the walk has it, so a
                # report can name what would have been dropped.
                result.skipped.append(
                    Skip(decision.match, decision.reason, row=row)
                )
            elif isinstance(decision, Ask):
                result.asked.append(decision)
            else:
                result.record_would_insert()
                if scratch is not None:
                    scratch.insert_record(row.record, kind=row.kind)
                    accepted += 1
    finally:
        if scratch is not None:
            scratch.close()
    return result


def _literal(text: Any) -> str:
    """Stored text as markup that renders as itself, never as a tag."""
    return markup_escape(str(text))


def _capture_failures(source: Any) -> list[tuple[int, str]]:
    """The capture's per-slot failure sentences, in either spelling.

    The channel is optional and duck-typed, like the write gate's two
    spellings of "locked": a callable ``failures()`` is called, a plain
    ``failures`` sequence attribute is read as it stands, and anything
    else -- absence included -- means the sweep had nothing to name. The
    pairs are coerced here so the report can trust an int slot and a
    text sentence whatever the adapter kept. A sequence that yields
    something else -- a bare int, a triple, a slot ``int()`` cannot
    read -- is a broken adapter seam, not an empty one, so the coercion
    failure is re-raised as a ``ValueError`` naming the channel: the
    screen's capture handler renders that like every other unreadable
    source, and a malformed report can never crash the ``c`` press.
    """
    channel = getattr(source, "failures", None)
    pairs: Any = channel() if callable(channel) else channel
    if not isinstance(pairs, (list, tuple)):
        return []
    try:
        return [(int(slot), str(sentence)) for slot, sentence in pairs]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"malformed failures channel: {exc}") from exc


def _added_text(record: Any) -> str:
    """The import time in local wall-clock form, blank when unset."""
    if not record.imported_at:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(record.imported_at))


def _search_refusal(needle: str) -> str | None:
    """The family's one-line refusal for a search that does not compile.

    The screen compiles with the store's exact spelling -- ``re.compile(
    needle, re.IGNORECASE)``, the one :meth:`SyxLibrary.list_records`
    runs -- so a pattern the screen admits is one the store admits too.
    The two spellings must not drift: the store's compiler is the
    authority, and if its spelling ever changes this helper changes with
    it, or a search the screen accepted would be refused by the very
    refill it commits to.
    """
    try:
        re.compile(needle, re.IGNORECASE)
    except re.error as exc:
        return f"{needle!r} is not a valid regular expression: {exc}"
    return None


#: A row-note seam spelled for the duplicate match takes the record and
#: the match; anything fewer is the record alone.
_NOTE_RECORD_AND_MATCH = 2


def _wants_match(note: Callable[..., str] | None) -> bool:
    """Whether a row-note seam is spelled to take the duplicate match too.

    The seam has two honest spellings: ``note(record)`` for a fact about
    one row's bytes, and ``note(record, match)`` when the consumer also
    renders a pair fact a duplicate carries. The spelling is read once,
    at construction, from the callable's own signature -- calling with a
    second argument the consumer did not declare would raise, and a
    guess at call time would turn that raise into a swallowed one. An
    unwired seam is not a spelling at all, and an unreadable signature
    guesses the one-argument spelling; a wrong guess fails at the call,
    where :meth:`_row_note_text` renders it as the broken seam it is
    instead of raising into the refill.
    """
    if note is None:
        return False
    try:
        parameters = inspect.signature(note).parameters
        return len(parameters) >= _NOTE_RECORD_AND_MATCH
    except (TypeError, ValueError):
        return False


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


def _load_ui_toggle(
    settings: config_module.Settings, path: str, key: str
) -> bool:
    """Read one remembered boolean, defaulting to off when absent.

    The ui-state file is disposable, so a missing key -- or a hand-edited
    value that is not a bool -- is an ordinary start-up, not an error. The
    settings object is the screen's: the application's own when the
    consumer handed one in, the library's default otherwise, so the owner
    guard of whichever file is named decides what may be read from it.
    """
    value = settings.load_ui_state(key, path, default=False)
    return value if isinstance(value, bool) else False


def _save_ui_toggles(
    settings: config_module.Settings,
    path: str,
    autopreview: bool,
    autoplay: bool,
) -> None:
    """Remember both preview toggles in one settings object.

    Two keys go together even when only one changed: the file is rewritten
    whole on every save, so writing one key at a time reads and rewrites
    between them and a failure in between loses the other. The settings
    object is the screen's -- see ``ui_state_settings`` -- so the file is
    written under the name of the application that owns it, and a file
    owned by another tool is still refused rather than overwritten.
    """
    settings.save_ui_state("library.autopreview", autopreview, path)
    settings.save_ui_state("library.autoplay", autoplay, path)


class LibraryScreen(ModalScreen[None]):
    """A browser over the persistent sysex library.

    Every project-specific piece arrives in the constructor. The store is
    coerced once; device adapters and the gate stay opaque seams that later
    steps use without assuming a write path. The annotation keys write only
    to the store, and every one of them refuses while a chain owns the
    screen. Rows are read on the main thread -- there is no worker here --
    and a rebuild keeps the highlighted record rather than the row number,
    so toggling an annotation does not jump the cursor.

    The two preview toggles persist wherever the application's ui-state
    lives: the file named by ``ui_state_path``, written under the ownership
    of the ``ui_state_settings`` handed in. Unwired, the settings object is
    the library's own, which is right for a screen the library application
    runs; a consumer running the screen inside its own application hands in
    its own, so the toggles live in one file instead of earning a second
    one stamped with the library's name. The owner guard stays the truth
    either way: a file headed by another tool's name is still refused.
    """

    #: The family's four policies, in the order the screen offers them. The
    #: safe per-hit answer is first so a plain enter never discards anything.
    _POLICY_CHOICES: ClassVar[tuple[str, ...]] = (
        "Insert, checking for duplicates (ask per duplicate)",
        "Insert without checking (--no-dupe-check)",
        "Skip 100% duplicates",
        "Skip all duplicates of the same sound",
    )
    _POLICIES: ClassVar[tuple[DuplicatePolicy, ...]] = (
        DuplicatePolicy.PER_HIT,
        DuplicatePolicy.BYPASS,
        DuplicatePolicy.DISCARD_FULL,
        DuplicatePolicy.DISCARD_SOUND,
    )

    BINDINGS: ClassVar[list[Any]] = [
        Binding("f", "toggle_favourite", "Favourite"),
        Binding("asterisk", "set_rating", "Rating"),
        Binding("t", "edit_tags", "Tags"),
        Binding("n", "edit_note", "Note"),
        Binding("slash", "search", "Search"),
        Binding("V", "rating_filter", "Rating filter"),
        Binding("v", "cycle_view", "View"),
        Binding("s", "cycle_sort", "Sort"),
        Binding("w", "toggle_write_gate", "Write gate"),
        Binding("I", "import", "Import"),
        Binding("c", "capture", "Capture"),
        Binding("D", "dedupe", "Dedupe"),
        Binding("i", "send", "Send"),
        Binding("l", "preview", "Preview"),
        Binding("a", "toggle_auto_preview", "Auto-preview"),
        Binding("p", "toggle_auto_play", "Auto-play"),
        Binding("E", "erase", "Erase"),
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
        import_source: Callable[[], list[SourceRow] | None] | None = None,
        ui_state_path: str | None = None,
        ui_state_settings: config_module.Settings | None = None,
        row_note: Callable[..., str] | None = None,
        extra_column: tuple[str, Callable[[Any], str]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._library = _coerce_library(library)
        self._favorites = favorites
        self._write_gate = write_gate
        self._send_handler = send_handler
        self._previewer = previewer
        self._capture_source = capture_source
        # The project picks files and parses them; this screen only walks
        # the rows it hands back. None is a wiring gap, not a prompt to
        # guess at a file dialog of our own. The seam has two shapes: a
        # synchronous source returns the rows and the import starts at
        # once, while a push-based source returns None -- it opens its own
        # picker or bank choice as a modal and delivers the outcome later
        # through the public :meth:`stage_import`, so the screen says it
        # is waiting instead of claiming there was nothing to import.
        self._import_source = import_source
        self._ui_state_path = ui_state_path
        # The toggles' file is the application's ui-state file, and the
        # owner guard is the truth about whose it is. The settings object
        # is held rather than rebuilt per call because the consumer's is
        # possibly shared -- its once-per-refusal warnings stay once per
        # application instead of once per call -- and the default is only
        # built when no one handed one in.
        self._ui_state_settings = (
            ui_state_settings
            if ui_state_settings is not None
            else config_module.Settings(_UI_STATE_APP)
        )
        # Display facts the store does not carry -- hardware-derived things
        # such as an output-routing state or a digest prefix -- are the
        # consumer's to derive from the record bytes, through two optional
        # seams. ``row_note`` is the consumer's markup, rendered as its own
        # detail segment and, when the note is spelled for a match, beside
        # a duplicate prompt's tier. ``extra_column`` is one trailing table
        # column as (header, cell): the header is plain text, the cell the
        # consumer's markup over the record. Both render raw, because the
        # colouring is the consumer's decision; unwired, the screen is
        # exactly the shared default.
        self._row_note = row_note
        self._row_note_takes_match = _wants_match(row_note)
        self._extra_column = extra_column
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
        # A stale callback from a finished (or unmounted) chain must not
        # write under a new one; one token per run keeps them apart.
        self._import_token: object | None = None
        # Dedupe is a two-press action: the first press only reports, the
        # second starts the walk. The flag is the report's half-state; a live
        # walk owns the screen through ``_chain_live`` and ``_import_token``.
        self._dedupe_report = False
        self._dedupe_token: object | None = None
        # Preview is a synchronous adapter call here, but the flag still
        # guards re-entry from a timer callback that lands while a preview
        # is running. The anchor is a record id, so a refill that lands on
        # the same row is not mistaken for a cursor move.
        self._auto_preview = False
        self._auto_play = False
        self._preview_in_flight = False
        self._preview_timer: Any = None
        self._preview_anchor_id: int | None = None
        self._refilling = False
        if ui_state_path is not None:
            self._auto_preview = _load_ui_toggle(
                self._ui_state_settings,
                ui_state_path,
                "library.autopreview",
            )
            self._auto_play = _load_ui_toggle(
                self._ui_state_settings,
                ui_state_path,
                "library.autoplay",
            )

    @property
    def chain_live(self) -> bool:
        """Whether an interactive chain owns the screen right now."""
        return self._chain_live

    # --- the consumer subclass's public surface ------------------------------
    #
    # A consumer screen subclasses this one to add its instrument's own
    # keys -- a device action the family cannot guess at. The five
    # spellings below are the whole of what such a subclass may reach:
    # the store, the view's rows, the status line, the busy refusal and
    # the place-keeping refill, each delegating one way to the private
    # that serves the base screen's own keys with the same contract. A
    # subclass that reaches past them reaches an underscore that may be
    # refactored without notice; these are the ones the library promises.

    @property
    def library(self) -> Any:
        """The store the screen reads and writes, as the consumer handed it.

        The constructor accepts a store or a path; by the time any key
        handler runs, both have been coerced into one open store, and
        this is that object -- the very one every private helper uses,
        handed over rather than re-derived. A device-key subclass
        rewrites rows through it, exactly as the annotation keys write
        through it. Readonly, because the store is coerced once at
        construction and nothing may swap it under a live table; the
        type stays duck-typed (anything with ``list_records``), so a
        project-side store shaped like the library's counts.
        """

        return self._library

    def current_rows(self) -> tuple[Any, ...]:
        """The rows the current view shows, as a snapshot tuple.

        This is the table's truth, not the store's: the selection after
        the view, search and rating filters, in display order -- the
        same rows a send banks. A device key acts on what the user can
        see, and the user cannot see through a filter they set.

        The shape is a copy, not the live list, and the reason is the
        cursor: ``_rows`` is the list the cursor arithmetic indexes
        into, so a subclass that spliced it would leave the highlighted
        row pointing at a record the table no longer shows. The screen
        replaces the list wholesale on every refill, so a snapshot held
        across one is stale by construction -- read it, act on it, then
        :meth:`refill_keeping_place`.
        """

        return tuple(self._rows)

    def say(self, message: str, *, refused: bool = False) -> None:
        """Report through the status line, as the screen's own keys do.

        ``refused=True`` styles the line as a refusal -- the same bold
        error styling the family's refusals carry -- and both shapes go
        to the application's status channel as well as the screen's. A
        subclass reports through this instead of writing the status
        widget itself so the application hears what its key said, the
        way it hears every other key.
        """

        self._say(message, refused=refused)

    def refuse_if_busy(self) -> str | None:
        """Refuse while a live chain owns the screen; the sentence if so.

        An interactive chain -- import, capture, dedupe -- owns the
        library until it finishes, and a device key must no more write
        under it than the annotation keys do. While a chain is live the
        refusal is rendered (refused styling, the application's status
        channel) and its sentence is returned; ``None`` means the screen
        is free and nothing was said. The sentence, not a bool, is the
        answer because a subclass may want to show or log the reason
        without re-reading the status line it just rendered.
        """

        return _BUSY_REFUSAL if self._refuse_if_busy() else None

    def refill_keeping_place(self) -> None:
        """Re-read the store and rebuild the table, keeping the cursor.

        A subclass that writes rows through :attr:`library` ends its key
        with this, not with its own table pokes: the refill re-reads
        through the view, search and rating filters the screen has
        committed to, follows the highlighted record id if it survived,
        falls back honestly if it did not, and refreshes the detail
        line and title beside the table. Once per key, not once per row
        -- each refill is a full rebuild, which is why the import chain
        throttles its own to every 25 inserts.
        """

        self._refill_keeping_place()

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
            if self._extra_column is not None:
                # The consumer's own trailing column: named by the
                # consumer, filled per row from the record bytes.
                header, _render = self._extra_column
                table.add_column(_literal(header), key="extra")
            yield table
            yield Static("", id="library-detail")
            yield Static("", id="library-status")

    def on_mount(self) -> None:
        self._refill_keeping_place()
        self.query_one("#library-table", DataTable).focus()

    def report_import_run(
        self,
        run: ImportRun,
        *,
        verb: str,
        inserted: int,
        stopped: bool,
        tail: str,
    ) -> None:
        """Say what a finished import or capture did, beyond its status line.

        Called once per run, after the closing sentence is on the status
        line, with the run's own ledger: ``run.skipped`` holds one
        :class:`~vinsynlib.syxdb.Skip` per dropped row -- each carrying the
        incoming row when the walk had one -- and ``run.asked`` one
        :class:`~vinsynlib.syxdb.Ask` per duplicate that raised a question.
        ``verb`` is the run's own word ("imported", "captured"), ``tail``
        the provenance it closes with.

        The default does nothing: the closing sentence is the whole of what
        this screen promises. A consumer that wants the individual
        decisions -- which program was skipped, and why -- overrides this
        instead of copying the walk, so the one policy engine and the one
        insert chain stay in one place. An override that raises is reported
        on the status line and does not interrupt the run.
        """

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
        # A refill re-highlights a row, but that is not a cursor move by the
        # user. Drop any pending auto-preview and suppress highlights until
        # the new anchor is recorded below.
        self._cancel_preview_timer()
        self._refilling = True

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
            cells: list[str] = [
                str(record.id),
                _literal(name),
                self._rating_cell(record),
                "♥" if record.favourite else "",
                _literal(record.kind),
                _literal(record.source_kind or "-"),
                slot,
                added,
            ]
            if self._extra_column is not None:
                cells.append(str(self._extra_column[1](record)))
            table.add_row(*cells, key=str(record.id))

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
        self._preview_anchor_id = self._cursor_id()
        self._refilling = False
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

    def _row_note_text(self, record: Any, match: Any = None) -> str:
        """The consumer's note for one record, or ``""`` when unwired.

        The note is the consumer's markup, not the library's: the record's
        bytes are where hardware facts live -- an output-routing state, a
        digest prefix -- and the screen only gives them an outlet. In the
        two-argument spelling the match is the duplicate being asked about
        and ``None`` where there is none.

        A seam that cannot be called -- a mis-spelled arity, the
        one-argument spelling an unreadable signature guessed, or a
        ``TypeError`` a well-spelled callback raised of its own -- is a
        broken seam, not an empty one. The two spellings of "broken"
        cannot be told apart at the call, so both render the same honest
        sentence: the error as the note itself, naming the seam and
        escaped to render as itself. A detail refill and a duplicate
        prompt must both complete with the screen up, like every other
        broken seam this screen renders; a note is a segment, never a
        crash.
        """
        note = self._row_note
        if note is None:
            return ""
        try:
            if self._row_note_takes_match:
                return str(note(record, match))
            return str(note(record))
        except TypeError as exc:
            return _literal(f"row_note: {type(exc).__name__}: {exc}")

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
        note = self._row_note_text(record)
        if note:
            parts.append(note)
        detail.update(" · ".join(parts))

    def on_data_table_row_highlighted(
        self, event: DataTable.RowHighlighted
    ) -> None:
        if event.data_table is self.query_one("#library-table", DataTable):
            self._update_detail()
            self._schedule_auto_preview()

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
            self._say(_BUSY_REFUSAL, refused=True)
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
        except (KeyError, ValueError, sqlite3.Error) as exc:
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
            except (KeyError, ValueError, sqlite3.Error) as exc:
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
            except (KeyError, ValueError, sqlite3.Error) as exc:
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
            except (KeyError, ValueError, sqlite3.Error) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refill_keeping_place()
            self._say(f"{_literal(record.name)}: note updated")

        self.app.push_screen(PromptScreen("Note:", record.note), done)

    def action_search(self) -> None:
        """Narrow by name (``/``); an empty prompt clears the search.

        A pattern that does not compile is refused before it is committed:
        the refill it would commit runs the store's own compiler, and a
        ``ValueError`` escaping that -- from inside this dismiss callback
        -- would take the screen down, so the old search stays in force
        and the refusal is the last thing shown.
        """
        if self._refuse_if_busy():
            return

        def done(text: str | None) -> None:
            if text is None:
                return
            if self._refuse_if_busy():
                return
            needle = text.strip()
            refusal = _search_refusal(needle)
            if refusal is not None:
                # Refuse before committing: the old search stays in force,
                # nothing is refilled, and the screen -- whose dismiss
                # callback this is -- stays up, the way a send handler's
                # refusal is rendered instead of escaping.
                self._say(_literal(refusal), refused=True)
                return
            self._search = needle
            self._refill_keeping_place()
            self._say(
                f"search: {_literal(needle)}" if needle else "search cleared"
            )

        self.app.push_screen(
            PromptScreen("Search by name (regex):", self._search), done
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

    # --- import chain -------------------------------------------------------

    def _duplicate_prompt(
        self, number: int, row: SourceRow, match: Any
    ) -> str:
        """One per-hit question: the incoming row, the hit and why it hit.

        The screen built around this text answers three ways. ``y``
        inserts the row and moves to the next hit; ``n`` discards the row
        and the walk moves on; a bare ``None`` dismissal -- which only an
        external close can deliver, since the screen's own keys route
        escape through stop -- makes no decision at all: the walk resumes
        at the same hit and asks again, the way the stop dialog's
        ``None`` resumes the walk it stopped. A ``None`` can therefore
        neither store nor drop the row; only a real answer decides its
        fate.

        The number is the source slot when the project gave one, otherwise
        the row's place in this import. Stating both names is what makes a
        rename visible: a sound-only match with a different label is still
        a choice the user should make knowingly. A wired ``row_note`` seam
        appends the consumer's display facts about the row under question
        -- the incoming record's bytes, and the match itself in the
        two-argument spelling -- because a tier the store computes cannot
        name a hardware fact such as an output-routing difference.
        """
        tier_text = TIER_TEXT.get(match.tier, match.tier)
        if match.names_differ:
            tier_text += "; names differ"
        note = self._row_note_text(row.record, match)
        if note:
            tier_text += f"; {note}"
        slot = row.slot if row.slot is not None else number
        return (
            f"Keep row {slot} '{_literal(row.name)}'? "
            f"matches row {match.row.id} '{_literal(match.row.name)}': "
            f"{tier_text} · q/esc stops the import"
        )

    def _choose_policy(
        self,
        chosen: Callable[[DuplicatePolicy], None],
        *,
        cancelled: str = "import cancelled",
    ) -> None:
        """Ask the one question that decides the whole run.

        The four labels are the family's own wording. The screen never
        starts inserting here: the policy arrives in a callback, after the
        user has actually chosen it. A capture names its own cancellation
        rather than reporting an import the user never started.
        """

        def answered(index: int | None) -> None:
            if index is None:
                self._say(cancelled)
                return
            if 0 <= index < len(self._POLICIES):
                chosen(self._POLICIES[index])

        self.app.push_screen(
            ChoiceScreen(
                "Duplicate policy", list(self._POLICY_CHOICES), current=0
            ),
            answered,
        )

    def action_import(self) -> None:
        """Import rows from the project's source into the library (``I``).

        The source is synchronous here even when its work is not: a source
        that needs a modal of its own -- a file picker, a bank choice --
        returns ``None`` and delivers the outcome later through the public
        :meth:`stage_import`, which ends in the same policy question and
        walk this action ends in. Nothing is held while waiting: the
        source's modal is on top of this screen anyway, and a source that
        never calls back costs the waiting line and nothing else.
        """
        if self._refuse_if_busy():
            return
        source = self._import_source
        if source is None:
            self._say(
                "no import source: pass import_source= to LibraryScreen",
                refused=True,
            )
            return
        try:
            rows = source()
        except (OSError, ValueError) as exc:
            self._say(
                f"could not read import source: {_literal(exc)}", refused=True
            )
            return
        if rows is None:
            # A push-based source has opened its own modal and will call
            # back through stage_import. Say so: "nothing to import" is
            # the synchronous answer for a source that was asked and had
            # nothing, and saying it here is the lie the user can see
            # while the picker is still up.
            self._say("waiting for the import source…")
            return
        self._begin_import(rows)

    def stage_import(
        self,
        rows: list[SourceRow] | None = None,
        *,
        error: str | None = None,
    ) -> None:
        """Deliver the outcome a push-based import source promised.

        The re-entry point for an ``import_source`` that answered
        :meth:`action_import` with ``None``: it opened its own file picker
        or bank choice, and this is where what it found lands. Three
        spellings, so a push-based source can say everything the
        synchronous one can:

        * ``stage_import(rows)`` -- the rows are walked exactly as a
          synchronous source's would be: one policy question, then the
          same insert chain, the same reports;
        * ``stage_import(error=...)`` -- the text becomes the same refused
          line a synchronous read error renders;
        * ``stage_import()`` -- neither rows nor an error, the user backed
          out of the source's own modal, and the import is reported as
          cancelled. An empty ``rows`` list is not the cancel spelling: it
          reports "nothing to import", the honest answer of a source that
          was asked and had nothing.

        A source that never calls back leaves the waiting line up and
        holds nothing: no chain is live, and every other key still works.
        A callback that lands while another chain owns the screen is
        refused like any other re-entry, so a stale picker cannot start
        an import under a live walk.
        """
        if self._refuse_if_busy():
            return
        if error is not None:
            self._say(
                f"could not read import source: {_literal(error)}",
                refused=True,
            )
            return
        if rows is None:
            self._say("import cancelled")
            return
        self._begin_import(rows)

    def _begin_import(self, rows: list[SourceRow]) -> None:
        """Ask the policy question and walk ``rows`` under it.

        The one tail both import entry points share, so a synchronous
        source and a staged one are indistinguishable from here on.
        """
        if not rows:
            self._say("nothing to import")
            return
        self._choose_policy(lambda policy: self._run_import(rows, policy))

    def _run_import(  # noqa: C901, PLR0913, PLR0915 -- one walk, one state machine
        self,
        rows: list[SourceRow],
        policy: DuplicatePolicy,
        *,
        apply: bool = True,
        verb: str = "imported",
        noun: str = "import",
        tail: str = "",
        include_asked: bool = True,
    ) -> None:
        """Apply one policy to ``rows``, asking per hit when it must.

        Everything happens on the main thread, where the store lives. The
        walk is a loop: automatic Insert and Skip decisions move the row
        index in place, so a whole bank cannot exhaust the stack. A per-hit
        question is a modal, so the loop stops there and the dismiss
        callback re-enters it at the same hit with the pending hits, leaving
        the rest of the rows to that same loop. A bare ``None`` dismissal
        re-enters at that same hit without a decision -- the question is
        asked again, never read as a discard. A store that refuses a
        lookup or an insert ends the run with a refused status naming the
        row and the error, whatever layer refused: a codec-level refusal
        (``KeyError``, ``ValueError``, ``RuntimeError``) and a
        storage-level one (``sqlite3.Error`` -- a full disk, a failed WAL
        write, a locked database) are rendered the same way. An exception
        escaping a message callback would tear down the application,
        while the rows already accepted are worth keeping. A dry walk
        uses the same policy engine and lookup but never inserts or
        opens a dialog, so a CLI can report the same counts before
        committing to the run.

        ``verb`` and ``tail`` let a device capture report "captured k,
        skipped m from <label>" without a second walk: the rows carry their
        own provenance, only the closing sentence differs. ``noun`` is the
        run's name for itself, used by the error-stop sentence, so a capture
        whose store refuses does not say "import stopped". ``include_asked``
        keeps the import ledger's third count and lets a capture omit it.
        """
        if not apply:
            try:
                preview = dry_run_import(self._library, rows, policy)
            except (KeyError, ValueError, RuntimeError, sqlite3.Error) as exc:
                self._say(f"{noun} stopped: {_literal(exc)}", refused=True)
                return
            self._say(
                f"imported {preview.would_insert}, "
                f"skipped {len(preview.skipped)}, "
                f"asked {len(preview.asked)} (dry run)"
            )
            return

        token = object()
        self._import_token = token
        self._chain_live = True
        run = ImportRun()
        insert_count = 0

        def live() -> bool:
            """Whether the run that opened these callbacks still owns us."""
            return self._import_token is token

        def finish(
            *,
            stopped: bool = False,
            inserted: int | None = None,
            reverted: int = 0,
        ) -> None:
            """Release the screen and report the run's three counts."""
            if not live():
                return
            count = len(run.inserted_ids) if inserted is None else inserted
            parts = [f"{verb} {count}", f"skipped {len(run.skipped)}"]
            if include_asked:
                parts.append(f"asked {len(run.asked)}")
            status = ", ".join(parts) + tail
            if stopped:
                result = (
                    f"reverted {reverted}" if reverted else f"kept {count}"
                )
                status = f"stopped: {status} ({result} row(s))"
            # Release before the refill/report below: whichever of them a
            # failing store refuses next, the chain must not stay live
            # with its token held and the screen stuck behind it.
            self._chain_live = False
            self._import_token = None
            self._refill_keeping_place()
            self._say(status)
            # The closing sentence is all this screen promises; a consumer
            # that wants the individual decisions overrides the hook. A
            # report that raises must not take the browser down with it.
            try:
                self.report_import_run(
                    run, verb=verb, inserted=count, stopped=stopped, tail=tail
                )
            except Exception as exc:
                self._say(
                    f"{noun} report failed: {_literal(exc)}", refused=True
                )

        def error_stop(index: int, row: SourceRow, exc: Exception) -> None:
            """Close the chain on a store refusal, naming row and error.

            The run is finished rather than stopped: there is no
            keep-or-revert choice to offer when the store itself said no,
            and the rows it did accept stay put. The plain closing status
            is then overwritten with the refused one, so the last thing
            shown is what went wrong.
            """
            if not live():
                return
            count = len(run.inserted_ids)
            finish()
            self._say(
                f"{noun} stopped at row {index + 1} '{_literal(row.name)}': "
                f"{_literal(exc)} (kept {count} row(s))",
                refused=True,
            )

        def insert(row: SourceRow, index: int) -> bool:
            """Store one row and report a refusal instead of escaping it."""
            nonlocal insert_count
            try:
                record_id = self._library.insert_record(
                    row.record,
                    kind=row.kind,
                    source_kind=row.source_kind,
                    source_path=row.source_path,
                    source_label=row.source_label,
                    source_slot=row.slot,
                    favourite=row.favourite,
                    rating=row.rating,
                    tags=row.tags,
                    note=row.note,
                )
            except (
                KeyError,
                ValueError,
                RuntimeError,
                sqlite3.Error,
            ) as exc:
                error_stop(index, row, exc)
                return False
            inserted = self._library.get(record_id)
            run.record_insert(inserted.id, inserted.full_digest)
            insert_count += 1
            # One refill per row would rebuild the whole table once per
            # insert. The first row shows progress at once; after that a
            # refill every 25 rows is enough, and finish() always redraws.
            if insert_count == 1 or insert_count % 25 == 0:
                self._refill_keeping_place()
            return True

        def ask_stop(resume: Callable[[], None]) -> None:
            """Keep or revert this run's rows; cancelling resumes the hit."""
            if not live():
                return
            count = len(run.inserted_ids)
            if not count:
                finish(stopped=True)
                return
            choices = [
                f"keep the {count} row(s) already inserted",
                f"revert the {count} row(s) this run inserted",
            ]

            def answered(index: int | None) -> None:
                if not live():
                    return
                if index is None:
                    resume()
                elif index == 0:
                    finish(stopped=True)
                else:
                    inserted = len(run.inserted_ids)
                    try:
                        reverted = run.revert(self._library)
                    except sqlite3.Error as exc:
                        # A locked/read-only store must not escape this
                        # dismiss callback and leave the chain live.
                        # ``revert`` drops each id only once its row is
                        # gone, so the ids it still holds are exactly the
                        # unprocessed remainder (kept for a retry), and
                        # the difference is what landed before failure.
                        reverted = inserted - len(run.inserted_ids)
                        finish(
                            stopped=True, inserted=inserted, reverted=reverted
                        )
                        self._say(
                            f"revert failed: {_literal(exc)} "
                            f"(reverted {reverted} row(s) of {inserted})",
                            refused=True,
                        )
                        return
                    finish(stopped=True, inserted=inserted, reverted=reverted)

            self.app.push_screen(
                ChoiceScreen("Stop this import?", choices, current=0), answered
            )

        def walk(  # noqa: C901 -- one loop carries the whole state machine
            index: int,
            hit: int = 0,
            hits: list[Any] | None = None,
        ) -> None:
            """Advance auto decisions in a loop, pausing only for a modal.

            ``hits`` is the pending per-hit question for ``index`` and
            ``hit`` the next hit in it. A dismiss callback passes both back
            so a resumed walk starts at that hit instead of replaying the
            rows before it.
            """
            if not live():
                return
            while index < len(rows):
                row = rows[index]
                if hits is None:
                    try:
                        decision = _policy_decision(self._library, row, policy)
                    except (
                        KeyError,
                        ValueError,
                        RuntimeError,
                        sqlite3.Error,
                    ) as exc:
                        error_stop(index, row, exc)
                        return
                    if isinstance(decision, Skip):
                        run.skipped.append(
                            Skip(decision.match, decision.reason, row=row)
                        )
                        index += 1
                        continue
                    if isinstance(decision, Ask):
                        run.asked.append(decision)
                        hits = decision.matches
                        hit = 0
                if hits is not None and hit < len(hits):
                    match = hits[hit]
                    screen = _ImportConfirmScreen(
                        self._duplicate_prompt(index + 1, row, match)
                    )

                    def on_answer(
                        answer: bool | None,
                        *,
                        state: tuple[
                            int,
                            int,
                            list[Any] | None,
                            Any,
                            _ImportConfirmScreen,
                        ] = (index, hit, hits, match, screen),
                    ) -> None:
                        # Each dismissal binds the state it was opened with
                        # as a default; the loop may move on, but this
                        # callback still resumes the exact hit it asked.
                        at, which, pending, hit_match, dialog = state
                        if not live():
                            return
                        if dialog.stopped:
                            ask_stop(lambda: walk(at, which, pending))
                            return
                        if answer is None:
                            # An external dismissal made no decision: the
                            # walk resumes at the same hit and asks again,
                            # the way a stop dialog's ``None`` resumes the
                            # walk it stopped. Nothing is stored or dropped
                            # on a bare ``None``.
                            walk(at, which, pending)
                            return
                        if answer:
                            walk(at, which + 1, pending)
                            return
                        run.skipped.append(
                            Skip(
                                hit_match,
                                "discarded at prompt",
                                row=rows[at],
                            )
                        )
                        walk(at + 1)

                    self.app.push_screen(screen, on_answer)
                    return
                hits = None
                if not insert(row, index):
                    return
                index += 1
                hit = 0
            finish()

        walk(0)

    def action_capture(self) -> None:
        """Capture the project's already-read device items (``c``).

        The adapter has done the MIDI work; this screen only walks what it
        found. Items become the same rows an import hands to
        :meth:`_run_import`, tagged with the device label and their slots,
        so one policy question and one insert chain serve both entry
        points. Each item's annotations travel verbatim into the inserted
        row, and any per-slot failure sentences the adapter named ride the
        closing report after the sweep's own counts.
        """
        if self._refuse_if_busy():
            return
        source = self._capture_source
        if source is None:
            self._say(
                "no capture source: pass capture_source= to LibraryScreen",
                refused=True,
            )
            return
        try:
            label = source.label()
            raw = source.items()
            failures = _capture_failures(source)
        except (OSError, ValueError) as exc:
            self._say(
                f"could not read capture source: {_literal(exc)}", refused=True
            )
            return
        rows = [
            SourceRow(
                item.name,
                item.record,
                item.kind,
                slot=item.slot,
                favourite=item.favourite,
                rating=item.rating,
                tags=item.tags,
                note=item.note,
                source_kind="device",
                source_label=item.source_label or label,
            )
            for item in raw
        ]
        tail = f" from {_literal(label)}"
        if failures:
            named = "; ".join(
                f"{slot}: {_literal(sentence)}" for slot, sentence in failures
            )
            tail += f"; {len(failures)} failed slot(s): {named}"
        if not rows:
            if failures:
                self._say(
                    f"nothing to capture{tail}",
                    refused=True,
                )
            else:
                self._say("nothing to capture")
            return
        self._choose_policy(
            lambda policy: self._run_import(
                rows,
                policy,
                verb="captured",
                noun="capture",
                tail=tail,
                include_asked=False,
            ),
            cancelled="capture cancelled",
        )

    def action_dedupe(  # noqa: C901, PLR0915 -- report, then modal walk
        self,
    ) -> None:
        """Report duplicate groups, then clean them one at a time (``D``).

        The first press is read-only: it names the group count and points at
        the cleaning and erase keys. The second press starts the walk. Each
        group gets its own danger confirmation -- a denial leaves the whole
        group alone -- and the survivor is kept by merging every other row
        into it with :meth:`SyxLibrary.discard`'s annotation rule. A group
        whose tiers cannot be computed is refused whole, never presented:
        confirming discards without tiers would be a guess about the sound,
        and the walk carries on with the next group. A group counts as
        cleaned only when at least one of its discards lands; the closing
        line names refused and untiered groups instead of counting them as
        cleaned.
        """
        if self._refuse_if_busy():
            return
        try:
            groups = self._library.duplicate_groups()
        except (KeyError, ValueError, sqlite3.Error) as exc:
            self._say(_literal(exc), refused=True)
            return
        if not self._dedupe_report:
            if not groups:
                self._say("no duplicates")
                return
            self._dedupe_report = True
            self._say(
                f"{len(groups)} duplicate groups; "
                "D again to clean, E to erase rows"
            )
            return

        self._dedupe_report = False
        if not groups:
            self._say("no duplicates")
            return

        token = object()
        self._dedupe_token = token
        self._import_token = token
        self._chain_live = True
        discarded = 0
        cleaned = 0
        refused_groups = 0
        tier_failures: list[str] = []

        def live() -> bool:
            """Whether the walk that opened this callback still owns us."""
            return self._dedupe_token is token

        def finish() -> None:
            """Release the screen and report the walk's counts.

            Only groups with at least one landed discard count as cleaned.
            A confirmed group whose every discard the store refused is
            named as refused, and every untiered group is named with its
            cause, so the closing line never reads a refusal as a cleaning.
            """
            if not live():
                return
            self._dedupe_token = None
            self._import_token = None
            self._chain_live = False
            line = f"cleaned: {discarded} discarded in {cleaned} groups"
            if refused_groups:
                line += f"; discards refused in {refused_groups} group(s)"
            if tier_failures:
                line += (
                    f"; tiering failed in {len(tier_failures)} group(s): "
                    + "; ".join(tier_failures)
                )
            self._say(line)

        def skip_untiered(best: Any, cause: str) -> None:
            """Refuse one group whole because its tiers cannot be computed.

            Confirming discards without tiers would be a guess about the
            sound, so the group is never presented: the refusal is named
            on the status line now and in the closing line later, and the
            caller hands the walk on to the next group.
            """
            named = f"row {best.id} '{_literal(best.name)}'"
            tier_failures.append(f"{named}: {cause}")
            self._say(
                f"duplicate group at {named} skipped: tiering failed: {cause}",
                refused=True,
            )

        def tiers_for(group: Any) -> list[tuple[Any, str]] | None:
            """The group's tier pairs, or ``None`` when tiering is refused.

            Tiers come from the stored rows, not the group's digest: the
            detail line says how unlike the survivor each row is. Without
            them the discards would be confirmed on unknown tiering, so a
            group that cannot be tiered is refused whole, never presented,
            and the caller hands the walk on to the next group.
            """
            codec = getattr(self._library, "codec", None)
            if codec is None:
                skip_untiered(group.best, "no codec to tier with")
                return None
            try:
                return list(group.with_tiers(codec))
            except (KeyError, ValueError, sqlite3.Error) as exc:
                skip_untiered(group.best, _literal(exc))
                return None

        def merge_others(best: Any, pairs: list[tuple[Any, str]]) -> int:
            """Discard every other row into the survivor; how many landed.

            A discard the store refuses is skipped, not fatal: each merge
            stands on its own, and a group nothing landed for is named in
            the closing line instead of counted as cleaned.
            """
            nonlocal discarded
            merged = 0
            for row, _tier in pairs[1:]:
                try:
                    self._library.discard(row.id, merge_into=best.id)
                except (KeyError, ValueError, sqlite3.Error):
                    continue
                discarded += 1
                merged += 1
            return merged

        def process(index: int) -> None:
            """Refuse or confirm one group, then hand on to the next."""
            # Iteratively skip untiered groups instead of recursing,
            # so a codec-less library with many groups does not blow the
            # stack into a RecursionError.
            while index < len(groups):
                if not live():
                    return
                group = groups[index]
                best = group.best
                count = len(group.others)
                pairs = tiers_for(group)
                if pairs is not None:
                    break
                # Group was untiered; advance past it.
                index += 1
            else:
                # Reached the end without a tierable group.
                finish()
                return
            details = "; ".join(
                f"row {row.id} '{_literal(row.name)}': "
                f"{TIER_TEXT.get(tier, tier)}"
                for row, tier in pairs[1:]
            )
            prompt = (
                f"Keep row {best.id} '{_literal(best.name)}', "
                f"discard {count} duplicate(s)?"
            )
            if details:
                prompt += f"\ndetail: {details}"

            def decided(answer: bool | None) -> None:
                if not live():
                    return
                nonlocal cleaned, refused_groups
                if answer:
                    if merge_others(best, pairs):
                        cleaned += 1
                    else:
                        refused_groups += 1
                # One refill per group, whether it was cleaned or skipped.
                self._refill_keeping_place()
                process(index + 1)

            self.app.push_screen(
                ConfirmScreen(
                    prompt, confirm="Discard", cancel="Keep", danger=True
                ),
                decided,
            )

        process(0)

    def action_erase(self) -> None:
        """Erase the highlighted row with a danger confirmation (``E``)."""
        if self._refuse_if_busy():
            return
        record = self._selected_record()
        if record is None:
            return
        name = _literal(record.name)

        def done(answer: bool | None) -> None:
            if not answer or self._refuse_if_busy():
                return
            try:
                self._library.discard(record.id)
            except (KeyError, ValueError, sqlite3.Error) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refill_keeping_place()
            self._say(f"erased row {record.id} '{name}'")

        self.app.push_screen(
            ConfirmScreen(
                f"Erase row {record.id} '{name}'? This cannot be undone.",
                confirm="Erase",
                cancel="Keep",
                danger=True,
            ),
            done,
        )

    # --- send, preview and the gate ------------------------------------------

    def _write_gate_refusal(self) -> str | None:
        """The write gate's refusal text, or ``None`` when it is open.

        The gate belongs to the application: this screen never owns a write
        path. Siblings spell "locked" two ways -- ``check()`` on a gate that
        records a refusal, and ``armed`` on the editor gate -- so both are
        accepted. A missing gate is a wiring mistake, so the screen fails
        closed like the adapters rather than previewing with no gate at all.
        """
        gate = self._write_gate
        if gate is None:
            return "no write gate: the application did not pass one"
        check = getattr(gate, "check", None)
        if callable(check):
            reason = check()
            return None if not reason else str(reason)
        armed = getattr(gate, "armed", None)
        if armed is not None and not armed:
            refuse = getattr(gate, "refuse", None)
            if callable(refuse):
                return str(refuse("the preview"))
            return "write gate is locked"
        return None

    def action_send(self) -> None:
        """Hand the current view to the project's write flow (``i``).

        The rows on screen -- after search, view and rating filters -- are
        the selection, and they go out in id order as one frozen bank. A bank
        holding two record kinds is refused rather than guessed at: the
        receiving flow plans one kind of dump at a time. The handler owns its
        own gate, backup and read-back verify; this screen writes nothing
        and leaves the chain flag alone because the handler opens its own
        screens. A handler that refuses -- an unwired seam, a planner that
        cannot take the selection -- is reported, not raised: its message
        becomes the send result, whatever type it rode in on, so the
        browser stays up and the reason is the last thing shown.
        """
        if self._refuse_if_busy():
            return
        handler = self._send_handler
        if handler is None:
            self._say(
                "no send handler: pass send_handler= to LibraryScreen",
                refused=True,
            )
            return
        rows = sorted(self._rows, key=lambda row: getattr(row, "id", 0))
        if not rows:
            self._say("no records to send", refused=True)
            return
        kinds = {getattr(row, "kind", None) for row in rows}
        if len(kinds) != 1:
            self._say("send needs a single record kind", refused=True)
            return
        bank = SourceBank(
            label="library selection",
            rows=tuple(
                SourceRow(
                    name=row.name,
                    record=bytes(row.record),
                    kind=row.kind,
                    slot=row.source_slot,
                    favourite=bool(row.favourite),
                    rating=int(row.rating),
                    tags=row.tags,
                    note=row.note,
                    source_kind=row.source_kind,
                    source_label=row.source_label,
                    source_path=row.source_path,
                )
                for row in rows
            ),
            library_selection=True,
        )
        try:
            handler(bank)
        except Exception as exc:
            # The handler's refusals and failures are the send's result,
            # not a crash: render the message whatever the type, the way a
            # failed preview is reported instead of taking the screen down.
            self._say(f"send: {_literal(exc)}", refused=True)
            return
        self._say(f"handed {len(bank.rows)} row(s) to the sender")

    # A hidden test may spell the send key by its longer sibling name.
    action_send_selection = action_send

    def action_preview(self) -> None:
        """Preview the highlighted record in the edit buffer (``l``)."""
        if self._refuse_if_busy():
            return
        if self._previewer is None:
            self._say("no previewer", refused=True)
            return
        record = self._cursor_record()
        if record is None:
            self._say("no record selected", refused=True)
            return
        self._preview_record(record)

    # The siblings use both spellings for the same key.
    action_preview_now = action_preview

    def _preview_record(self, record: Any) -> None:
        """Check the gate, call the adapter once, and say what happened.

        The call is synchronous -- there is no worker here -- but the flag
        is kept for re-entry from a timer callback. An adapter that raises
        is reported as a failed preview rather than taking the browser down.
        """
        previewer = self._previewer
        if previewer is None:
            self._say("no previewer", refused=True)
            return
        refusal = self._write_gate_refusal()
        if refusal is not None:
            self._say(f"preview: {_literal(refusal)}", refused=True)
            return
        if self._preview_in_flight:
            self._say("preview: busy", refused=True)
            return
        self._preview_in_flight = True
        try:
            result = previewer.preview(
                record.record, record.kind, play=self._auto_play
            )
        except Exception as exc:
            result = PreviewResult(PREVIEW_FAILED, detail=str(exc))
        finally:
            self._preview_in_flight = False
        self._say_preview_result(result)

    def _say_preview_result(self, result: PreviewResult) -> None:
        """Map a structured verdict onto one status line.

        A remap is a successful load with a note, not a mismatch; a refused
        gate or a failed exchange is a refusal. Keeping the distinction in
        the data rather than in a message string is what lets the caller
        style the line without parsing it.
        """
        detail = _literal(result.detail)
        if result.outcome == PREVIEW_VERIFIED:
            message = "preview: loaded and verified"
            # A failed audition after a verified load rides ``detail`` with
            # ``played=False``; a verified verdict with a successful
            # audition carries no detail, so the guard keeps the line to
            # the sentence that matters.
            if not result.played and result.detail:
                message += f"; {detail}"
            self._say(message)
        elif result.outcome == PREVIEW_REMAP:
            self._say(f"preview: loaded; {detail}")
        elif result.outcome == PREVIEW_MISMATCH:
            self._say(f"preview mismatch: {detail}", refused=True)
        elif result.outcome == PREVIEW_REFUSED:
            self._say(f"preview: {detail}", refused=True)
        elif result.outcome == PREVIEW_FAILED:
            self._say(f"preview failed: {detail}", refused=True)
        else:
            self._say(f"preview: {result.outcome}: {detail}", refused=True)

    def action_toggle_auto_preview(self) -> None:
        """Arm or disarm previews on cursor moves (``a``)."""
        self._auto_preview = not self._auto_preview
        self._persist_toggles()
        # The next highlight is measured from here, so turning the toggle on
        # does not preview the row that was already highlighted.
        self._preview_anchor_id = self._cursor_id()
        self._say(
            "auto-preview on" if self._auto_preview else "auto-preview off"
        )

    action_toggle_autopreview = action_toggle_auto_preview

    def action_toggle_auto_play(self) -> None:
        """Arm or disarm the adapter's audition after a load (``p``)."""
        self._auto_play = not self._auto_play
        self._persist_toggles()
        self._say("auto-play on" if self._auto_play else "auto-play off")

    action_toggle_autoplay = action_toggle_auto_play

    def _persist_toggles(self) -> None:
        """Persist both toggles, or keep them session-only."""
        path = self._ui_state_path
        if path is not None:
            _save_ui_toggles(
                self._ui_state_settings,
                path,
                self._auto_preview,
                self._auto_play,
            )

    def _cancel_preview_timer(self) -> None:
        """Drop a pending debounce, if any."""
        timer = self._preview_timer
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.stop()
            self._preview_timer = None

    def _schedule_auto_preview(self) -> None:
        """Start (or restart) the 0.5 s debounce for a real cursor move."""
        if (
            self._refilling
            or not self._auto_preview
            or self.app.screen is not self
            or self._chain_live
            or self._preview_in_flight
        ):
            return
        current = self._cursor_id()
        if current == self._preview_anchor_id:
            return
        self._preview_anchor_id = current
        self._cancel_preview_timer()
        self._preview_timer = self.set_timer(0.5, self._fire_auto_preview)

    def _fire_auto_preview(self) -> None:
        """Run a debounced preview when the library is still in front.

        Everything that would make a preview unwelcome is a quiet skip here:
        this path was not asked for by a key press, so it owes nobody a
        message. The manual path still reports each refusal.
        """
        self._preview_timer = None
        try:
            if self.app.screen is not self:
                return
        except Exception:
            return
        if (
            not self._auto_preview
            or self._chain_live
            or self._preview_in_flight
            or self._write_gate_refusal() is not None
        ):
            return
        record = self._cursor_record()
        if record is None:
            return
        self._preview_record(record)

    def action_toggle_write_gate(self) -> None:
        """Arm or lock the application's write gate (``w``)."""
        gate = self._write_gate
        if gate is None:
            self._say("no write gate", refused=True)
            return
        toggle = getattr(gate, "toggle", None)
        if not callable(toggle):
            self._say("no write gate to toggle", refused=True)
            return
        state = toggle()
        # A toggle clears any earlier refusal styling: the gate's own
        # description is the new truth, whether armed or locked.
        describe = getattr(gate, "describe", None)
        if callable(describe):
            message = str(describe())
        elif isinstance(state, bool):
            message = "write gate ARMED" if state else "write gate locked"
        else:
            armed = getattr(gate, "armed", None)
            message = "write gate ARMED" if armed else "write gate locked"
        self._say(message)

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
        self._import_token = None
        self._dedupe_report = False
        self._dedupe_token = None
        self._cancel_preview_timer()
