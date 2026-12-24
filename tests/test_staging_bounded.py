# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# Ported from tg500ed (tests/test_archiveimport_bounded.py),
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

"""Tar detection and ratio checks must not decompress unbounded streams.

A tiny ``tar.gz``/``tar.xz`` can declare a member of many megabytes of
zeros.  Staging and materialising it under small limits must be
rejected from the member's header -- after reading at most a tar
record or two -- rather than by scanning the whole decompressed
stream first, and must never produce the giant member as output.
"""

from __future__ import annotations

import gzip
import io
import tarfile
import time
from pathlib import Path

import pytest

from vinsynlib import staging

archiveimport = staging

ArchiveError = staging.ArchiveError
ArchiveLimits = staging.ArchiveLimits
StagedImport = staging.StagedImport
encode_archive_provenance = staging.encode_archive_provenance
materialize_source = staging.materialize_source
stage_import_source = staging.stage_import_source

#: Limits every huge-member case below is staged under.
SMALL_LIMITS = ArchiveLimits(
    max_member_bytes=1024, max_total_bytes=2048, max_ratio=10.0
)

HUGE_SIZE = 8 * 1024 * 1024


def write_tar(
    path: Path, members: list[tuple[str, bytes]], mode: str = "w:gz"
) -> Path:
    with tarfile.open(path, mode) as archive:  # type: ignore[call-overload]
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def write_huge_tar(path: Path, mode: str) -> Path:
    """A tar whose only member is ``HUGE_SIZE`` zero bytes."""
    return write_tar(path, [("zeros.bin", b"\x00" * HUGE_SIZE)], mode)


def install_counting_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> list[archiveimport._BoundedReader]:
    """Patch in a bounded reader that records bytes delivered.

    The production reader is subclassed unchanged, so the counts are
    exactly the decompressed bytes the tar scanner pulled through.
    """
    real = archiveimport._BoundedReader
    instances: list[archiveimport._BoundedReader] = []

    class CountingReader(real):  # type: ignore[valid-type,misc]
        def __init__(self, source: object, budget: int) -> None:
            super().__init__(source, budget)
            self.bytes_read = 0
            instances.append(self)

        def read(self, size: int | None = -1) -> bytes:
            data: bytes = super().read(size)
            self.bytes_read += len(data)
            return data

    monkeypatch.setattr(archiveimport, "_BoundedReader", CountingReader)
    return instances


def max_bytes_read(instances: list[archiveimport._BoundedReader]) -> int:
    return max(getattr(instance, "bytes_read", 0) for instance in instances)


