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

"""Shared folder/archive import configuration and pure read adapter.

The shared folder flow accepts one chosen file, archive or folder and uses
:class:`FolderImport` to carry the project's parser and hooks.  It is
additive: :mod:`vinsynlib.ui.library` wires it later through a controller
(F02), which orchestrates the picker, confirmation, policy choice and
commit.  This module provides no store, settings or widgets.

**Exactly three automatic policies.**  The shared folder flow offers
DISCARD_SOUND (the safe default: skip all duplicates of the same sound),
DISCARD_FULL (skip 100% duplicates) and BYPASS (insert without checking).
There is NO PER_HIT here: synchronous ``commit_units`` runs a unit inside
a transaction and cannot pause that transaction for per-hit Textual
modals.  Legacy single-file/per-row imports retain all four policies,
including PER_HIT, unchanged.

**Stop is parse-only.**  The read half runs in a worker thread and its
cooperative stop cancels parsing, including a stop during the last or only
parser call.  Commit runs synchronously on the MAIN thread and cannot
receive stop UI events until it has finished.

**Durable provenance and cleanup.**  Staging extracts archives into a
private temporary directory whose cleanup is guaranteed on every outcome.
``_read_source`` converts local extraction filenames in issue paths,
reasons and unexpected error messages to stable display paths while the
staging context is still open (the source name is the root fallback), and
never alters parsed records or ``ImportFile.provenance`` in
``ParsedUnit``.  The parser must return durable provenance, never
``local_path``.  ``after_unit`` runs later on the MAIN thread after
staging cleanup, so it may rematerialize durable provenance when bytes
are needed; ``on_complete`` supports project-side sidecars.

**The controller.**  :class:`FolderImportController` is the public
main-thread controller for one folder, archive or file import: it
opens the picker (files, archives and folders through the same read
adapter), reads in a parse-only worker, asks the batch subset
question, asks the three automatic duplicate policies and then
commits synchronously on the MAIN thread under a busy popup.
``pick_folder_import`` reuses the persistent controller of a host.
"""

from __future__ import annotations

import contextlib
import re
import threading
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from textual import events

from ..ingest import (
    IngestIssue,
    IngestSummary,
    ParsedBatch,
    ParsedUnit,
    combine,
    commit_units,
    parse_staged,
)
from ..staging import ImportFile, StagedImport, stage_import_source
from ..syxdb import DuplicatePolicy
from .busy import run_busy
from .confirm import ConfirmScreen
from .ingest import IngestProgressScreen
from .library import markup_escape
from .modals import ChoiceScreen
from .picker import FilePickerScreen

__all__ = ["FolderImport", "FolderImportController", "pick_folder_import"]

Parse = Callable[[Sequence[ImportFile]], ParsedUnit | None]
Group = Callable[
    [Sequence[ImportFile]],
    tuple[Sequence[Sequence[ImportFile]], Sequence[IngestIssue]],
]
AfterUnit = Callable[
    [ParsedUnit, int],
    tuple[Mapping[str, int], Sequence[IngestIssue]],
]


