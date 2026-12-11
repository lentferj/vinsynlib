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

"""Per-app binding and the conventional library path."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vinsynlib import favorites, syxdb
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec, SyxLibrary


class PatchCodec(RecordCodec):
    """One four-byte kind: a two-byte name and a two-byte sound payload."""

    kinds = {"patch": KindSpec("patch", 4, help="a small patch")}

    def name(self, record: bytes, kind: str) -> str:
        return record[:2].decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        return Mask((0, 16))


@pytest.fixture
def codec() -> PatchCodec:
    return PatchCodec()


def _data_dir_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep every path here under the test's temporary directory."""

    def data_dir(app_name: str) -> str:
        return str(tmp_path / app_name)

    monkeypatch.setattr(favorites, "data_dir", data_dir)


def test_default_path_joins_the_app_data_dir_and_db_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _data_dir_in(monkeypatch, tmp_path)
    assert syxdb.DB_NAME == "sysex-library.db"
    assert syxdb.default_path("nano") == str(
        tmp_path / "nano" / "sysex-library.db"
    )


def test_bound_exposes_the_app_name_data_dir_and_default_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, codec: PatchCodec
) -> None:
    _data_dir_in(monkeypatch, tmp_path)
    bound = syxdb.bind("nano", codec)
    assert isinstance(bound, syxdb.Bound)
    assert bound.app_name == "nano"
    assert bound.codec is codec
    assert bound.data_dir() == str(tmp_path / "nano")
    assert bound.default_path() == str(tmp_path / "nano" / syxdb.DB_NAME)


def test_bound_store_opens_a_working_store_with_the_codec(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, codec: PatchCodec
) -> None:
    _data_dir_in(monkeypatch, tmp_path)
    bound = syxdb.bind("nano", codec)
    with bound.store() as store:
        assert isinstance(store, SyxLibrary)
        assert store.path == bound.default_path()
        assert store.codec is codec
        record_id = store.insert_record(
            b"AB\x11\x22", kind="patch", name="Warm Pad"
        )
        row = store.get(record_id)
        assert row.record == b"AB\x11\x22"
        assert row.name == "Warm Pad"


def test_bound_store_honours_an_explicit_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, codec: PatchCodec
) -> None:
    _data_dir_in(monkeypatch, tmp_path)
    db = tmp_path / "elsewhere" / "custom.db"
    bound = syxdb.bind("nano", codec)
    with bound.store(str(db)) as store:
        assert store.path == str(db)
        assert db.exists()
    with bound.store(":memory:") as memory:
        assert memory.path == ":memory:"
        assert memory.codec is codec


def test_library_without_a_path_names_the_remedy() -> None:
    with pytest.raises(ValueError) as caught:
        SyxLibrary()
    message = str(caught.value)
    assert "path" in message
    assert "bind(app_name, codec)" in message
    assert "default_path(app_name)" in message
    assert ":memory:" in message


def test_memory_store_needs_no_app_name(
    monkeypatch: pytest.MonkeyPatch, codec: PatchCodec
) -> None:
    def refuse_app_name(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("an in-memory store must not need an app name")

    def refuse_directories(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(":memory: must not create directories")

    monkeypatch.setattr(favorites, "data_dir", refuse_app_name)
    monkeypatch.setattr(os, "makedirs", refuse_directories)
    with SyxLibrary(":memory:", codec=codec) as store:
        record_id = store.insert_record(b"CD\x33\x44", kind="patch")
        assert store.get(record_id).record == b"CD\x33\x44"