def forbid_getmembers(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Patch ``TarFile.getmembers`` to fail the test if it is called."""
    calls: list[str] = []

    def fake_getmembers(self: tarfile.TarFile) -> list[tarfile.TarInfo]:
        calls.append(str(self.name or ""))
        raise AssertionError("getmembers() must not scan the tar stream")

    monkeypatch.setattr(tarfile.TarFile, "getmembers", fake_getmembers)
    return calls


def staged_bytes(staged: StagedImport) -> int:
    if staged.root is None:
        return 0
    return sum(
        path.stat().st_size
        for path in staged.root.rglob("*")
        if path.is_file()
    )


# --- huge declared members ---------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "mode"),
    [("big.tar.gz", "w:gz"), ("big.tar.xz", "w:xz")],
)
def test_huge_tar_member_rejected_quickly(
    tmp_path: Path, filename: str, mode: str
) -> None:
    source = write_huge_tar(tmp_path / filename, mode)
    # The compressed stream really is tiny next to the declared member.
    assert source.stat().st_size < HUGE_SIZE // 10
    started = time.monotonic()
    with stage_import_source(source, limits=SMALL_LIMITS) as staged:
        elapsed = time.monotonic() - started
        assert staged.files == ()
        assert staged.issues
        reasons = " ".join(issue.reason for issue in staged.issues)
        assert any(word in reasons for word in ("ratio", "member", "total"))
        # Nothing remotely giant was written out while rejecting it.
        assert staged_bytes(staged) <= SMALL_LIMITS.max_total_bytes
    assert elapsed < 5.0


@pytest.mark.parametrize(
    ("filename", "mode"),
    [("bundle.gz", "w:gz"), ("bundle.xz", "w:xz")],
)
def test_detection_reads_only_first_header(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    mode: str,
) -> None:
    """Generic gzip/xz names: detection peeks at one header only."""
    instances = install_counting_reader(monkeypatch)
    calls = forbid_getmembers(monkeypatch)
    source = write_huge_tar(tmp_path / filename, mode)
    assert archiveimport._is_compressed_tar(source, SMALL_LIMITS) is True
    assert calls == []
    # One tar record of decompression, nowhere near the 8 MB member.
    assert max_bytes_read(instances) < 128 * 1024


def test_stage_generic_huge_tar_never_calls_getmembers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    instances = install_counting_reader(monkeypatch)
    calls = forbid_getmembers(monkeypatch)
    source = write_huge_tar(tmp_path / "bundle.gz", "w:gz")
    with stage_import_source(source, limits=SMALL_LIMITS) as staged:
        assert staged.files == ()
        assert staged.issues
        assert staged_bytes(staged) <= SMALL_LIMITS.max_total_bytes
    assert calls == []
    assert max_bytes_read(instances) < 1024 * 1024


def test_huge_member_after_small_one_stops_at_its_header(
    tmp_path: Path,
) -> None:
    source = write_tar(
        tmp_path / "mixed.tar.gz",
        [("good.txt", b"good"), ("zeros.bin", b"\x00" * HUGE_SIZE)],
    )
    with stage_import_source(source, limits=SMALL_LIMITS) as staged:
        assert [item.display_path for item in staged.files] == [
            "mixed.tar.gz!good.txt"
        ]
        assert any("ratio" in issue.reason for issue in staged.issues)
        assert staged_bytes(staged) <= SMALL_LIMITS.max_total_bytes


def test_materialize_huge_tar_raises_without_giant_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    instances = install_counting_reader(monkeypatch)
    calls = forbid_getmembers(monkeypatch)
    source = write_huge_tar(tmp_path / "big.tar.gz", "w:gz")
    provenance = encode_archive_provenance(source, ("zeros.bin",))
    with (
        pytest.raises(ArchiveError),
        materialize_source(provenance, limits=SMALL_LIMITS),
    ):
        pass
    assert calls == []
    assert max_bytes_read(instances) < 1024 * 1024


# --- member count and internal headers ---------------------------------------


def test_tar_member_count_stops_the_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = forbid_getmembers(monkeypatch)
    source = write_tar(
        tmp_path / "many.tar.gz",
        [("a.txt", b"a"), ("b.txt", b"b"), ("c.txt", b"c")],
    )
    limits = ArchiveLimits(max_members=2)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "many.tar.gz!a.txt",
            "many.tar.gz!b.txt",
        ]
        assert any("member count" in issue.reason for issue in staged.issues)
    assert calls == []


def test_pax_header_flood_is_capped_by_the_scan_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tarfile parses pax headers itself; the reader caps even that."""
    instances = install_counting_reader(monkeypatch)
    source = tmp_path / "pax.tar.gz"
    with tarfile.open(source, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 5
        info.pax_headers = {"comment": "x" * (20 * 1024 * 1024)}
        archive.addfile(info, io.BytesIO(b"hello"))
    with stage_import_source(source, limits=SMALL_LIMITS) as staged:
        assert staged.files == ()
        assert any("scan limit" in issue.reason for issue in staged.issues)
    assert max_bytes_read(instances) < 8 * 1024 * 1024


# --- within-limits archives still work ---------------------------------------


@pytest.mark.parametrize(
    ("filename", "mode"),
    [
        ("small.tar.gz", "w:gz"),
        ("small.tgz", "w:gz"),
        ("small.tar.xz", "w:xz"),
        ("small.txz", "w:xz"),
    ],
)
def test_small_compressed_tar_still_stages(
    tmp_path: Path, filename: str, mode: str
) -> None:
    source = write_tar(
        tmp_path / filename, [("voice.syx", b"hello-voice")], mode
    )
    with stage_import_source(source, limits=SMALL_LIMITS) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            f"{filename}!voice.syx"
        ]
        assert staged.files[0].local_path.read_bytes() == b"hello-voice"


def test_single_file_gzip_still_stages_and_bounds(
    tmp_path: Path,
) -> None:
    small = tmp_path / "voice.syx.gz"
    with gzip.open(small, "wb") as handle:
        handle.write(b"hello-voice")
    with stage_import_source(small, limits=SMALL_LIMITS) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "voice.syx.gz!voice.syx"
        ]
        assert staged.files[0].local_path.read_bytes() == b"hello-voice"

    huge = tmp_path / "zeros.bin.gz"
    with gzip.open(huge, "wb") as handle:
        handle.write(b"\x00" * HUGE_SIZE)
    with stage_import_source(huge, limits=SMALL_LIMITS) as staged:
        assert staged.files == ()
        assert staged.issues
        assert staged_bytes(staged) <= SMALL_LIMITS.max_total_bytes