@dataclass(frozen=True)
class FolderImport:
    """Configuration for one shared file, archive or folder import.

    The shared folder flow offers exactly THREE AUTOMATIC policies --
    DISCARD_SOUND (the safe default), DISCARD_FULL and BYPASS -- and NO
    PER_HIT, because synchronous ``commit_units`` cannot pause a
    transaction for per-hit Textual modals.  Legacy single-file/per-row
    imports retain all four policies.

    ``parse`` is the required project parser; every other field has a
    default.  Callbacks keep their identity; there is no arbitrary kwargs
    mapping, no archive-limit option and no policy option here.  Suffixes
    in ``extensions`` are handed to staging as given: it supports dotless,
    whitespace and case-insensitive conventions, ``None`` for all files and
    ``()`` to filter plain members out, while an explicit plain file is
    always accepted regardless of suffix.  Archive limits stay at staging
    defaults.

    Stop is parse-only: the synchronous MAIN-thread commit cannot receive
    stop UI events until it has finished.  Staging cleanup removes every
    extracted file on all outcomes.  The parser must return durable
    ``ImportFile.provenance`` in ``ParsedUnit``, never ``local_path``;
    ``after_unit`` runs later on MAIN after staging cleanup and may
    rematerialize that provenance when bytes are needed.  ``on_complete``
    supports project-side sidecars.
    """

    parse: Parse
    extensions: tuple[str, ...] | None = None
    recursive: bool = True
    temp_prefix: str = "vinsynlib-stage-"
    group: Group | None = None
    skip_file: Callable[[ImportFile], bool] | None = None
    parse_errors: tuple[type[BaseException], ...] = (OSError, ValueError)
    after_unit: AfterUnit | None = None
    on_complete: Callable[[IngestSummary], None] | None = None
    start_path: str | Path | None = None
    on_picked: Callable[[str | None, str], None] | None = None

    def __post_init__(self) -> None:
        if not callable(self.parse):
            raise TypeError("FolderImport.parse must be callable")
        if not isinstance(self.temp_prefix, str) or not self.temp_prefix:
            raise ValueError(
                "FolderImport.temp_prefix must be a nonempty string"
            )


@dataclass(frozen=True)
class _Paths:
    """Rewrite private extraction filenames to stable display paths."""

    fallback: str
    root: str | None = None
    exact: tuple[tuple[str, str], ...] = ()

    @classmethod
    def for_staged(cls, staged: StagedImport, fallback: str) -> _Paths:
        """Map every staged local path to its stable display path."""
        pairs = [
            (str(item.local_path), item.display_path) for item in staged.files
        ]
        pairs.sort(key=lambda pair: len(pair[0]), reverse=True)
        return cls(
            fallback=fallback,
            root=str(staged.root) if staged.root is not None else None,
            exact=tuple(pairs),
        )

    def text(self, value: str) -> str:
        """Return ``value`` with extraction filenames replaced."""
        for local, display in self.exact:
            if local in value:
                value = value.replace(local, display)
        if self.root is not None and self.root in value:
            pattern = re.escape(self.root) + r"[/\\]extract-\d+[/\\]"
            value = re.sub(pattern, lambda _: self.fallback + "!", value)
            value = value.replace(self.root + "/", self.fallback + "/")
            value = value.replace(self.root + "\\", self.fallback + "\\")
            value = value.replace(self.root, self.fallback)
        return value


def _stable_issue(issue: IngestIssue, paths: _Paths) -> IngestIssue:
    """Stabilise the path and reason of one ingest issue."""
    return replace(
        issue, path=paths.text(issue.path), reason=paths.text(issue.reason)
    )


def _finish_batch(
    batch: ParsedBatch, paths: _Paths, cancel: threading.Event
) -> ParsedBatch:
    """Stabilise issue text and fold a late stop into the batch."""
    issues = tuple(_stable_issue(issue, paths) for issue in batch.issues)
    if issues != batch.issues:
        batch = replace(batch, issues=issues)
    if batch.cancelled or cancel.is_set():
        batch = replace(batch, cancelled=True)
    return batch


def _read_source(
    path: str,
    options: FolderImport,
    cancel: threading.Event,
    progress: Callable[[int, int, str], None],
) -> ParsedBatch:
    """Stage ``path`` and parse it, without touching any store or widget.

    ``stage_import_source`` cleans up extracted files on every outcome.
    Parsing uses precisely the staging and parse fields of ``options``;
    ``after_unit``, ``on_complete``, ``start_path`` and ``on_picked``
    belong to the MAIN-thread flow that follows.  A stop raised during
    the last or only parser call still marks the whole batch cancelled.
    """
    fallback = Path(path).name or path
    try:
        with stage_import_source(
            path,
            recursive=options.recursive,
            extensions=options.extensions,
            temp_prefix=options.temp_prefix,
        ) as staged:
            paths = _Paths.for_staged(staged, fallback)
            try:
                batch = parse_staged(
                    staged,
                    parse=options.parse,
                    group=options.group,
                    skip_file=options.skip_file,
                    parse_errors=options.parse_errors,
                    progress=progress,
                    cancel=cancel.is_set,
                )
            except Exception as exc:
                detail = paths.text(str(exc) or type(exc).__name__)
                raise RuntimeError(detail) from exc
            return _finish_batch(batch, paths, cancel)
    except RuntimeError:
        raise
    except Exception as exc:
        detail = _Paths(fallback).text(str(exc) or type(exc).__name__)
        raise RuntimeError(detail) from exc


