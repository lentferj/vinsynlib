# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# Ported from tg500ed (tests/test_archiveimport.py),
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

"""Tests for safe archive staging and provenance materialisation."""

from __future__ import annotations

import gzip
import io
import lzma
import stat
import tarfile
import zipfile
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from vinsynlib import staging

ArchiveError = staging.ArchiveError
ArchiveLimits = staging.ArchiveLimits
decode_archive_provenance = staging.decode_archive_provenance
encode_archive_provenance = staging.encode_archive_provenance
is_archive_path = staging.is_archive_path
materialize_source = staging.materialize_source
stage_import_source = staging.stage_import_source


def write_zip(
    path: Path, members: dict[str, bytes], *, compression: int | None = None
) -> Path:
    method = compression if compression is not None else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w", compression=method) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def tar_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def write_tar(path: Path, members: dict[str, bytes], mode: str = "w") -> Path:
    with tarfile.open(path, mode) as archive:  # type: ignore[call-overload]
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def write_single(path: Path, data: bytes, kind: str) -> Path:
    opener = gzip.open if kind == "gzip" else lzma.open
    with opener(path, "wb") as handle:
        handle.write(data)
    return path


def stage(source: Path, **kwargs: object) -> tuple[list[str], list[bytes]]:
    """Stage inside the context, returning (displays, contents)."""
    with stage_import_source(source, **kwargs) as staged:  # type: ignore[arg-type]
        displays = [item.display_path for item in staged.files]
        contents = [item.local_path.read_bytes() for item in staged.files]
    return displays, contents


# --- limits and plain files --------------------------------------------------


def test_default_limits() -> None:
    limits = ArchiveLimits()
    assert limits.max_depth == 4
    assert limits.max_members == 2000
    assert limits.max_total_bytes == 512 * 1024 * 1024
    assert limits.max_member_bytes == 128 * 1024 * 1024
    assert limits.max_ratio == 1000.0
    with pytest.raises(FrozenInstanceError):
        limits.max_depth = 1  # type: ignore[misc]


def test_plain_file_yields_itself(tmp_path: Path) -> None:
    source = tmp_path / "voice.syx"
    source.write_bytes(b"\xf0hello")
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert staged.root is None
        assert len(staged.files) == 1
        item = staged.files[0]
        assert item.provenance == str(source)
        assert item.display_path == "voice.syx"
        assert item.local_path == source
    assert source.exists()


def test_plain_malformed_content_is_still_a_candidate(tmp_path: Path) -> None:
    source = tmp_path / "junk.syx"
    source.write_bytes(b"not a dump at all")
    with stage_import_source(source) as staged:
        assert [item.local_path for item in staged.files] == [source]
        assert staged.issues == ()


def test_missing_source_is_an_issue_not_a_crash(tmp_path: Path) -> None:
    with stage_import_source(tmp_path / "absent.bin") as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        assert "does not exist" in staged.issues[0].reason


# --- directory walking -------------------------------------------------------


def make_tree(root: Path) -> None:
    (root / "z.txt").write_bytes(b"z")
    (root / "a.txt").write_bytes(b"a")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_bytes(b"sb")
    (root / "sub" / "a.txt").write_bytes(b"sa")
    (root / "mid").mkdir()
    (root / "mid" / "c.txt").write_bytes(b"mc")


def test_directory_walk_is_recursive_and_sorted(tmp_path: Path) -> None:
    make_tree(tmp_path)
    with stage_import_source(tmp_path) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "a.txt",
            "mid/c.txt",
            "sub/a.txt",
            "sub/b.txt",
            "z.txt",
        ]
        assert [item.provenance for item in staged.files] == [
            str(tmp_path / "a.txt"),
            str(tmp_path / "mid" / "c.txt"),
            str(tmp_path / "sub" / "a.txt"),
            str(tmp_path / "sub" / "b.txt"),
            str(tmp_path / "z.txt"),
        ]


def test_recursive_false_scans_only_immediate_children(tmp_path: Path) -> None:
    make_tree(tmp_path)
    write_zip(tmp_path / "pack.zip", {"inner.txt": b"in"})
    write_zip(tmp_path / "sub" / "deep.zip", {"deep.txt": b"deep"})
    with stage_import_source(tmp_path, recursive=False) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "a.txt",
            "pack.zip!inner.txt",
            "z.txt",
        ]


