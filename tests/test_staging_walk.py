# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# The walk-rule cases follow emorphed's tests/test_importtree.py
# (GPL-2.0-or-later, emorphed contributors), restated for staging.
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

"""The agreed directory-walk rules, the temp prefix and the exports."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from vinsynlib import staging

materialize_source = staging.materialize_source
stage_import_source = staging.stage_import_source

SUFFIXES = (".syx", ".sysex", ".sqs", ".mid", ".midi")


def touch(path: Path) -> Path:
    path.write_bytes(b"\xf0\xf7")
    return path


def walk(
    source: Path, **kwargs: object
) -> tuple[list[str], list[tuple[str, str]]]:
    """Displays and (path, reason) issues of one staging run."""
    with stage_import_source(source, **kwargs) as staged:  # type: ignore[arg-type]
        files = [item.display_path for item in staged.files]
        issues = [(issue.path, issue.reason) for issue in staged.issues]
    return files, issues


def test_exports_are_exactly_the_public_api() -> None:
    assert staging.__all__ == [
        "ArchiveError",
        "ArchiveLimits",
        "ImportFile",
        "ScanIssue",
        "StagedImport",
        "decode_archive_provenance",
        "encode_archive_provenance",
        "is_archive_path",
        "materialize_source",
        "stage_import_source",
    ]


def test_plain_sorted_depth_first_order(tmp_path: Path) -> None:
    (tmp_path / "Alpha").mkdir()
    (tmp_path / "alpha-two").mkdir()
    touch(tmp_path / "Alpha" / "z.syx")
    touch(tmp_path / "alpha-two" / "b.syx")
    touch(tmp_path / "B.syx")
    files, issues = walk(tmp_path, extensions=SUFFIXES)
    assert files == ["Alpha/z.syx", "B.syx", "alpha-two/b.syx"]
    assert issues == []


def test_non_recursive_lists_only_the_top_level(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    touch(tmp_path / "sub" / "inside.syx")
    touch(tmp_path / "top.syx")
    (tmp_path / "otherdir").mkdir()
    files, issues = walk(tmp_path, recursive=False, extensions=SUFFIXES)
    assert files == ["top.syx"]
    assert issues == []


def test_suffix_filter_is_case_insensitive(tmp_path: Path) -> None:
    names = ["f.SYX", "f.SySeX", "f.SQS", "f.MID", "f.MIDI", "notes.txt"]
    for name in names:
        touch(tmp_path / name)
    touch(tmp_path / "backup.syx.bak")
    files, _issues = walk(tmp_path, extensions=SUFFIXES)
    assert files == sorted(names[:5])


def test_a_file_named_directly_ignores_the_filter(tmp_path: Path) -> None:
    plain = touch(tmp_path / "readme.txt")
    with stage_import_source(plain, extensions=SUFFIXES) as staged:
        assert [item.provenance for item in staged.files] == [str(plain)]
        assert staged.issues == ()


def test_a_symlink_to_a_file_named_directly_is_staged_as_the_link(
    tmp_path: Path,
) -> None:
    target = touch(tmp_path / "target.syx")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    with stage_import_source(link, extensions=SUFFIXES) as staged:
        assert [item.display_path for item in staged.files] == ["link.txt"]
        assert [item.provenance for item in staged.files] == [
            str(link.absolute())
        ]


def test_a_symlink_to_a_file_inside_a_walk_is_staged(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target = touch(outside / "target.syx")
    root = tmp_path / "root"
    root.mkdir()
    (root / "link.syx").symlink_to(target)
    with stage_import_source(root, extensions=SUFFIXES) as staged:
        assert [item.display_path for item in staged.files] == ["link.syx"]
        assert staged.files[0].local_path.read_bytes() == b"\xf0\xf7"
        assert staged.issues == ()


def test_a_symlinked_directory_is_reported_not_followed(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    touch(real / "inside.syx")
    container = tmp_path / "container"
    container.mkdir()
    (container / "linked").symlink_to(real, target_is_directory=True)
    files, issues = walk(container, extensions=SUFFIXES)
    assert files == []
    assert issues == [("linked", "symlinked directory not followed")]


def test_a_nested_symlinked_directory_is_reported_by_display_path(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "linked").symlink_to(real, target_is_directory=True)
    files, issues = walk(root)
    assert files == []
    assert issues == [("sub/linked", "symlinked directory not followed")]


def test_a_symlinked_directory_is_silent_when_not_recursive(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    touch(real / "inside.syx")
    root = tmp_path / "root"
    root.mkdir()
    (root / "linked").symlink_to(real, target_is_directory=True)
    touch(root / "top.syx")
    files, issues = walk(root, recursive=False, extensions=SUFFIXES)
    assert files == ["top.syx"]
    assert issues == []


def test_a_top_level_symlinked_directory_is_not_followed(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    touch(real / "inside.syx")
    link = tmp_path / "linked"
    link.symlink_to(real, target_is_directory=True)
    for recursive in (True, False):
        files, issues = walk(link, recursive=recursive)
        assert files == []
        assert issues == [(str(link), "symlinked directory not followed")]


def test_a_broken_symlink_with_an_import_suffix_is_reported(
    tmp_path: Path,
) -> None:
    (tmp_path / "gone.syx").symlink_to(tmp_path / "missing.syx")
    files, issues = walk(tmp_path, extensions=SUFFIXES)
    assert files == []
    assert issues == [("gone.syx", "broken symlink")]


def test_a_broken_symlink_without_an_import_suffix_is_ignored(
    tmp_path: Path,
) -> None:
    (tmp_path / "gone.txt").symlink_to(tmp_path / "missing.syx")
    (tmp_path / "README").symlink_to(tmp_path / "nowhere")
    touch(tmp_path / "keep.mid")
    files, issues = walk(tmp_path, extensions=SUFFIXES)
    assert files == ["keep.mid"]
    assert issues == []


def test_without_a_filter_every_broken_symlink_is_reported(
    tmp_path: Path,
) -> None:
    (tmp_path / "README").symlink_to(tmp_path / "nowhere")
    files, issues = walk(tmp_path)
    assert files == []
    assert issues == [("README", "broken symlink")]


def test_a_missing_source_is_an_issue(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    files, issues = walk(missing)
    assert files == []
    assert issues == [(str(missing), "source does not exist")]


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="chmod-based unreadable directories need a POSIX non-root user",
)
def test_an_unreadable_directory_is_an_issue_and_the_walk_goes_on(
    tmp_path: Path,
) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0o000)
    touch(tmp_path / "keep.syx")
    try:
        files, issues = walk(tmp_path, extensions=SUFFIXES)
    finally:
        blocked.chmod(0o700)
    assert files == ["keep.syx"]
    assert len(issues) == 1
    assert issues[0][0] == str(blocked)
    assert issues[0][1].startswith("cannot read directory: ")


def make_zip(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("inner.syx", b"\xf0inner\xf7")
    return path


def test_the_staging_directory_uses_the_default_prefix(tmp_path: Path) -> None:
    source = make_zip(tmp_path / "pack.zip")
    with stage_import_source(source) as staged:
        assert staged.root is not None
        assert staged.root.name.startswith("vinsynlib-stage-")
        root = staged.root
    assert not root.exists()


def test_the_staging_directory_takes_the_callers_prefix(
    tmp_path: Path,
) -> None:
    source = make_zip(tmp_path / "pack.zip")
    with stage_import_source(source, temp_prefix="kwsed-stage-") as staged:
        assert staged.root is not None
        assert staged.root.name.startswith("kwsed-stage-")


def test_materialising_uses_the_default_and_the_callers_prefix(
    tmp_path: Path,
) -> None:
    source = make_zip(tmp_path / "pack.zip")
    with stage_import_source(source) as staged:
        provenance = staged.files[0].provenance
    with materialize_source(provenance) as path:
        assert path.read_bytes() == b"\xf0inner\xf7"
        assert path.parent.parent.name.startswith("vinsynlib-materialize-")
    with materialize_source(provenance, temp_prefix="rxved-mat-") as path:
        assert path.parent.parent.name.startswith("rxved-mat-")
        root = path.parent.parent
    assert not root.exists()