# --- the folder import controller -------------------------------------------
#
# One controller owns one folder import chain: the picker question, the
# parse-only read worker, the batch questions and the policy choice,
# then the synchronous commit on the MAIN thread.  The read half is
# the pure read adapter in a worker thread; the commit half touches
# the store only on the MAIN thread.

#: The three automatic policies, in the order the folder policy question
#: offers them.  There is deliberately no PER_HIT: the commit runs
#: synchronously on the MAIN thread, one transaction per unit, so a
#: per-hit Textual modal could never pause inside it.
_FOLDER_POLICY_CHOICES: tuple[str, ...] = (
    "Skip all duplicates of the same sound",
    "Skip 100% duplicates",
    "Insert without checking (--no-dupe-check)",
)

#: The policy each choice index maps to.
_FOLDER_POLICY_VALUES: tuple[DuplicatePolicy, ...] = (
    DuplicatePolicy.DISCARD_SOUND,
    DuplicatePolicy.DISCARD_FULL,
    DuplicatePolicy.BYPASS,
)

#: The worker group of the folder read, so a test can wait for it.
_FOLDER_READ_GROUP = "folder-import"

# The phases of one run, in the order the flow passes through them.
_PHASE_PICKER = "picker"
_PHASE_READ = "read"
_PHASE_DECIDE = "decide"
_PHASE_POLICY = "policy"
_PHASE_COMMIT = "commit"


def _error_text(exc: BaseException) -> str:
    """``str(exc)``, or the type name when the exception is silent."""
    return str(exc) or type(exc).__name__


def _markup(text: str) -> str:
    """Render stored text as markup that shows itself."""
    return markup_escape(text)


def _retire_screen(screen: Any) -> None:
    """Take down an owned screen without popping a screen above it."""
    dismiss = getattr(screen, "dismiss_if_present", None)
    if callable(dismiss):
        with contextlib.suppress(Exception):
            dismiss()
        return
    with contextlib.suppress(Exception):
        app = screen.app
        if app is not None and app.screen is screen:
            app.pop_screen()
            return
    leave = getattr(screen, "close_when_resumed", None)
    if callable(leave):
        with contextlib.suppress(Exception):
            leave()


def _marshal_to_main(
    app: Any,
    callback: Callable[..., Any],
    *args: Any,
) -> bool:
    """Call ``callback`` on the MAIN thread, if the app can take it."""
    try:
        app.call_from_thread(callback, *args)
    except RuntimeError:
        return False
    return True


def _summary_message(summary: IngestSummary) -> str:
    """The closing status line for one finished (combined) summary."""
    text = f"imported {summary.imported}, skipped {summary.skipped}"
    if summary.hidden_skipped:
        text += f", {summary.hidden_skipped} already hidden"
    text += f", scanned {summary.scanned}, failed {summary.files_failed}"
    issues = tuple(summary.issues)
    if issues:
        text += f", {len(issues)} issue(s)"
        first = issues[0]
        text += f" (first: {first.path}: {first.reason})"
    return text


class _RetirableModal:
    """Mark a covered owned modal to close when it becomes visible again."""

    app: Any

    def close_when_resumed(self) -> None:
        self._leave_when_resumed = True

    def on_screen_resume(self, _event: events.ScreenResume) -> None:
        if (
            getattr(self, "_leave_when_resumed", False)
            and self.app.screen is self
        ):
            self.app.pop_screen()


class _FolderPicker(_RetirableModal, FilePickerScreen):
    """Owned picker modal type for the shared folder import flow."""


class _FolderChoice(_RetirableModal, ChoiceScreen):
    """Owned choice modal type for the shared folder import flow."""