def test_directory_symlinks_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    root = tmp_path / "root"
    root.mkdir()
    (root / "real.txt").write_bytes(b"real")
    (root / "linked").symlink_to(outside, target_is_directory=True)
    with stage_import_source(root) as staged:
        assert [item.display_path for item in staged.files] == ["real.txt"]
        # vinsynlib reports the skipped link (agreed walk rule); tg500ed
        # skipped it silently.
        assert [(i.path, i.reason) for i in staged.issues] == [
            ("linked", "symlinked directory not followed")
        ]


# --- each archive flavour ----------------------------------------------------


def test_zip_members(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        {"Disk1/voice.syx": b"voice", "Samples/kick.wav": b"kick"},
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert staged.root is not None and staged.root.exists()
        assert [item.display_path for item in staged.files] == [
            "pack.zip!Disk1/voice.syx",
            "pack.zip!Samples/kick.wav",
        ]
        assert staged.files[0].local_path.read_bytes() == b"voice"
        archive, chain = decode_archive_provenance(
            staged.files[0].provenance
        ) or (None, ())
        assert archive == source
        assert chain == ("Disk1/voice.syx",)


@pytest.mark.parametrize(
    ("filename", "mode"),
    [
        ("pack.tar", "w"),
        ("pack.tar.gz", "w:gz"),
        ("pack.tar.xz", "w:xz"),
        ("pack.tgz", "w:gz"),
        ("pack.txz", "w:xz"),
    ],
)
def test_tar_family_members(tmp_path: Path, filename: str, mode: str) -> None:
    source = write_tar(
        tmp_path / filename,
        {"Disk1/voice.syx": b"voice", "note.txt": b"note"},
        mode,
    )
    displays, contents = stage(source)
    assert displays == [
        f"{filename}!Disk1/voice.syx",
        f"{filename}!note.txt",
    ]
    assert contents == [b"voice", b"note"]


@pytest.mark.parametrize(
    ("filename", "kind"),
    [("voice.syx.gz", "gzip"), ("voice.syx.xz", "xz")],
)
def test_single_file_compression(
    tmp_path: Path, filename: str, kind: str
) -> None:
    source = write_single(tmp_path / filename, b"the-dump", kind)
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert len(staged.files) == 1
        item = staged.files[0]
        assert item.display_path == f"{filename}!voice.syx"
        assert item.local_path.read_bytes() == b"the-dump"
        archive, chain = decode_archive_provenance(item.provenance) or (
            None,
            (),
        )
        assert archive == source
        assert chain == ("voice.syx",)


@pytest.mark.parametrize("kind", ["gzip", "xz"])
def test_generic_compressed_tar_unpacks_as_tar(
    tmp_path: Path, kind: str
) -> None:
    inner = tar_bytes({"Disk1/a.syx": b"aaa", "Samples/b.wav": b"bbb"})
    source = write_single(tmp_path / f"bundle.{kind}", inner, kind)
    displays, contents = stage(source)
    assert displays == [
        f"bundle.{kind}!Disk1/a.syx",
        f"bundle.{kind}!Samples/b.wav",
    ]
    assert contents == [b"aaa", b"bbb"]


def test_archive_detected_by_magic_not_only_suffix(tmp_path: Path) -> None:
    source = write_zip(tmp_path / "pack.bin", {"a.txt": b"a"})
    displays, contents = stage(source)
    assert displays == ["pack.bin!a.txt"]
    assert contents == [b"a"]


def test_nested_archive_members(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as inner:
        inner.writestr("Disk1/leaf.syx", b"leaf")
        inner.writestr("Samples/x.wav", b"x")
    source = write_zip(
        tmp_path / "outer.zip",
        {"inner.zip": buffer.getvalue(), "top.txt": b"top"},
    )
    with stage_import_source(source) as staged:
        assert staged.issues == ()
        assert [item.display_path for item in staged.files] == [
            "outer.zip!inner.zip!Disk1/leaf.syx",
            "outer.zip!inner.zip!Samples/x.wav",
            "outer.zip!top.txt",
        ]
        provenance = staged.files[0].provenance
    archive, chain = decode_archive_provenance(provenance) or (None, ())
    assert archive == source
    assert chain == ("inner.zip", "Disk1/leaf.syx")


def test_cleanup_after_context(tmp_path: Path) -> None:
    source = write_zip(tmp_path / "pack.zip", {"a.txt": b"a"})
    with stage_import_source(source) as staged:
        root = staged.root
        local = staged.files[0].local_path
        assert root is not None and root.exists()
        assert local.exists()
    assert root is not None and not root.exists()
    assert not local.exists()
    assert source.exists()


# --- provenance encode/decode and materialisation ----------------------------


def test_provenance_roundtrip_and_classification(tmp_path: Path) -> None:
    archive = tmp_path / "sp ace" / "ünïcode.zip"
    archive.parent.mkdir()
    members = ("Disk 1/a.syx", "Samples/b.wav")
    text = encode_archive_provenance(archive, members)
    assert text.startswith("archive-v1:")
    assert "ünïcode" in text  # ensure_ascii=False keeps the name readable
    assert decode_archive_provenance(text) == (archive, members)
    assert is_archive_path(text)
    assert is_archive_path(archive)
    assert is_archive_path("bundle.tar.gz")
    assert not is_archive_path(tmp_path / "plain.syx")
    assert decode_archive_provenance(str(tmp_path / "plain.syx")) is None
    assert decode_archive_provenance("archive-v1:not-json") is None
    assert not is_archive_path("archive-v1:not-json")


def test_materialize_plain_provenance(tmp_path: Path) -> None:
    source = tmp_path / "a.syx"
    source.write_bytes(b"data")
    with materialize_source(str(source)) as path:
        assert path == source
        assert path.read_bytes() == b"data"
    assert source.exists()
    with (
        pytest.raises(ArchiveError),
        materialize_source(str(tmp_path / "missing.syx")),
    ):
        pass
    with (
        pytest.raises(ArchiveError),
        materialize_source("archive-v1:not-json"),
    ):
        pass


def test_materialize_roundtrip_preserves_sibling_layout(
    tmp_path: Path,
) -> None:
    source = write_zip(
        tmp_path / "pack.zip",
        {
            "Disk1/voice.g01": b"voice",
            "Disk2/wave.g01": b"wave",
            "Samples/kick.wav": b"kick",
        },
    )
    with stage_import_source(source) as staged:
        provenance = staged.files[0].provenance
    with materialize_source(provenance) as path:
        assert path.read_bytes() == b"voice"
        extracted_root = path.parent.parent
        assert (extracted_root / "Disk2" / "wave.g01").read_bytes() == b"wave"
        assert (
            extracted_root / "Samples" / "kick.wav"
        ).read_bytes() == b"kick"
        materialized = path
    assert not materialized.exists()


def test_materialize_nested_roundtrip_with_siblings(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as inner:
        inner.writestr("Disk1/voice.g01", b"voice")
        inner.writestr("Disk2/wave.g01", b"wave")
        inner.writestr("Samples/kick.wav", b"kick")
    source = write_zip(
        tmp_path / "outer.zip", {"inner.zip": buffer.getvalue()}
    )
    with stage_import_source(source) as staged:
        provenances = {
            item.display_path: item.provenance for item in staged.files
        }
    provenance = provenances["outer.zip!inner.zip!Disk1/voice.g01"]
    with materialize_source(provenance) as path:
        assert path.read_bytes() == b"voice"
        base = path.parent.parent
        assert (base / "Disk2" / "wave.g01").read_bytes() == b"wave"
        assert (base / "Samples" / "kick.wav").read_bytes() == b"kick"


def test_materialize_single_and_tar_gz(tmp_path: Path) -> None:
    gz_source = write_single(tmp_path / "voice.syx.gz", b"dump", "gzip")
    tar_source = write_tar(
        tmp_path / "pack.tar.gz", {"Samples/a.wav": b"wav"}, "w:gz"
    )
    with stage_import_source(gz_source) as staged:
        gz_provenance = staged.files[0].provenance
    with stage_import_source(tar_source) as staged:
        tar_provenance = staged.files[0].provenance
    with materialize_source(gz_provenance) as path:
        assert path.name == "voice.syx"
        assert path.read_bytes() == b"dump"
    with materialize_source(tar_provenance) as path:
        assert path.read_bytes() == b"wav"


def test_materialize_ignores_unsafe_siblings_like_staging(
    tmp_path: Path,
) -> None:
    source = write_zip(
        tmp_path / "mixed.zip",
        {
            "../evil.txt": b"evil",
            "zeros.bin": b"\x00" * 10000,
            "Disk1/voice.syx": b"voice",
        },
    )
    limits = ArchiveLimits(max_ratio=10.0)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "mixed.zip!Disk1/voice.syx"
        ]
        provenance = staged.files[0].provenance
    with materialize_source(provenance, limits=limits) as path:
        assert path.read_bytes() == b"voice"


def test_materialize_missing_unsafe_and_corrupt(tmp_path: Path) -> None:
    source = write_zip(tmp_path / "pack.zip", {"a.txt": b"a"})
    missing = encode_archive_provenance(tmp_path / "absent.zip", ("a.txt",))
    unsafe = encode_archive_provenance(source, ("../evil.txt",))
    absent_member = encode_archive_provenance(source, ("nope.txt",))
    corrupt = tmp_path / "bad.zip"
    corrupt.write_bytes(b"not a zip")
    corrupt_prov = encode_archive_provenance(corrupt, ("a.txt",))
    for provenance in (missing, unsafe, absent_member, corrupt_prov):
        with pytest.raises(ArchiveError), materialize_source(provenance):
            pass


# --- unsafe members ----------------------------------------------------------


def test_zip_traversal_and_absolute_members_rejected(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "evil.zip",
        {
            "../evil.txt": b"evil",
            "a/../../evil2.txt": b"evil2",
            "/abs.txt": b"abs",
            "good.txt": b"good",
        },
    )
    with stage_import_source(source) as staged:
        assert [item.display_path for item in staged.files] == [
            "evil.zip!good.txt"
        ]
        assert staged.files[0].local_path.read_bytes() == b"good"
        reasons = " ".join(issue.reason for issue in staged.issues)
        assert "traverses outside" in reasons
        assert "absolute" in reasons
        assert staged.root is not None
        extracted_names = {
            path.name for path in staged.root.rglob("*") if path.is_file()
        }
        assert extracted_names == {"good.txt"}
    assert not (tmp_path.parent / "evil.txt").exists()


def test_tar_traversal_and_absolute_members_rejected(tmp_path: Path) -> None:
    source = write_tar(
        tmp_path / "evil.tar",
        {"../evil.txt": b"evil", "/abs.txt": b"abs", "good.txt": b"good"},
    )
    displays, contents = stage(source)
    assert displays == ["evil.tar!good.txt"]
    assert contents == [b"good"]


def test_zip_symlink_and_special_members_rejected(tmp_path: Path) -> None:
    source = tmp_path / "links.zip"
    with zipfile.ZipFile(source, "w") as archive:
        link = zipfile.ZipInfo("link.txt")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, b"target")
        fifo = zipfile.ZipInfo("fifo")
        fifo.create_system = 3
        fifo.external_attr = (stat.S_IFIFO | 0o644) << 16
        archive.writestr(fifo, b"")
        archive.writestr("good.txt", b"good")
    with stage_import_source(source) as staged:
        assert [item.display_path for item in staged.files] == [
            "links.zip!good.txt"
        ]
        reasons = " ".join(issue.reason for issue in staged.issues)
        assert "symlink" in reasons
        assert "special" in reasons


def test_tar_link_and_special_members_rejected(tmp_path: Path) -> None:
    source = tmp_path / "links.tar"
    with tarfile.open(source, "w") as archive:
        symlink = tarfile.TarInfo("sym.txt")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "good.txt"
        archive.addfile(symlink)
        hardlink = tarfile.TarInfo("hard.txt")
        hardlink.type = tarfile.LNKTYPE
        hardlink.linkname = "good.txt"
        archive.addfile(hardlink)
        fifo = tarfile.TarInfo("pipe")
        fifo.type = tarfile.FIFOTYPE
        archive.addfile(fifo)
        data = b"good"
        good = tarfile.TarInfo("good.txt")
        good.size = len(data)
        archive.addfile(good, io.BytesIO(data))
    with stage_import_source(source) as staged:
        assert [item.display_path for item in staged.files] == [
            "links.tar!good.txt"
        ]
        reasons = " ".join(issue.reason for issue in staged.issues)
        assert "link" in reasons
        assert "special" in reasons
        assert staged.issues and all(
            not issue.unsupported_archive for issue in staged.issues
        )


# --- limits ------------------------------------------------------------------


def test_depth_limit_keeps_archive_as_plain_candidate(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as inner:
        inner.writestr("leaf.txt", b"leaf")
    source = write_zip(
        tmp_path / "outer.zip", {"inner.zip": buffer.getvalue()}
    )
    limits = ArchiveLimits(max_depth=1)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "outer.zip!inner.zip"
        ]
        assert staged.files[0].local_path.read_bytes() == buffer.getvalue()
        assert any("depth" in issue.reason for issue in staged.issues)
    displays, _ = stage(source)
    assert displays == ["outer.zip!inner.zip!leaf.txt"]
    with (
        pytest.raises(ArchiveError),
        materialize_source(
            encode_archive_provenance(source, ("inner.zip", "leaf.txt")),
            limits=limits,
        ),
    ):
        pass


def test_member_count_limit(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "many.zip", {"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"}
    )
    limits = ArchiveLimits(max_members=2)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "many.zip!a.txt",
            "many.zip!b.txt",
        ]
        assert any("member count" in issue.reason for issue in staged.issues)


