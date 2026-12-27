"""F02 real pilot, actual SQLite, generic invented records only."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest
from textual.app import App
from textual.pilot import Pilot
from textual.screen import Screen

from vinsynlib.ingest import (
    IngestIssue,
    IngestSummary,
    ParsedRecord,
    ParsedUnit,
)
from vinsynlib.staging import ImportFile, decode_archive_provenance
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.folderimport import FolderImport, FolderImportController
from vinsynlib.ui.modals import ChoiceScreen
from vinsynlib.ui.picker import FilePickerScreen


class Codec(RecordCodec):
    kinds = {"generic": KindSpec("generic", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 8), (16, 8))

    def fx_bytes(self, record: bytes, kind: str) -> bytes:
        return record[2:3]


class Host(Screen[None]):
    def __init__(self, library: SyxLibrary, options: FolderImport) -> None:
        super().__init__()
        self.library = library
        self.messages: list[tuple[str, bool]] = []
        self.refills: list[int] = []
        self.controller = FolderImportController(self, options)
        self.busy: str | None = None

    def say(self, text: str, *, refused: bool = False) -> None:
        self.messages.append((text, refused))

    def refuse_if_busy(self) -> str | None:
        return self.busy

    def refill_keeping_place(self) -> None:
        self.refills.append(threading.get_ident())


def parse(files: Sequence[ImportFile]) -> ParsedUnit:
    item = files[0]
    data = item.local_path.read_bytes()
    if data == b"bad":
        raise ValueError(f"unusable {item.local_path}")
    return ParsedUnit(
        item.display_path,
        (item.provenance,),
        "generic",
        (ParsedRecord("generic", data),),
    )


async def picked(pilot: Pilot[None], host: Host, path: Path) -> None:
    host.controller.start()
    await pilot.pause()
    picker = pilot.app.screen
    assert isinstance(picker, FilePickerScreen)
    picker.dismiss(str(path))
    await pilot.pause()
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


async def commit(pilot: Pilot[None], index: int = 0) -> None:
    assert isinstance(pilot.app.screen, ChoiceScreen)
    if index:
        await pilot.press(*(["down"] * index))
    await pilot.press("enter")
    await pilot.pause()
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


async def test_nested_folder_archive_provenance_and_thread_boundaries(
    tmp_path: Path,
) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "plain.syx").write_bytes(b"AA12")
    with ZipFile(tmp_path / "archive.zip", "w") as archive:
        archive.writestr("inner.syx", b"BB34")
    main = threading.get_ident()
    parsers: list[int] = []
    hooks: list[int] = []
    completed: list[tuple[int, IngestSummary]] = []
    chosen: list[tuple[int, str | None, str]] = []
    local_paths: list[Path] = []

    def parser(files: Sequence[ImportFile]) -> ParsedUnit:
        parsers.append(threading.get_ident())
        local_paths.append(files[0].local_path)
        return parse(files)

    def after(
        unit: ParsedUnit, imported: int
    ) -> tuple[dict[str, int], Sequence[IngestIssue]]:
        hooks.append(threading.get_ident())
        return {"linked": imported}, ()

    def complete(summary: IngestSummary) -> None:
        completed.append((threading.get_ident(), summary))

    options = FolderImport(
        parser,
        extensions=(".syx",),
        start_path=tmp_path,
        after_unit=after,
        on_complete=complete,
        on_picked=lambda path, remembered: chosen.append(
            (threading.get_ident(), path, remembered)
        ),
    )
    with SyxLibrary(":memory:", codec=Codec()) as library:
        host = Host(library, options)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            host.controller.start()
            await pilot.pause()
            # Real ctrl+d folder answer (not a synthetic dismiss).
            await pilot.press("ctrl+d")
            await pilot.pause()
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(pilot.app.screen, ChoiceScreen)
            assert pilot.app.screen._choices == [
                "Skip all duplicates of the same sound",
                "Skip 100% duplicates",
                "Insert without checking (--no-dupe-check)",
            ]
            assert pilot.app.screen._current == 0
            await commit(pilot)
            assert not host.controller.active
            assert library.count() == 2  # SQLite itself enforces main thread.
            paths = [row.source_path for row in library.list_records()]
            assert str(sub / "plain.syx") in paths
            encoded = next(
                path for path in paths if path.startswith("archive-v1:")
            )
            assert decode_archive_provenance(encoded) == (
                tmp_path / "archive.zip",
                ("inner.syx",),
            )
            assert all(tid != main for tid in parsers)
            assert hooks == [main, main]
            assert completed[0][0] == main
            assert completed[0][1].extra == {"linked": 2}
            assert completed[0][1].scanned == 2
            assert chosen == [(main, str(tmp_path), str(tmp_path.parent))]
            assert host.refills == [main]
            assert host.messages[-1] == (
                "imported 2, skipped 0, scanned 2, failed 0",
                False,
            )
            assert any(not local.exists() for local in local_paths)


@pytest.mark.parametrize(
    ("index", "incoming", "expected"),
    [(0, b"AAX2", 0), (1, b"AAX2", 1), (1, b"ZA12", 0), (2, b"ZA12", 1)],
)
async def test_three_automatic_policy_mapping_for_plain_file(
    tmp_path: Path,
    index: int,
    incoming: bytes,
    expected: int,
) -> None:
    path = tmp_path / "explicit.other"
    path.write_bytes(incoming)
    summaries: list[IngestSummary] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        library.insert_record(b"AA12", kind="generic")
        host = Host(
            library,
            FolderImport(
                parse,
                extensions=(),
                start_path=tmp_path,
                on_complete=summaries.append,
            ),
        )
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, path)
            await commit(pilot, index)
            assert summaries[0].imported == expected
            assert summaries[0].skipped == 1 - expected
            assert library.count() == 1 + expected
            assert not host.controller.active


@pytest.mark.parametrize("index", [0, 1, 2])
async def test_hidden_skip_or_bypass(tmp_path: Path, index: int) -> None:
    path = tmp_path / "input.syx"
    path.write_bytes(b"ZA12")
    summaries: list[IngestSummary] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        library.hide(library.insert_record(b"AA12", kind="generic"))
        host = Host(library, FolderImport(parse, on_complete=summaries.append))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, path)
            await commit(pilot, index)
            summary = summaries[0]
            assert summary.hidden_skipped == (0 if index == 2 else 1)
            assert summary.imported == (1 if index == 2 else 0)
            assert ("already hidden" in host.messages[-1][0]) == (index != 2)


@pytest.mark.parametrize("accept", [False, True])
async def test_partial_subset_confirmation(
    tmp_path: Path, accept: bool
) -> None:
    (tmp_path / "valid.syx").write_bytes(b"AA12")
    (tmp_path / "broken.syx").write_bytes(b"bad")
    summaries: list[IngestSummary] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        host = Host(library, FolderImport(parse, on_complete=summaries.append))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, tmp_path)
            assert isinstance(pilot.app.screen, ConfirmScreen)
            assert pilot.app.screen.prompt_text == (
                "1 usable record(s) and 1 issue(s) in "
                f"{tmp_path.name} — import the valid subset?"
            )
            assert library.count() == 0
            await pilot.press("y" if accept else "n")
            await pilot.pause()
            if accept:
                await commit(pilot)
                assert summaries[0].files_failed == 1
                assert "broken.syx" in host.messages[-1][0]
                assert summaries[0].scanned == 2
            else:
                assert not summaries
                assert host.messages[-1] == ("import cancelled", False)
            assert library.count() == int(accept)
            assert not host.controller.active


@pytest.mark.parametrize("mode", ["empty", "bad", "none", "zero-record-unit"])
async def test_empty_or_nothing_usable(tmp_path: Path, mode: str) -> None:
    def parser(files: Sequence[ImportFile]) -> ParsedUnit | None:
        if mode == "none":
            return None
        if mode == "zero-record-unit":
            return ParsedUnit("empty", (files[0].provenance,), "generic", ())
        return parse(files)

    if mode != "empty":
        (tmp_path / "broken.syx").write_bytes(b"bad")
    with SyxLibrary(":memory:", codec=Codec()) as library:
        host = Host(library, FolderImport(parser))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, tmp_path)
            assert pilot.app.screen is host
            assert not host.controller.active
            text, refused = host.messages[-1]
            assert refused and text.startswith(tmp_path.name + ":")
            if mode == "empty":
                assert text.endswith("no import files found")
            else:
                count = 1 if mode == "bad" else 0
                assert f"nothing imported; {count} file(s)" in text
            assert library.count() == 0


async def test_store_rollback_one_unit_and_continue(tmp_path: Path) -> None:
    (tmp_path / "a-invalid.syx").write_bytes(b"short")
    (tmp_path / "z-valid.syx").write_bytes(b"AA12")
    summaries: list[IngestSummary] = []
    with SyxLibrary(":memory:", codec=Codec()) as library:
        host = Host(library, FolderImport(parse, on_complete=summaries.append))
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, tmp_path)
            await commit(pilot)
            assert library.count() == 1
            assert summaries[0].units_rolled_back == 1
            assert summaries[0].files_failed == 1
            assert summaries[0].scanned == 2
            assert "first: a-invalid.syx" in host.messages[-1][0]


@pytest.mark.parametrize("which", ["picked", "complete"])
async def test_callback_failure_is_reported_without_crash(
    tmp_path: Path,
    which: str,
) -> None:
    path = tmp_path / "input.syx"
    path.write_bytes(b"AA12")

    def fail(*args: Any) -> None:
        raise RuntimeError(f"{which} hook failed")

    options = FolderImport(
        parse,
        on_picked=fail if which == "picked" else None,
        on_complete=fail if which == "complete" else None,
    )
    with SyxLibrary(":memory:", codec=Codec()) as library:
        host = Host(library, options)
        async with App[None]().run_test() as pilot:
            await pilot.app.push_screen(host)
            await picked(pilot, host, path)
            if which == "complete":
                await commit(pilot)
            assert not host.controller.active
            assert library.count() == int(which == "complete")
            assert host.messages[-1] == (f"{which} hook failed", True)
