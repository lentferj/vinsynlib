# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""F01 own checks: staging conventions, stops and stable error paths."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest

from vinsynlib.ingest import ParsedRecord, ParsedUnit
from vinsynlib.staging import ImportFile
from vinsynlib.ui.folderimport import FolderImport, _read_source


def _parse(files: Sequence[ImportFile]) -> ParsedUnit:
    return ParsedUnit(
        files[0].display_path,
        (files[0].provenance,),
        "generic",
        (ParsedRecord("generic", files[0].local_path.read_bytes()),),
    )


def test_cancelled_event_before_read_parses_nothing(tmp_path: Path) -> None:
    (tmp_path / "a.syx").write_bytes(b"generic")
    cancel = Event()
    cancel.set()
    seen: list[str] = []

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        seen.append(files[0].display_path)
        return _parse(files)

    batch = _read_source(
        str(tmp_path), FolderImport(parse), cancel, lambda *_: None
    )
    assert batch.cancelled and batch.scanned == 1
    assert batch.usable_records == 0 and seen == []


@pytest.mark.parametrize(
    ("extensions", "expected"),
    [
        (None, 3),
        (("SYX",), 1),
        ((" .sysex ", "syx"), 2),
        (("sysex",), 1),
        ((), 0),
    ],
)
def test_suffix_conventions_pass_to_staging(
    tmp_path: Path,
    extensions: tuple[str, ...] | None,
    expected: int,
) -> None:
    (tmp_path / "a.SYX").write_bytes(b"generic")
    (tmp_path / "b.sysex").write_bytes(b"generic")
    (tmp_path / "c.txt").write_bytes(b"generic")
    found: list[str] = []

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        found.append(files[0].display_path)
        return _parse(files)

    batch = _read_source(
        str(tmp_path),
        FolderImport(parse, extensions=extensions),
        Event(),
        lambda *_: None,
    )
    assert batch.usable_records == expected
    assert len(found) == expected


def test_explicit_plain_file_ignores_extension_filter(tmp_path: Path) -> None:
    path = tmp_path / "no-suffix"
    path.write_bytes(b"generic")
    batch = _read_source(
        str(path),
        FolderImport(_parse, extensions=(".syx",)),
        Event(),
        lambda *_: None,
    )
    assert batch.usable_records == 1
    assert batch.units[0].provenance == (str(path.absolute()),)


def test_temp_prefix_used_and_extraction_cleaned(tmp_path: Path) -> None:
    archive = tmp_path / "outer.zip"
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("inner.syx", b"generic")
    roots: list[Path] = []
    locals_seen: list[Path] = []

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        local = files[0].local_path
        locals_seen.append(local)
        roots.append(local.parent)
        return _parse(files)

    batch = _read_source(
        str(archive),
        FolderImport(parse, temp_prefix="own-prefix-"),
        Event(),
        lambda *_: None,
    )
    assert batch.usable_records == 1
    assert roots[0].parent.name.startswith("own-prefix-")
    assert all(not local.exists() for local in locals_seen)
    assert not roots[0].parent.exists()


def test_staging_reason_with_extraction_path_is_stabilised(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "outer.zip"
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("bad.zip", b"not a zip")

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        return _parse(files)

    batch = _read_source(
        str(archive), FolderImport(parse), Event(), lambda *_: None
    )
    assert batch.files_failed == 1
    issue = batch.issues[0]
    assert issue.path == "outer.zip!bad.zip"
    assert "outer.zip!bad.zip" in issue.reason
    assert str(tmp_path) not in issue.reason
    assert "vinsynlib-stage-" not in issue.reason