def test_member_bytes_limit(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "sizes.zip",
        {"big.bin": b"0123456789", "small.bin": b"abc"},
    )
    limits = ArchiveLimits(max_member_bytes=5)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "sizes.zip!small.bin"
        ]
        assert any("member" in issue.reason for issue in staged.issues)


def test_total_bytes_limit(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "sizes.zip", {"a.bin": b"aaaa", "b.bin": b"bbbb"}
    )
    limits = ArchiveLimits(max_total_bytes=5)
    with stage_import_source(source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "sizes.zip!a.bin"
        ]
        assert any("total" in issue.reason for issue in staged.issues)


def test_ratio_limit_zip_and_tar_gz(tmp_path: Path) -> None:
    limits = ArchiveLimits(max_ratio=10.0)
    zip_source = write_zip(
        tmp_path / "bomb.zip",
        {"zeros.bin": b"\x00" * 10000, "note.txt": b"note"},
    )
    write_tar(tmp_path / "bomb.tar.gz", {"zeros.bin": b"\x00" * 10000}, "w:gz")
    with stage_import_source(zip_source, limits=limits) as staged:
        assert [item.display_path for item in staged.files] == [
            "bomb.zip!note.txt"
        ]
        assert any("ratio" in issue.reason for issue in staged.issues)
    with stage_import_source(
        tmp_path / "bomb.tar.gz", limits=limits
    ) as staged:
        assert staged.files == ()
        assert any("ratio" in issue.reason for issue in staged.issues)


