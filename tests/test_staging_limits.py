# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# Ported from tg500ed (tests/test_archiveimport_limits.py),
# GPL-2.0-or-later, by tg500ed contributors.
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

"""Per-archive budgets and duplicate-member provenance."""

from __future__ import annotations

import gzip
import io
import tarfile
import warnings
import zipfile
from pathlib import Path

from vinsynlib import staging

ArchiveLimits = staging.ArchiveLimits
decode_archive_provenance = staging.decode_archive_provenance
materialize_source = staging.materialize_source
stage_import_source = staging.stage_import_source


def write_zip(path: Path, members: list[tuple[str, bytes]]) -> Path:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(
            path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for name, data in members:
                archive.writestr(name, data)
    return path


def zip_bytes(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(
            buffer, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for name, data in members:
                archive.writestr(name, data)
    return buffer.getvalue()


def gzip_bytes(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer) as handle:
        handle.write(data)
    return buffer.getvalue()


def write_tar(path: Path, members: list[tuple[str, bytes]]) -> Path:
    with tarfile.open(path, "w") as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def chains(provenances: list[str]) -> list[tuple[str, ...]]:
    result: list[tuple[str, ...]] = []
    for provenance in provenances:
        decoded = decode_archive_provenance(provenance)
        assert decoded is not None
        result.append(decoded[1])
    return result


def materialized_bytes(provenance: str) -> bytes:
    with materialize_source(provenance) as path:
        return path.read_bytes()


# --- per-top-level-archive budgets -------------------------------------------


def test_two_zips_each_under_total_limit_both_stage(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    write_zip(source / "a.zip", [("a.txt", b"a" * 10)])
    write_zip(source / "b.zip", [("b.txt", b"b" * 10)])
    limits = ArchiveLimits(max_total_bytes=15)
    with stage_import_source(source, limits=limits) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "a.zip!a.txt",
            "b.zip!b.txt",
        ]
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"a" * 10,
            b"b" * 10,
        ]
        provenances = [item.provenance for item in staged.files]
    assert materialized_bytes(provenances[0]) == b"a" * 10
    assert materialized_bytes(provenances[1]) == b"b" * 10


def test_one_zip_over_total_limit_rejected(tmp_path: Path) -> None:
    source = write_zip(tmp_path / "pack.zip", [("big.txt", b"x" * 20)])
    limits = ArchiveLimits(max_total_bytes=15)
    with stage_import_source(source, limits=limits) as staged:
        assert staged.files == ()
        assert any("total" in issue.reason for issue in staged.issues)


def test_total_limit_still_applies_within_one_archive(
    tmp_path: Path,
) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        [("a.txt", b"a" * 10), ("b.txt", b"b" * 10)],
    )
    limits = ArchiveLimits(max_total_bytes=15)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "pack.zip!a.txt"
        ]
        assert any("total" in issue.reason for issue in staged.issues)


def test_nested_archives_share_top_level_budget(tmp_path: Path) -> None:
    leaf = b"L" * 64
    inner = zip_bytes([("leaf.txt", leaf)])
    # The outer member (the inner archive itself) fits, but charging the
    # leaf against the same budget would not.
    limits = ArchiveLimits(max_total_bytes=len(inner) + len(leaf) // 2)
    source = write_zip(
        tmp_path / "outer.zip",
        [("inner.zip", inner), ("top.txt", b"top")],
    )
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "outer.zip!top.txt"
        ]
        assert any("total" in issue.reason for issue in staged.issues)
        assert any("leaf.txt" in issue.path for issue in staged.issues)


# --- duplicate member provenance ---------------------------------------------


def test_zip_duplicate_members_round_trip(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        [
            ("voice.syx", b"first"),
            ("voice.syx", b"second"),
            ("other.txt", b"other"),
        ],
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "pack.zip!voice.syx",
            "pack.zip!voice.syx",
            "pack.zip!other.txt",
        ]
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"first",
            b"second",
            b"other",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [
        ("voice.syx",),
        ("voice.syx~2",),
        ("other.txt",),
    ]
    assert materialized_bytes(provenances[0]) == b"first"
    assert materialized_bytes(provenances[1]) == b"second"


def test_tar_duplicate_members_round_trip(tmp_path: Path) -> None:
    source = write_tar(
        tmp_path / "pack.tar",
        [("voice.syx", b"first"), ("voice.syx", b"second")],
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"first",
            b"second",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [("voice.syx",), ("voice.syx~2",)]
    assert materialized_bytes(provenances[0]) == b"first"
    assert materialized_bytes(provenances[1]) == b"second"


def test_zip_duplicate_members_pass_extension_filter(
    tmp_path: Path,
) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        [("voice.syx", b"first"), ("voice.syx", b"second")],
    )
    with stage_import_source(source, extensions=[".syx"]) as staged:
        assert staged.issues == ()
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"first",
            b"second",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [("voice.syx",), ("voice.syx~2",)]
    assert materialized_bytes(provenances[1]) == b"second"


def test_nested_duplicate_outer_archive_round_trip(
    tmp_path: Path,
) -> None:
    inner_first = zip_bytes(
        [("leaf.txt", b"first-leaf"), ("sibling.txt", b"sib1")]
    )
    inner_second = zip_bytes(
        [("leaf.txt", b"second-leaf"), ("sibling.txt", b"sib2")]
    )
    source = write_zip(
        tmp_path / "outer.zip",
        [("inner.zip", inner_first), ("inner.zip", inner_second)],
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"first-leaf",
            b"sib1",
            b"second-leaf",
            b"sib2",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [
        ("inner.zip", "leaf.txt"),
        ("inner.zip", "sibling.txt"),
        ("inner.zip~2", "leaf.txt"),
        ("inner.zip~2", "sibling.txt"),
    ]
    assert materialized_bytes(provenances[0]) == b"first-leaf"
    assert materialized_bytes(provenances[2]) == b"second-leaf"
    with materialize_source(provenances[2]) as path:
        assert (path.parent / "sibling.txt").read_bytes() == b"sib2"


def test_nested_duplicate_leaf_members_round_trip(
    tmp_path: Path,
) -> None:
    inner = zip_bytes(
        [("leaf.txt", b"inner-first"), ("leaf.txt", b"inner-second")]
    )
    source = write_zip(tmp_path / "outer.zip", [("inner.zip", inner)])
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"inner-first",
            b"inner-second",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [
        ("inner.zip", "leaf.txt"),
        ("inner.zip", "leaf.txt~2"),
    ]
    assert materialized_bytes(provenances[0]) == b"inner-first"
    assert materialized_bytes(provenances[1]) == b"inner-second"


def test_zip_duplicate_single_file_members_round_trip(
    tmp_path: Path,
) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        [
            ("voice.syx.gz", gzip_bytes(b"first")),
            ("voice.syx.gz", gzip_bytes(b"second")),
        ],
    )
    with stage_import_source(source, extensions=[".syx"]) as staged:
        assert staged.issues == ()
        assert [item.local_path.read_bytes() for item in staged.files] == [
            b"first",
            b"second",
        ]
        provenances = [item.provenance for item in staged.files]
    assert chains(provenances) == [
        ("voice.syx.gz", "voice.syx"),
        ("voice.syx.gz~2", "voice.syx"),
    ]
    assert materialized_bytes(provenances[0]) == b"first"
    assert materialized_bytes(provenances[1]) == b"second"
