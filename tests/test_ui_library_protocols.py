# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Tests for ui/library.py — the capability-declaring adapter seam."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from vinsynlib.ui.library import (
    PREVIEW_FAILED,
    PREVIEW_MISMATCH,
    PREVIEW_REFUSED,
    PREVIEW_REMAP,
    PREVIEW_VERIFIED,
    CaptureItem,
    CaptureSource,
    Previewer,
    PreviewResult,
    Sender,
    SourceBank,
    SourceRow,
)


class CaptureOnly:
    """A minimal read-mostly adapter: capture, and nothing else."""

    def label(self) -> str:
        return "device bank 1"

    def items(self) -> list[CaptureItem]:
        return [CaptureItem(1, "Patch", b"\xf0\x01\xf7", "program")]


class SenderOnly:
    """A write path with no capture or preview surface."""

    def __init__(self) -> None:
        self.sent: list[SourceBank] = []

    def send(self, bank: SourceBank) -> None:
        self.sent.append(bank)


class PreviewOnly:
    """An adapter that can only inspect a record."""

    def preview(
        self, record: bytes, kind: str, *, play: bool = False
    ) -> PreviewResult:
        return PreviewResult(PREVIEW_VERIFIED, detail=f"{kind}:{len(record)}")


class FullAdapter(CaptureOnly, SenderOnly, PreviewOnly):
    """All three capabilities, inherited structurally from the fakes."""

    def __init__(self) -> None:
        CaptureOnly.__init__(self)
        SenderOnly.__init__(self)


def _capture(source: CaptureSource) -> tuple[str, list[SourceRow]]:
    """A consumer typed against the capture capability alone."""
    rows = [
        SourceRow(item.name, item.record, item.kind, slot=item.slot)
        for item in source.items()
    ]
    return source.label(), rows


def test_source_row_defaults() -> None:
    row = SourceRow(name="Patch", record=b"\xf0\xf7", kind="program")
    assert row.name == "Patch"
    assert row.record == b"\xf0\xf7"
    assert row.kind == "program"
    assert row.slot is None
    assert row.favourite is False
    assert row.rating == 0


def test_source_row_annotations_are_explicit() -> None:
    row = SourceRow("Patch", b"\xf0\xf7", "program", 7, True, 4)
    assert row.slot == 7
    assert row.favourite is True
    assert row.rating == 4


def test_source_row_carries_tags_and_note() -> None:
    row = SourceRow("Patch", b"\xf0\xf7", "program", tags="warm", note="held")
    assert row.tags == "warm"
    assert row.note == "held"


def test_source_row_carries_the_file_path() -> None:
    row = SourceRow(
        "Patch",
        b"\xf0\xf7",
        "program",
        source_kind="syx",
        source_label="invented.syx",
        source_path="banks/invented.syx",
    )
    assert row.source_kind == "syx"
    assert row.source_label == "invented.syx"
    assert row.source_path == "banks/invented.syx"


def test_capture_item_defaults_are_unannotated() -> None:
    item = CaptureItem(3, "Patch", b"\xf0\x01\xf7", "program")
    assert item.slot == 3
    assert item.name == "Patch"
    assert item.record == b"\xf0\x01\xf7"
    assert item.kind == "program"
    assert item.favourite is False
    assert item.rating == 0
    assert item.tags == ""
    assert item.note == ""


def test_capture_item_carries_the_slot_annotations() -> None:
    item = CaptureItem(
        5,
        "Patch",
        b"\xf0\x01\xf7",
        "program",
        favourite=True,
        rating=2,
        tags="warm",
        note="held",
    )
    assert item.favourite is True
    assert item.rating == 2
    assert item.tags == "warm"
    assert item.note == "held"


def test_capture_item_may_name_the_bank_it_came_from() -> None:
    # A two-bank sweep is one ``c`` press but not one label: an item that
    # names its own keeps it, and an item that names none keeps the
    # sweep's. Both spellings are the same row otherwise.
    unnamed = CaptureItem(1, "Patch", b"\xf0\x01\xf7", "program")
    assert unnamed.source_label == ""
    named = CaptureItem(
        2, "Patch", b"\xf0\x01\xf7", "program", source_label="device A"
    )
    assert named.source_label == "device A"