def test_ratio_limit_single_gzip(tmp_path: Path) -> None:
    source = write_single(tmp_path / "zeros.bin.gz", b"\x00" * 10000, "gzip")
    limits = ArchiveLimits(max_ratio=10.0)
    with stage_import_source(source, limits=limits) as staged:
        assert staged.files == ()
        assert any("ratio" in issue.reason for issue in staged.issues)


# --- corrupt, encrypted and RAR ----------------------------------------------


@pytest.mark.parametrize(
    "filename", ["bad.zip", "bad.tar", "bad.tar.gz", "bad.gz", "bad.xz"]
)
def test_corrupt_archives_are_issues_not_crashes(
    tmp_path: Path, filename: str
) -> None:
    source = tmp_path / filename
    payload = b"\x1f\x8b garbage" if filename.endswith(".gz") else b"garbage"
    source.write_bytes(payload)
    with stage_import_source(source) as staged:
        assert staged.files == ()
        assert len(staged.issues) == 1
        assert not staged.issues[0].unsupported_archive


def mark_zip_encrypted(path: Path) -> None:
    """Flip the encryption flag bit in local and central headers."""
    data = bytearray(path.read_bytes())
    index = 0
    while index < len(data):
        if data[index : index + 2] == b"PK" and index + 3 < len(data):
            kind = data[index + 2 : index + 4]
            if kind == b"\x03\x04":
                data[index + 6] |= 0x01
            elif kind == b"\x01\x02":
                data[index + 8] |= 0x01
        index += 1
    path.write_bytes(bytes(data))


