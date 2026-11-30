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

"""Hand-built wires: the .sqs container and the frames it carries."""

from __future__ import annotations

from pathlib import Path

import pytest

from vinsynlib import sysex


def _chunk(chunk_id: bytes, content: bytes) -> bytes:
    """One IFF chunk, with the pad byte a chunk of odd length carries."""
    pad = b"\x00" if len(content) & 1 else b""
    return chunk_id + len(content).to_bytes(4, "big") + content + pad


def _sqs(*bodies: bytes) -> bytes:
    """A minimal LIST / FORM ... BANK file with the given BODY chunks."""
    chunks = b"".join(_chunk(b"BODY", body) for body in bodies)
    bank = b"BANK" + chunks
    form = b"FORM" + len(bank).to_bytes(4, "big") + bank
    listed = b"SQS " + form
    return b"LIST" + len(listed).to_bytes(4, "big") + listed


_FRAME_A = b"\xf0\x42\x01\x02\xf7"
_FRAME_B = b"\xf0\x0f\x03\x04\x05\xf7"


def test_two_adjacent_frames_split_exactly() -> None:
    raw = _FRAME_A + _FRAME_B
    result = sysex.split_frames(raw)
    assert result.frames == [sysex.Frame(_FRAME_A), sysex.Frame(_FRAME_B)]
    assert result.skipped == 0
    assert all(frame.error == "" for frame in result.frames)


def test_junk_between_frames_is_skipped_and_counted() -> None:
    raw = b"\x00\xff\x01" + _FRAME_A + b"\x30\x31\x00" + _FRAME_B + b"\x7f"
    result = sysex.split_frames(raw)
    assert [frame.data for frame in result.frames] == [_FRAME_A, _FRAME_B]
    assert result.skipped == 7


def test_unterminated_frame_is_returned_with_a_verdict() -> None:
    tail = b"\xf0\x42\x09\x0a"
    result = sysex.split_frames(_FRAME_A + tail)
    assert result.frames == [
        sysex.Frame(_FRAME_A),
        sysex.Frame(tail, sysex.UNTERMINATED_FRAME),
    ]
    assert "unterminated" in result.frames[1].error


def test_empty_frame_is_reported_not_dropped() -> None:
    result = sysex.split_frames(b"\xf0\xf7")
    assert result.frames == [sysex.Frame(b"\xf0\xf7", sysex.EMPTY_FRAME)]
    assert result.skipped == 0


def test_empty_input_has_no_frames() -> None:
    assert sysex.split_frames(b"") == sysex.SplitResult([], 0)


def test_frames_rejoined_reproduce_the_stream() -> None:
    stream = _FRAME_A + _FRAME_B + b"\xf0\x06\xf7"
    result = sysex.split_frames(stream)
    assert b"".join(frame.data for frame in result.frames) == stream


def test_a_whole_frame_gets_no_content_verdict() -> None:
    # Structural completeness is all this layer knows; the bytes need not
    # be a message any real instrument would accept.
    frame = sysex.split_frames(b"\xf0\x01\xff\x7f\xf7").frames[0]
    assert frame.error == ""


def test_a_checksum_bad_but_terminated_frame_has_no_error() -> None:
    # The scanner verifies no checksum at all, so ``error`` is structural
    # only: unterminated, empty, or nothing. A frame whose bytes would
    # fail any instrument's checksum comes back whole with the empty
    # error under both disciplines -- the contract a consumer that drops
    # every verdict-carrying frame leans on, because such a wrapper
    # keeps precisely the structurally broken frames and never a merely
    # semantically suspect one.
    frame = b"\xf0\x41\x10\x42\x00\x7f\xf7"  # a checksum byte, summed wrong
    banked = sysex.split_frames(frame)
    resync = sysex.split_frames_resync(frame)
    for result in (banked, resync):
        assert result.frames == [sysex.Frame(frame)]
        assert result.frames[0].error == ""


def test_read_sqs_extracts_the_embedded_stream(tmp_path: Path) -> None:
    stream = _FRAME_A + _FRAME_B
    path = tmp_path / "bank.sqs"
    path.write_bytes(_sqs(stream))
    sqs = sysex.read_sqs(path)
    assert sqs.stream == stream
    assert sqs.native_bodies == 0


def test_native_body_beside_a_sys_ex_body_is_skipped_and_counted() -> None:
    native = b"MQNT\x00\x01\x02\x03"
    sqs = sysex.read_sqs_bytes(_sqs(native, _FRAME_A))
    assert sqs.stream == _FRAME_A
    assert sqs.native_bodies == 1


def test_missing_leading_f0_is_restored_structurally() -> None:
    # MidiQuest has been seen writing a stream without its first F0.
    body = b"\x42\x30\x28\x01\xf7"
    assert sysex.read_sqs_bytes(_sqs(body)).stream == b"\xf0" + body


def test_native_body_alone_raises_sqs_unsupported() -> None:
    with pytest.raises(sysex.SqsUnsupported, match="MidiQuest-native") as info:
        sysex.read_sqs_bytes(_sqs(b"MQNT\x00\x01\x02\x03"))
    assert "cannot decode" in str(info.value)
    assert isinstance(info.value, ValueError)


def test_native_refusal_names_the_empty_body_it_skipped() -> None:
    # An empty BODY is an empty bank, not a native body: a file refused
    # for its native data that also carried one says so, instead of
    # letting the skipped bank vanish from the message.
    with pytest.raises(sysex.SqsUnsupported, match="1 empty body skipped"):
        sysex.read_sqs_bytes(_sqs(b"MQNT\x00\x01\x02\x03", b""))


def test_native_refusal_pluralizes_the_empty_body_count() -> None:
    with pytest.raises(sysex.SqsUnsupported, match="2 empty bodies skipped"):
        sysex.read_sqs_bytes(_sqs(b"MQNT\x00\x01\x02\x03", b"", b""))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "empty .sqs file"),
        (b"JUNK" + b"\x00" * 16, "missing LIST container"),
        # A LIST header too short to hold its type word, let alone a
        # FORM record: too short to be anything, so the size is the
        # honest refusal -- not the old lie about a missing LIST.
        (b"LIST\x00\x00\x00\x64", "too short to be a container"),
        (b"LIST\x00\x00\x00\x64\x00\x00\x00", "too short to be a container"),
        (b"LISTFORM\x00\x00\x00", "too short to be a container"),
        (b"LIST\x00\x00\x00\x64SQS ", "truncated LIST container"),
        (b"LIST\x00\x00\x00\x04SQS ", "no FORM ... BANK records"),
    ],
)
def test_broken_containers_raise_value_error(raw: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        sysex.read_sqs_bytes(raw)


def test_missing_file_propagates_file_not_found_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        sysex.read_sqs(tmp_path / "absent.sqs")


def test_native_error_types_are_in_the_public_api() -> None:
    assert "SqsUnsupported" in sysex.__all__
    assert "split_frames" in sysex.__all__