@pytest.mark.parametrize(
    ("instance", "field"),
    [(CaptureItem(1, "P", b"\xf0\xf7", "patch"), "name")],
)
def test_capture_item_is_frozen(instance: CaptureItem, field: str) -> None:
    with pytest.raises(FrozenInstanceError):
        setattr(instance, field, "changed")


def test_source_bank_defaults() -> None:
    bank = SourceBank(label="library selection")
    assert bank.label == "library selection"
    assert bank.rows == ()
    assert bank.library_selection is False


def test_source_bank_carries_rows_and_flag() -> None:
    row = SourceRow("Patch", b"\xf0\xf7", "program")
    bank = SourceBank("library selection", (row,), True)
    assert bank.rows == (row,)
    assert bank.library_selection is True


def test_preview_result_defaults() -> None:
    result = PreviewResult(PREVIEW_VERIFIED)
    assert result.outcome == PREVIEW_VERIFIED
    assert result.detail == ""
    assert result.played is False


def test_preview_result_can_name_a_refusal_and_an_audition() -> None:
    result = PreviewResult(PREVIEW_REFUSED, "press w to arm writes", True)
    assert result.outcome == PREVIEW_REFUSED
    assert result.detail == "press w to arm writes"
    assert result.played is True


@pytest.mark.parametrize(
    ("instance", "field"),
    [
        (SourceRow("Patch", b"\xf0\xf7", "program"), "name"),
        (SourceBank("library selection"), "label"),
        (PreviewResult(PREVIEW_VERIFIED), "outcome"),
    ],
)
def test_handoff_dataclasses_are_frozen(instance: object, field: str) -> None:
    with pytest.raises(FrozenInstanceError):
        setattr(instance, field, "changed")


def test_outcome_constants() -> None:
    assert PREVIEW_VERIFIED == "verified"
    assert PREVIEW_REMAP == "remap"
    assert PREVIEW_MISMATCH == "mismatch"
    assert PREVIEW_REFUSED == "refused"
    assert PREVIEW_FAILED == "failed"
    assert (
        len(
            {
                PREVIEW_VERIFIED,
                PREVIEW_REMAP,
                PREVIEW_MISMATCH,
                PREVIEW_REFUSED,
                PREVIEW_FAILED,
            }
        )
        == 5
    )


def test_capture_only_consumer_declares_one_capability() -> None:
    source = CaptureOnly()
    assert isinstance(source, CaptureSource)
    assert not isinstance(source, Sender)
    assert not isinstance(source, Previewer)
    label, rows = _capture(source)
    assert label == "device bank 1"
    assert rows == [SourceRow("Patch", b"\xf0\x01\xf7", "program", slot=1)]


def test_sender_only_declares_the_write_capability() -> None:
    sender = SenderOnly()
    assert isinstance(sender, Sender)
    assert not isinstance(sender, CaptureSource)
    assert not isinstance(sender, Previewer)
    bank = SourceBank("library selection")
    sender.send(bank)
    assert sender.sent == [bank]


def test_preview_only_declares_the_preview_capability() -> None:
    previewer = PreviewOnly()
    assert isinstance(previewer, Previewer)
    assert not isinstance(previewer, CaptureSource)
    assert not isinstance(previewer, Sender)
    result = previewer.preview(b"\xf0\xf7", "program")
    assert result.outcome == PREVIEW_VERIFIED
    assert result.detail == "program:2"


def test_full_adapter_satisfies_all_three_protocols() -> None:
    adapter = FullAdapter()
    assert isinstance(adapter, CaptureSource)
    assert isinstance(adapter, Sender)
    assert isinstance(adapter, Previewer)


def test_unrelated_object_declares_no_capability() -> None:
    plain = object()
    assert not isinstance(plain, CaptureSource)
    assert not isinstance(plain, Sender)
    assert not isinstance(plain, Previewer)
