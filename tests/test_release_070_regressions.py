"""Regressions for archive provenance and concurrent library operations."""

from __future__ import annotations

import threading
import warnings
import zipfile
from pathlib import Path

from vinsynlib import staging, syxdb


class Codec(syxdb.RecordCodec):
    kinds = {"voice": syxdb.KindSpec("voice", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return "voice"

    def sound_mask(self, kind: str) -> syxdb.Mask:
        return syxdb.Mask()


def test_rejected_duplicate_keeps_its_archive_identity(tmp_path: Path) -> None:
    archive_path = tmp_path / "voices.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(
            archive_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.writestr("voice.syx", b"\0" * 2_000_000)
            archive.writestr("voice.syx", b"GOOD")
    with staging.stage_import_source(archive_path) as staged:
        (item,) = staged.files
        assert item.local_path.read_bytes() == b"GOOD"
        provenance = item.provenance
    with staging.materialize_source(provenance) as path:
        assert path.read_bytes() == b"GOOD"


def test_reindex_serializes_reads_and_writes(monkeypatch: object) -> None:
    with syxdb.SyxLibrary(":memory:", codec=Codec()) as library:
        record_id = library.insert_record(b"AAAA", kind="voice")
        started = threading.Event()
        finished = threading.Event()
        original = library._db.execute

        def execute(sql: str, parameters: object = ()) -> syxdb._Result:
            result = original(sql, parameters)  # type: ignore[arg-type]
            if sql == "SELECT id, kind, record FROM records ORDER BY id":
                started.set()
                assert not finished.wait(0.1)
            return result

        def write() -> None:
            assert started.wait(5)
            library.set_record(record_id, b"BBBB")
            finished.set()

        thread = threading.Thread(target=write)
        thread.start()
        monkeypatch.setattr(library._db, "execute", execute)  # type: ignore[attr-defined]
        library.reindex()
        thread.join(5)
        assert finished.is_set()
        row = library.get(record_id)
        assert row.full_digest == syxdb.full_digest(row.record)


def test_clear_blocks_writes_until_after_delete(
    tmp_path: Path, monkeypatch: object
) -> None:
    path = str(tmp_path / "live.db")
    with (
        syxdb.SyxLibrary(path, codec=Codec()) as library,
        syxdb.SyxLibrary(path, codec=Codec()) as writer,
    ):
        library.insert_record(b"AAAA", kind="voice")
        started = threading.Event()
        finished = threading.Event()
        original = syxdb._verify_library_copy

        def verify(
            destination: Path, store: syxdb.SyxLibrary, live: int
        ) -> None:
            original(destination, store, live)
            started.set()
            assert not finished.wait(0.1)

        def write() -> None:
            assert started.wait(5)
            writer.insert_record(b"BBBB", kind="voice")
            finished.set()

        thread = threading.Thread(target=write)
        thread.start()
        monkeypatch.setattr(syxdb, "_verify_library_copy", verify)  # type: ignore[attr-defined]
        report = syxdb.clear_library(library, backup_dir=tmp_path / "backup")
        thread.join(5)
        assert finished.is_set()
        assert report.records == 1
        assert [row.record for row in library.list_records()] == [b"BBBB"]
        with syxdb.SyxLibrary(str(tmp_path / "backup" / "live.db")) as copy:
            assert [row.record for row in copy.list_records()] == [b"AAAA"]
