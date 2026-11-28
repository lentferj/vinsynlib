# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors
#
# This file is part of vinsynlib.
#
# The container walk follows kws/soundquest.py (kwsed contributors) and the
# frame discipline follows emu/dumps.py (emorphed contributors), both
# GPL-2.0-or-later:
#   Copyright (C) 2026  kwsed contributors
#   Copyright (C) 2026  emorphed contributors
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

"""The container half of reading MidiQuest/SoundQuest ``.sqs`` files.

p2ked's TODO 36 and kwsed's TODO 22 ask for the same thing: decode a MidiQuest
file once, for the whole family, instead of once per instrument. The part
they agree on is the container -- an IFF ``LIST`` of ``FORM ... BANK``
records whose ``BODY`` chunks may carry a SysEx stream -- and the splitting
of that stream into ``F0``…``F7`` messages. The part they cannot agree on is
what a message *means*: a Korg patch, an Ensoniq nibble-packed sound and an
E-mu preset share no layout, no length and no checksum. So this module stops
at the frame boundary and hands the bytes back.

**Only structure is judged here.** A frame with an ``F7`` is whole; one
without is truncated; ``F0 F7`` is empty. Whether the bytes inside are a
valid message for a particular unit is a question for that unit's codec.
That is why there are no manufacturer IDs, model IDs or checksum tables in
this module, and why a bad frame is returned with a verdict rather than
dropped: the only integrity check a caller might be able to make must not
be lost before it sees the bytes.

**Native bodies are refused, not guessed at.** A ``.sqs`` body may hold
MidiQuest's own record layout instead of SysEx; kwsed declines those because
reinterpreting them as an instrument's messages would silently produce
wrong sounds. A file with no extractable stream raises
:class:`SqsUnsupported`; a native body sitting *beside* a SysEx body is
merely skipped and counted.
"""

from __future__ import annotations

from dataclasses import dataclass
from os import PathLike

__all__ = [
    "EMPTY_FRAME",
    "UNTERMINATED_FRAME",
    "Frame",
    "SplitResult",
    "SqsFile",
    "SqsUnsupported",
    "read_sqs",
    "read_sqs_bytes",
    "split_frames",
]

#: Structural verdicts carried on :class:`Frame`, never raised at the caller.
UNTERMINATED_FRAME = "unterminated frame: F0 with no following F7"
EMPTY_FRAME = "empty frame: F0 F7 with no payload"

_LIST_HEADER = 8  # "LIST" plus its four-byte size
_FORM_HEADER = 12  # "FORM", size and type, before the first chunk
_CHUNK_HEADER = 8  # four-byte chunk id plus its four-byte size
_LIST_TYPE_SIZE = 4
_DATA_BYTE_LIMIT = 0x80  # SysEx payload bytes are seven-bit
_PRINTABLE_LOW = 32  # an IFF chunk id is four printable ASCII bytes
_PRINTABLE_HIGH = 127


class SqsUnsupported(ValueError):
    """A ``.sqs`` file with no stream this family can hand to a codec.

    Raised when every ``BODY`` is MidiQuest-native data. That data has a
    layout of MidiQuest's own; treating it as an instrument's SysEx would
    manufacture sounds that were never in the file, so the file is refused
    instead.
    """


@dataclass(frozen=True)
class SqsFile:
    """The SysEx stream a ``.sqs`` file carried, in file order.

    ``native_bodies`` counts bodies skipped for lacking a stream. They are
    counted rather than silently discarded, the same way emorphed counts
    foreign messages: a caller reporting what a file held should be able to
    say that something was left on the table.
    """

    stream: bytes
    native_bodies: int = 0


@dataclass(frozen=True)
class Frame:
    """One ``F0``…``F7`` message, or the remains of one.

    ``error`` is empty for a structurally complete frame. It is set when a
    frame cannot exist at all -- truncated or empty -- and the frame is
    still returned so the caller can see the bytes. No verdict about the
    message's content belongs here.
    """

    data: bytes
    error: str = ""


@dataclass(frozen=True)
class SplitResult:
    """The frames in a byte stream and the non-SysEx bytes between them."""

    frames: list[Frame]
    skipped: int