def test_encrypted_zip_members_are_issues(tmp_path: Path) -> None:
    source = write_zip(tmp_path / "locked.zip", {"secret.txt": b"s3cret"})
    mark_zip_encrypted(source)
    with stage_import_source(source) as staged:
        assert staged.files == ()
        assert any("encrypted" in issue.reason for issue in staged.issues)


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("archive.rar", b"Rar!\x1a\x07\x01\x00 not really rar"),
        ("archive.bin", b"Rar!\x1a\x07\x00 payload"),
        ("archive.RAR", b"junk with a rar suffix"),
    ],
)
def test_rar_is_unsupported_and_scan_continues(
    tmp_path: Path, filename: str, payload: bytes
) -> None:
    (tmp_path / filename).write_bytes(payload)
    (tmp_path / "good.txt").write_bytes(b"good")
    with stage_import_source(tmp_path) as staged:
        assert [item.display_path for item in staged.files] == ["good.txt"]
        rar_issues = [i for i in staged.issues if i.unsupported_archive]
        assert len(rar_issues) == 1
        assert filename in rar_issues[0].path
        assert "RAR" in rar_issues[0].reason


def test_rar_inside_zip_is_not_extracted(tmp_path: Path) -> None:
    source = write_zip(
        tmp_path / "outer.zip",
        {"inner.rar": b"Rar!\x1a\x07\x00 payload", "good.txt": b"good"},
    )
    with stage_import_source(source) as staged:
        assert [item.display_path for item in staged.files] == [
            "outer.zip!good.txt"
        ]
        assert any(i.unsupported_archive for i in staged.issues)
