"""F01 pure reading regression tests; independent of F02 test helpers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest

from vinsynlib.ingest import IngestIssue, ParsedRecord, ParsedUnit
from vinsynlib.staging import ImportFile, decode_archive_provenance
from vinsynlib.ui.folderimport import FolderImport, _read_source


def test_read_group_hooks_suffixes_and_durable_archive_cleanup(
    tmp_path: Path,
) -> None:
    with ZipFile(tmp_path / "source.zip", "w") as archive:
        archive.writestr("a.SYX", b"alpha")
        archive.writestr("b.SYX", b"beta")
        archive.writestr("readme", b"not data")
    seen: list[ImportFile] = []
    skipped: list[str] = []
    grouped: list[tuple[ImportFile, ...]] = []
    progress: list[tuple[int, int, str]] = []

    def skip(item: ImportFile) -> bool:
        skipped.append(item.display_path)
        return False

    def group(
        files: Sequence[ImportFile],
    ) -> tuple[Sequence[Sequence[ImportFile]], Sequence[IngestIssue]]:
        grouped.append(tuple(files))
        return [files], [IngestIssue("companion", "note")]

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        seen.extend(files)
        return ParsedUnit(
            files[0].display_path,
            tuple(item.provenance for item in files),
            "generic",
            tuple(
                ParsedRecord("generic", item.local_path.read_bytes())
                for item in files
            ),
        )

    batch = _read_source(
        str(tmp_path),
        FolderImport(
            parse,
            extensions=("SYX",),
            group=group,
            skip_file=skip,
        ),
        Event(),
        lambda *args: progress.append(args),
    )
    assert batch.usable_records == 2
    assert batch.scanned == 2
    assert len(grouped) == 1 and len(skipped) == 2
    assert progress == [(1, 1, "source.zip!a.SYX")]
    assert batch.issues == (IngestIssue("companion", "note"),)
    assert not batch.cancelled
    assert all(not item.local_path.exists() for item in seen)
    assert decode_archive_provenance(batch.units[0].provenance[0]) == (
        tmp_path / "source.zip",
        ("a.SYX",),
    )


def test_last_parser_cancel_marks_entire_batch(tmp_path: Path) -> None:
    path = tmp_path / "last.any"
    path.write_bytes(b"generic")
    cancel = Event()

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        cancel.set()
        return ParsedUnit(
            "last",
            (files[0].provenance,),
            "generic",
            (ParsedRecord("generic", b"generic"),),
        )

    batch = _read_source(
        str(path),
        FolderImport(parse, extensions=()),
        cancel,
        lambda *_: None,
    )
    assert batch.cancelled and batch.usable_records == 1


@pytest.mark.parametrize("unexpected", [False, True])
def test_failure_paths_are_stable_and_extraction_is_cleaned(
    tmp_path: Path,
    unexpected: bool,
) -> None:
    path = tmp_path / "broken.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("inside.syx", b"generic")
    seen: list[Path] = []

    def parse(files: Sequence[ImportFile]) -> ParsedUnit:
        local = files[0].local_path
        seen.append(local)
        message = f"cannot read {local}"
        if unexpected:
            raise LookupError(message)
        raise ValueError(message)

    if unexpected:
        with pytest.raises(
            RuntimeError, match=r"broken\.zip!inside\.syx"
        ) as exc:
            _read_source(
                str(path), FolderImport(parse), Event(), lambda *_: None
            )
        assert str(seen[0]) not in str(exc.value)
    else:
        batch = _read_source(
            str(path), FolderImport(parse), Event(), lambda *_: None
        )
        assert batch.files_failed == 1
        assert batch.issues[0].path == "broken.zip!inside.syx"
        assert batch.issues[0].reason == ("cannot read broken.zip!inside.syx")
    assert seen and all(not local.exists() for local in seen)