def split_frames(data: bytes) -> SplitResult:
    """Cut a byte stream at frame boundaries, counting everything else.

    Bytes before the first ``F0``, between messages and after the last
    ``F7`` are skipped and counted. A trailing ``F0`` with no ``F7`` is
    reported as a truncated frame, not discarded: the messages before it
    are still good, and the tail is the evidence of a cut-short transfer.
    """
    frames: list[Frame] = []
    skipped = 0
    cursor = 0
    while cursor < len(data):
        start = data.find(b"\xf0", cursor)
        if start < 0:
            skipped += len(data) - cursor
            break
        skipped += start - cursor
        end = data.find(b"\xf7", start + 1)
        if end < 0:
            frames.append(Frame(data[start:], UNTERMINATED_FRAME))
            break
        message = data[start : end + 1]
        verdict = EMPTY_FRAME if len(message) == len(b"\xf0\xf7") else ""
        frames.append(Frame(message, verdict))
        cursor = end + 1
    return SplitResult(frames, skipped)


def _find_forms(data: bytes) -> list[int]:
    offsets: list[int] = []
    pos = 0
    while True:
        index = data.find(b"FORM", pos)
        if index < 0:
            break
        if (
            index + _FORM_HEADER <= len(data)
            and data[index + 8 : index + 12] == b"BANK"
        ):
            offsets.append(index)
        pos = index + 4
    return offsets


def _body_chunks(data: bytes, form_offset: int, bound: int) -> list[bytes]:
    bodies: list[bytes] = []
    limit = min(bound, len(data))
    p = form_offset + _FORM_HEADER
    while p + _CHUNK_HEADER <= limit:
        chunk_id = data[p : p + 4]
        if not all(_PRINTABLE_LOW <= c < _PRINTABLE_HIGH for c in chunk_id):
            p += 1
            continue
        size = int.from_bytes(data[p + 4 : p + _CHUNK_HEADER], "big")
        start = p + _CHUNK_HEADER
        end = start + size
        if end > limit:
            raise ValueError("truncated chunk body in .sqs file")
        if chunk_id == b"BODY":
            bodies.append(data[start:end])
        p = end + (size & 1)
    return bodies


def _extract_stream(body: bytes) -> bytes:
    """The SysEx bytes in a ``BODY``, or nothing for a native body."""
    if not body:
        return b""
    if body.startswith(b"\xf0"):
        return body
    # MidiQuest has been seen dropping the leading F0 (kwsed's Wavestation
    # case). Restoring it is a structural repair -- no F0 anywhere, a
    # trailing F7, and a seven-bit first byte -- rather than a check for a
    # particular manufacturer, so any unit's stream is treated the same.
    if (
        b"\xf0" not in body
        and body.endswith(b"\xf7")
        and body[0] < _DATA_BYTE_LIMIT
    ):
        return b"\xf0" + body
    return b""


def read_sqs_bytes(data: bytes) -> SqsFile:
    """Extract the SysEx stream from an in-memory ``.sqs`` file.

    The IFF fences are checked here: an empty file, a missing ``LIST``, a
    truncated ``LIST`` or no ``FORM ... BANK`` is a broken container, not a
    native body, and raises :class:`ValueError`.
    """
    if not data:
        raise ValueError("empty .sqs file")
    if len(data) < _FORM_HEADER or data[:4] != b"LIST":
        raise ValueError("not a valid .sqs file: missing LIST container")
    list_size = int.from_bytes(data[4:_LIST_HEADER], "big")
    if list_size < _LIST_TYPE_SIZE or _LIST_HEADER + list_size > len(data):
        raise ValueError("truncated LIST container in .sqs file")

    forms = _find_forms(data)
    if not forms:
        raise ValueError("no FORM ... BANK records found in .sqs file")

    pieces: list[bytes] = []
    native = 0
    for index, form_offset in enumerate(forms):
        bound = forms[index + 1] if index + 1 < len(forms) else len(data)
        for body in _body_chunks(data, form_offset, bound):
            stream = _extract_stream(body)
            if stream:
                pieces.append(stream)
            else:
                native += 1
    if not pieces:
        raise SqsUnsupported(
            "no extractable SysEx in .sqs file: it holds MidiQuest-native "
            "data, which this family cannot decode"
        )
    return SqsFile(b"".join(pieces), native)


def read_sqs(path: str | PathLike[str]) -> SqsFile:
    """Read a ``.sqs`` file and return its embedded SysEx stream.

    A missing file is a missing file: ``FileNotFoundError`` is allowed to
    reach the caller rather than being flattened into a parsing error.
    """
    with open(path, "rb") as handle:
        return read_sqs_bytes(handle.read())
