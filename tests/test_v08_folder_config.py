"""F01 frozen additive configuration contract."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import FrozenInstanceError, fields
from pathlib import Path
from typing import Any

import pytest

from vinsynlib.ingest import ParsedUnit
from vinsynlib.staging import ImportFile
from vinsynlib.ui.folderimport import FolderImport


def parse(files: Sequence[ImportFile]) -> ParsedUnit | None:
    return None


def test_defaults_and_exact_field_surface() -> None:
    options = FolderImport(parse)
    assert options.parse is parse
    assert options.extensions is None
    assert options.recursive is True
    assert options.temp_prefix == "vinsynlib-stage-"
    assert options.parse_errors == (OSError, ValueError)
    none: Any = None
    assert options.group is none
    assert options.skip_file is none
    assert options.after_unit is none
    assert options.on_complete is none
    assert options.start_path is none
    assert options.on_picked is none
    assert {field.name for field in fields(options)} == {
        "parse",
        "extensions",
        "recursive",
        "temp_prefix",
        "group",
        "skip_file",
        "parse_errors",
        "after_unit",
        "on_complete",
        "start_path",
        "on_picked",
    }
    with pytest.raises(FrozenInstanceError):
        options.recursive = False  # type: ignore[misc]


def test_callback_identity_and_suffix_conventions() -> None:
    def callback(*args: Any) -> Any:
        return None

    suffixes = ("SYX", " .sysex ", "", ".tar.gz")
    options = FolderImport(
        parse,
        extensions=suffixes,
        group=callback,
        skip_file=callback,
        after_unit=callback,
        on_complete=callback,
        on_picked=callback,
        recursive=False,
        temp_prefix="custom-",
        start_path=Path("/example"),
        parse_errors=(LookupError,),
    )
    assert options.extensions is suffixes
    assert options.start_path == Path("/example")
    assert options.parse_errors == (LookupError,)
    anything: Any = callback
    assert options.group is anything
    assert options.skip_file is anything
    assert options.after_unit is anything
    assert options.on_complete is anything
    assert options.on_picked is anything


@pytest.mark.parametrize("bad", [None, 42, "parse"])
def test_parse_must_be_callable(bad: Any) -> None:
    with pytest.raises(TypeError, match="callable"):
        FolderImport(bad)


@pytest.mark.parametrize("bad", ["", None, 42])
def test_prefix_is_nonempty_string(bad: Any) -> None:
    with pytest.raises(ValueError, match="temp_prefix"):
        FolderImport(parse, temp_prefix=bad)


def test_approved_policy_and_thread_contract_is_documented() -> None:
    import vinsynlib.ui.folderimport as module

    docs = f"{module.__doc__} {FolderImport.__doc__}".lower()
    for phrase in (
        "three automatic",
        "discard_sound",
        "per_hit",
        "transaction",
        "legacy",
        "four",
        "parse-only",
        "main",
        "cleanup",
        "provenance",
    ):
        assert phrase in docs