class _FolderConfirm(_RetirableModal, ConfirmScreen):
    """Owned confirmation modal type for the shared folder import flow."""


class _Run:
    """One folder import run, identified by its token."""

    def __init__(self, token: int, options: FolderImport) -> None:
        self.token = token
        self.options = options
        self.path: str | None = None
        self.read_event: threading.Event | None = None
        self.screens: list[Any] = []
        self.read_progress: IngestProgressScreen | None = None


class FolderImportController:
    """Controller for one folder, archive or file import chain.

    The host is held by weak reference only, and every host seam is
    reached through its documented name: ``app``, ``library``,
    ``say``, ``refuse_if_busy``, ``refill_keeping_place`` and
    ``is_mounted``.  Nothing private on the host is read.

    ``start`` refuses while the chain is already live, and also when
    the host reports a busy chain.  ``active`` is read-only and stays
    true from before the picker is pushed until the run's
    ``on_complete`` has been delivered, so a reentrant start is
    refused while the flow is live.

    Exactly THREE AUTOMATIC policies are offered -- DISCARD_SOUND (the
    safe default), DISCARD_FULL and BYPASS -- and NO PER_HIT, because
    synchronous ``commit_units`` cannot pause a transaction for per-hit
    Textual modals.  Legacy single-file/per-row imports retain all four
    policies, including PER_HIT, unchanged.
    """

    def __init__(self, host: Any, options: FolderImport) -> None:
        self._host_ref = weakref.ref(host)
        self._options = options
        self._lock = threading.Lock()
        self._active = False
        self._token: int | None = None
        self._token_seq = 0
        self._phase = ""
        self._run: _Run | None = None

    # -- public surface ---------------------------------------------------

    @property
    def active(self) -> bool:
        """Whether a folder import chain is live."""
        with self._lock:
            return self._active

    def start(self) -> None:
        """Open the folder picker once; refuse while a chain is live."""
        if self.active:
            self._refuse("a folder import is already active")
            return
        host = self._host()
        if host is None:
            return
        busy = self._host_call("refuse_if_busy")
        if busy is not None:
            self._host_call("say", str(busy), refused=True)
            return
        if not self._host_is_mounted():
            return
        with self._lock:
            if self._active:
                self._refuse("a folder import is already active")
                return
            self._active = True
            self._token_seq += 1
            self._token = self._token_seq
            run = _Run(self._token, self._options)
            self._run = run
            self._phase = _PHASE_PICKER
        self._push_picker(run)

    def cancel(self) -> None:
        """Cancel the live chain: the read event now, pre-commit at once."""
        with self._lock:
            run = self._run
            phase = self._phase
        if run is None or not phase:
            return
        if phase == _PHASE_READ and run.read_event is not None:
            run.read_event.set()
            return
        self._cancel_run()

    # -- host seams -------------------------------------------------------

    def _host(self) -> Any | None:
        return self._host_ref()

    def _host_call(self, name: str, *args: Any, **kwargs: Any) -> Any | None:
        host = self._host()
        if host is None:
            return None
        method = getattr(host, name, None)
        if not callable(method):
            return None
        try:
            return method(*args, **kwargs)
        except Exception:
            return None

    def _host_is_mounted(self) -> bool:
        host = self._host()
        if host is None:
            return False
        mounted = getattr(host, "is_mounted", True)
        if callable(mounted):
            try:
                mounted = mounted()
            except Exception:
                return False
        return bool(mounted)

    def _host_app(self) -> Any | None:
        host = self._host()
        if host is None:
            return None
        return getattr(host, "app", None)

    def _say(self, text: str, *, refused: bool = False) -> None:
        self._host_call("say", text, refused=refused)

    def _refuse(self, text: str) -> None:
        self._say(text, refused=True)

    # -- run bookkeeping --------------------------------------------------

    def _is_run_live(self, run: _Run, phase: str) -> bool:
        with self._lock:
            if not self._active or self._run is not run:
                return False
            if self._token != run.token or self._phase != phase:
                return False
        return self._host_is_mounted()

    def _is_current_run(self, run: _Run, phase: str) -> bool:
        """True when this is the current run's phase, even if unmounted."""
        with self._lock:
            return (
                self._active
                and self._run is run
                and self._token == run.token
                and self._phase == phase
            )

    def _end_run(self) -> None:
        with self._lock:
            self._active = False
            self._run = None
            self._phase = ""
            self._token = None

    def _release_run_if_current(self, run: _Run) -> None:
        """Release bookkeeping for ``run`` without touching UI."""
        with self._lock:
            if self._run is run and self._token == run.token:
                self._active = False
                self._run = None
                self._phase = ""
                self._token = None

    def _cancel_run(self) -> None:
        with self._lock:
            run = self._run
        if run is not None:
            for screen in list(run.screens):
                _retire_screen(screen)
        self._end_run()

    # -- the flow ---------------------------------------------------------

    def _picked(self, token: int, picker: Any, path: str | None) -> None:
        """The picker's answer (diagnostic seam): ignore stale tokens."""
        with self._lock:
            run = self._run
            if (
                not self._active
                or self._token != token
                or run is None
                or run.token != token
                or self._phase != _PHASE_PICKER
            ):
                return
        self._on_picker_answer(run, path, picker)

    def _push_picker(self, run: _Run) -> None:
        host = self._host()
        app = self._host_app()
        if host is None or app is None:
            self._end_run()
            return
        options = run.options
        start = "" if options.start_path is None else str(options.start_path)
        picker = _FolderPicker(
            start=start,
            allow_directories=True,
            title="Import into the library",
            priority_suffixes=options.extensions or (),
        )
        run.screens.append(picker)

        def _answer(path: str | None) -> None:
            with self._lock:
                live = (
                    self._active
                    and self._run is run
                    and self._token == run.token
                    and self._phase == _PHASE_PICKER
                )
            if not live:
                return
            remembered = picker.remembered_folder
            callback = options.on_picked
            if callable(callback):
                try:
                    callback(path, remembered)
                except BaseException as exc:
                    if self._is_run_live(run, _PHASE_PICKER):
                        self._say(_markup(_error_text(exc)), refused=True)
                        self._end_run()
                    return
            # The user callback may have cancelled or unmounted.
            self._picked(run.token, picker, path)

        try:
            app.push_screen(picker, _answer)
        except Exception:
            self._end_run()

    def _on_picker_answer(
        self, run: _Run, path: str | None, picker: FilePickerScreen
    ) -> None:
        if not self._is_run_live(run, _PHASE_PICKER):
            return
        if path is None:
            self._say("import cancelled")
            self._end_run()
            return
        run.path = path
        self._push_read(run, path)

    def _push_read(self, run: _Run, path: str) -> None:
        app = self._host_app()
        if app is None:
            self._end_run()
            return
        event = threading.Event()
        run.read_event = event
        with self._lock:
            if not (
                self._active and self._run is run and self._token == run.token
            ):
                return
            self._phase = _PHASE_READ
        progress = IngestProgressScreen(
            "reading", on_stop=event.set, unit_word="file"
        )
        run.read_progress = progress
        run.screens.append(progress)
        try:
            app.push_screen(progress)
        except Exception:
            self._end_run()
            return

        def _progress(done: int, total: int, current: str) -> None:
            _marshal_to_main(
                app, self._read_progress, run, done, total, current
            )

        def _worker() -> None:
            try:
                batch = _read_source(path, run.options, event, _progress)
            except BaseException as exc:
                self._deliver_read_result(app, run, None, exc)
                return
            self._deliver_read_result(app, run, batch, None)

        try:
            app.run_worker(
                _worker,
                thread=True,
                exit_on_error=False,
                group=_FOLDER_READ_GROUP,
            )
        except Exception as exc:
            _retire_screen(progress)
            self._say(_markup(_error_text(exc)), refused=True)
            self._end_run()

    def _deliver_read_result(
        self,
        app: Any,
        run: _Run,
        batch: ParsedBatch | None,
        error: BaseException | None,
    ) -> None:
        """Deliver a result, releasing bookkeeping if the app stopped."""
        try:
            delivered = _marshal_to_main(
                app, self._read_result, run, batch, error
            )
        except Exception:
            delivered = False
        if not delivered:
            self._release_run_if_current(run)

    def _read_progress(
        self,
        run: _Run,
        done: int,
        total: int,
        current: str,
    ) -> None:
        if not self._is_run_live(run, _PHASE_READ):
            return
        progress = run.read_progress
        if progress is None:
            return
        with contextlib.suppress(Exception):
            progress.set_progress(done, total, current)

    def _read_result(
        self,
        run: _Run,
        batch: ParsedBatch | None = None,
        error: BaseException | None = None,
    ) -> None:
        if not self._is_current_run(run, _PHASE_READ):
            return
        progress = run.read_progress
        if progress is not None:
            _retire_screen(progress)
        if not self._host_is_mounted():
            # Unmount invalidates the read: retire only our owned progress
            # and release this run quietly.  No stale report, no unrelated
            # modal pop, and never a newer run's state.
            self._end_run()
            return
        if error is not None:
            self._say(_markup(_error_text(error)), refused=True)
            self._end_run()
            return
        if batch is None:
            self._end_run()
            return
        if batch.cancelled or (
            run.read_event is not None and run.read_event.is_set()
        ):
            self._say("import cancelled")
            self._end_run()
            return
        self._handle_batch(run, batch)

    # -- the batch questions and the policy choice ----------------------

    def _handle_batch(self, run: _Run, batch: ParsedBatch) -> None:
        path = run.path or ""
        name = Path(path).name if path else ""
        if not batch.usable_records:
            self._report_no_usable(run, batch, name)
            return
        if batch.issues:
            with self._lock:
                if not (
                    self._active
                    and self._run is run
                    and self._token == run.token
                    and self._phase == _PHASE_READ
                ):
                    return
                self._phase = _PHASE_DECIDE
            self._ask_valid_subset(run, batch, name)
            return
        with self._lock:
            if not (
                self._active
                and self._run is run
                and self._token == run.token
                and self._phase == _PHASE_READ
            ):
                return
            self._phase = _PHASE_POLICY
        self._push_policy_choice(run, batch)

    def _report_no_usable(
        self, run: _Run, batch: ParsedBatch, name: str
    ) -> None:
        if batch.scanned == 0:
            text = f"{name}: no import files found"
        else:
            text = (
                f"{name}: nothing imported; "
                f"{len(batch.issues)} file(s) could not be used"
            )
            if batch.issues:
                first = batch.issues[0]
                text += f" (first: {first.path}: {first.reason})"
        self._say(text, refused=True)
        self._end_run()

    def _ask_valid_subset(
        self, run: _Run, batch: ParsedBatch, name: str
    ) -> None:
        prompt = _markup(
            f"{batch.usable_records} usable record(s) and "
            f"{len(batch.issues)} issue(s) in {name} — "
            "import the valid subset?"
        )
        confirm = _FolderConfirm(prompt)
        run.screens.append(confirm)

        def _confirm(yes: bool | None) -> None:
            if not self._is_run_live(run, _PHASE_DECIDE):
                return
            if not yes:
                self._say("import cancelled")
                self._end_run()
                return
            with self._lock:
                if not (
                    self._active
                    and self._run is run
                    and self._token == run.token
                    and self._phase == _PHASE_DECIDE
                ):
                    return
                self._phase = _PHASE_POLICY
            self._push_policy_choice(run, batch)

        app = self._host_app()
        if app is None:
            self._end_run()
            return
        try:
            app.push_screen(confirm, _confirm)
        except Exception:
            self._end_run()

    def _policy(
        self, token: int, batch: ParsedBatch, answer: int | None
    ) -> None:
        """Policy answer (diagnostic seam); ignore stale tokens."""
        with self._lock:
            run = self._run
            if (
                not self._active
                or self._token != token
                or run is None
                or run.token != token
                or self._phase != _PHASE_POLICY
            ):
                return
        self._on_policy_answer(run, batch, answer)

    def _push_policy_choice(self, run: _Run, batch: ParsedBatch) -> None:
        choice = _FolderChoice(
            "Folder duplicate policy",
            list(_FOLDER_POLICY_CHOICES),
            current=0,
        )
        run.screens.append(choice)

        def _choice(index: int | None) -> None:
            self._policy(run.token, batch, index)

        app = self._host_app()
        if app is None:
            self._end_run()
            return
        try:
            app.push_screen(choice, _choice)
        except Exception:
            self._end_run()

    def _on_policy_answer(
        self, run: _Run, batch: ParsedBatch, answer: int | None
    ) -> None:
        if not self._is_run_live(run, _PHASE_POLICY):
            return
        if answer is None or not 0 <= answer < len(_FOLDER_POLICY_VALUES):
            self._say("import cancelled")
            self._end_run()
            return
        self._push_commit(run, batch, _FOLDER_POLICY_VALUES[answer])

    # -- the commit --------------------------------------------------------

    def _push_commit(
        self, run: _Run, batch: ParsedBatch, policy: DuplicatePolicy
    ) -> None:
        app = self._host_app()
        host = self._host()
        library = getattr(host, "library", None) if host is not None else None
        if app is None or library is None:
            self._end_run()
            return
        options = run.options
        with self._lock:
            if not (
                self._active
                and self._run is run
                and self._token == run.token
                and self._phase == _PHASE_POLICY
            ):
                return
            self._phase = _PHASE_COMMIT

        def work() -> None:
            self._commit_work(run, batch, policy, options)

        try:
            busy = run_busy(app, work, thread=False)
            run.screens.append(busy)
        except Exception as exc:
            if self._is_current_run(run, _PHASE_COMMIT):
                self._say(_error_text(exc), refused=True)
                self._end_run()

    def _commit_work(
        self,
        run: _Run,
        batch: ParsedBatch,
        policy: DuplicatePolicy,
        options: FolderImport,
    ) -> None:
        # Runs on the MAIN thread, after the busy popup paints.
        if not self._is_run_live(run, _PHASE_COMMIT):
            return
        host = self._host()
        library = getattr(host, "library", None) if host is not None else None
        if library is None:
            self._end_run()
            return
        try:
            summary = commit_units(
                library,
                batch.units,
                policy=policy,
                after_unit=options.after_unit,
                hidden="auto",
            )
        except BaseException as exc:
            if self._is_current_run(run, _PHASE_COMMIT):
                self._say(_error_text(exc), refused=True)
                self._end_run()
            return
        if not self._is_current_run(run, _PHASE_COMMIT):
            return
        self._finish_commit(run, batch, summary)

    def _finish_commit(
        self, run: _Run, batch: ParsedBatch, summary: IngestSummary
    ) -> None:
        combined = combine(batch, summary)
        try:
            self._host_call("refill_keeping_place")
            self._say(_summary_message(combined))
            callback = run.options.on_complete
            if callable(callback):
                try:
                    callback(combined)
                except BaseException as exc:
                    self._say(_error_text(exc), refused=True)
        finally:
            self._end_run()


# One persistent controller per host, keyed weakly by the host.
_controller_registry: weakref.WeakKeyDictionary[
    Any, FolderImportController
] = weakref.WeakKeyDictionary()


def _controller_for(
    host: Any, options: FolderImport
) -> FolderImportController:
    """Return the host's persistent controller, replacing idle options."""
    controller = _controller_registry.get(host)
    if controller is None:
        controller = FolderImportController(host, options)
        _controller_registry[host] = controller
    elif not controller.active:
        controller._options = options
        # Keep the weak host reference but refresh the configuration.
        controller._host_ref = weakref.ref(host)
    return controller


def pick_folder_import(host: Any, options: FolderImport) -> None:
    """Open the folder import picker through the host's controller.

    The host's controller is persistent and reused; an active controller is
    never replaced, so a repeated call cannot start an overlapping read.
    """
    controller = _controller_for(host, options)
    controller.start()
