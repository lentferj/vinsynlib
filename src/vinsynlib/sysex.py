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
# The listed-dialect scan discipline follows nano/sqs.py (nanosyned
# contributors), GPL-2.0-or-later:
#   Copyright (C) 2026  nanosyned contributors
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
the family agrees on is the container -- an IFF ``LIST`` whose ``FORM``
records carry the payload -- and the splitting of that payload into
``F0``…``F7`` messages. The part it cannot agree on is both what a message
*means* (a Korg patch, an Alesis program and an E-mu preset share no layout,
no length and no checksum) and, it turns out, how the container itself is
written. So this module recognizes the two shapes the family actually
produces, reads each by its own writer's rules, and stops at the frame
boundary, handing the bytes back.

**Two dialects, honestly named.**

*The banked dialect* (kwsed's writer) is a ``LIST`` of ``FORM`` records
carrying the type word ``BANK``. Its chunk sizes can be trusted, so they are
walked; a size that runs past its container is a broken file and raises
``ValueError``. A dangling ``F0`` is never dropped: it comes back as a frame
with a verdict, because the good messages around it are the evidence of a
cut-short transfer and the bytes are the caller's to judge
(:func:`split_frames`).

*The listed dialect* (nanosyned's writer) is a ``LIST`` of plain ``FORM``
chunks -- no type word -- whose bodies hold loosely concatenated SysEx. Its
sizes drift: a real file's first ``FORM`` claims a size that ends 44 bytes
before the next one begins, so a walker that trusts them steps into the
middle of the next bank. Sizes are therefore *not* trusted: frames are found
by scanning, and the ``FORM`` signatures outside complete frames are the
bank boundaries. Its dangling-``F0`` policy differs with its writer's: a
header with no terminator before the next header is dropped and scanning
resumes at that next header, so one dangling header cannot drag the
following message into a corrupt superframe; the dropped bytes are counted
in :attr:`SqsFile.dropped` (:func:`split_frames_resync`). Neither policy is
the right one -- each is the one its dialect's writer ships, the dialect is
detected before either is applied, and which discipline produced a file is
recorded on :attr:`SqsFile.dialect`.

**Only structure is judged here.** A frame with an ``F7`` is whole; one
without is truncated or dropped, per dialect; ``F0 F7`` is empty. Whether
the bytes inside are a valid message for a particular unit is a question for
that unit's codec. That is why there are no manufacturer IDs, model IDs or
checksum tables in this module, and why a bad frame is returned with a
verdict (or its loss is counted) rather than quietly reinterpreted: the only
integrity check a caller might be able to make must not be lost before it
sees the bytes.

**Native bodies are refused, not guessed at** -- in the banked dialect. A
``.sqs`` body may hold MidiQuest's own record layout instead of SysEx;
kwsed declines those because reinterpreting them as an instrument's messages
would silently produce wrong sounds. A banked file with no extractable
stream raises :class:`SqsUnsupported`; a native body sitting *beside* a
SysEx body is merely skipped and counted. The listed dialect has no
native-body concept to refuse: its scan knows frames and junk, not body
layouts, so a container holding nothing frame-shaped simply reads as empty.

**A mixed body is neither a stream nor native data.** The SoundQuest-era
banked writer has been seen embedding complete ``F0``…``F7`` frames inside
a BODY that is otherwise MidiQuest-native -- native bytes first, the
messages some distance in, native bytes again after. Refusing such a body
would silently lose the banks it carries (its frames decode to real
sounds), and taking the whole body would hand the native bytes to a codec
that cannot read them. So a banked body that is neither a pure stream nor
frame-free native data is scanned with :func:`split_frames`' verdict
discipline and its *complete* frames -- and only those -- become that
FORM's bank payload, exactly as a pure stream would have been handed over
(an ``F0 F7`` empty frame is complete and well-formed, merely
zero-length, so the scan keeps it where the pure-stream path would have
kept it too, and a body whose only frames are empty ones is scanned, not
native); the non-frame bytes are not payload and are accounted for only in
:attr:`SqsFile.mixed_bodies`. The scan finds frames, it never
manufactures one: a body with no complete ``F0``…``F7`` in it is still
native, and still refused the kwsed way, prefix and all -- the
dropped-leading-``F0`` repair keeps its own first-byte guard against
framing native bytes.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from os import PathLike

__all__ = [
    "DIALECT_BANKED",
    "DIALECT_LISTED",
    "EMPTY_FRAME",
    "UNTERMINATED_FRAME",
    "Frame",
    "SplitResult",
    "SqsFile",
    "SqsUnsupported",
    "is_sqs",
    "read_sqs",
    "read_sqs_bytes",
    "split_frames",
    "split_frames_resync",
]

#: Structural verdicts carried on :class:`Frame`, never raised at the caller.
UNTERMINATED_FRAME = "unterminated frame: F0 with no following F7"
EMPTY_FRAME = "empty frame: F0 F7 with no payload"

#: The dialect names recorded on :attr:`SqsFile.dialect`.
DIALECT_BANKED = "banked"
DIALECT_LISTED = "listed"

_MAGIC = b"LIST"
_LIST_HEADER = 8  # "LIST" plus its four-byte size
_FORM_HEADER = 12  # "FORM", size and type, before the first chunk
_CHUNK_HEADER = 8  # four-byte chunk id plus its four-byte size
_LIST_TYPE_SIZE = 4
_DATA_BYTE_LIMIT = 0x80  # SysEx payload bytes are seven-bit
_PRINTABLE_LOW = 32  # an IFF chunk id is four printable ASCII bytes
_PRINTABLE_HIGH = 127


class SqsUnsupported(ValueError):
    """A ``.sqs`` file with no stream this family can hand to a codec.

    Raised only for the banked dialect's refusal: every ``BODY`` held
    MidiQuest-native data with no complete frame inside it. That data has a
    layout of MidiQuest's own; treating it as an instrument's SysEx would
    manufacture sounds that were never in the file, so the file is refused
    instead. A body that merely holds native bytes *around* complete
    ``F0``…``F7`` frames is not this refusal -- its frames are its bank's
    payload and its non-frame bytes are counted, not kept. An ``F0 F7``
    counts as a complete frame there: structurally whole, merely
    zero-length, and the pure-stream path keeps it too, so a body whose
    only frames are empty ones is scanned, not native. A listed-dialect
    container never raises it -- its scan has no native-body concept, and a
    container with nothing frame-shaped reads as empty.
    """


@dataclass(frozen=True)
class SqsFile:
    """What a ``.sqs`` container held, in file order.

    ``dialect`` names the scan discipline that read the file --
    :data:`DIALECT_BANKED` or :data:`DIALECT_LISTED` -- because the two
    disagree on what to trust and what to drop, and a caller pairing this
    file with an instrument's filter should know which rules produced it.

    ``banks`` is one payload per ``FORM``, in file order; empty banks are
    kept as ``b""``, because a bank that carried nothing still happened and
    a caller aligning payloads to bank numbers must not watch the later
    banks slide up into the gap. In the banked dialect a bank is the
    concatenation of that FORM's extractable ``BODY`` streams. In the listed
    dialect it is the concatenation of the complete frames assigned to that
    FORM's boundary -- the container's own bank model, with no
    manufacturer's filter applied: a foreign message is still a frame, and
    filtering it out is the caller's question. A listed-dialect message that
    precedes every ``FORM`` belongs to no bank (the container's bank model
    has no slot for it); it stays in ``stream`` so nothing is lost, but in
    no bank. ``stream`` is therefore everything the container carried, in
    file order, and equals the banks joined only when every message had a
    bank to join.

    ``native_bodies`` counts banked-dialect bodies skipped for carrying
    MidiQuest-native data with no complete frame in them at all; the listed
    dialect has no native-body concept and always reports 0. They are counted
    rather than silently discarded, the same way emorphed counts foreign
    messages: a caller reporting what a file held should be able to say that
    something was left on the table. ``mixed_bodies`` counts the third kind
    the SoundQuest-era files exposed: a banked body holding MidiQuest-native
    bytes *around* complete ``F0``…``F7`` frames (empty frames included,
    as the pure-stream and listed paths keep them). Its frames are the
    bank's payload; the non-frame bytes are not payload and are not kept --
    they
    are accounted for only by this count, which is why the count exists.
    The listed dialect has no body concept and always reports 0.
    ``dropped`` counts the listed dialect's dangling
    headers -- bytes abandoned mid-frame when the scan resynced at the next
    ``F0``; the banked dialect drops nothing and reports 0.
    """

    stream: bytes
    native_bodies: int = 0
    mixed_bodies: int = 0
    banks: list[bytes] = field(default_factory=list)
    dialect: str = DIALECT_BANKED
    dropped: int = 0
    #: The raw ``BODY`` contents of a banked container, in file order, one
    #: entry per ``BODY`` chunk (so a ``FORM`` carrying several bodies yields
    #: several entries, where :attr:`banks` would concatenate them).  Exposed
    #: so a consumer whose message layout is a fixed-slot array rather than a
    #: concatenated SysEx stream -- ENSONIQ's 80-slot single-sound dump, for
    #: example -- can decode by the body's own rules instead of the stream
    #: extraction above.  The listed dialect has no body concept and reports
    #: an empty list.  Appended after ``dialect``/``dropped`` because it is
    #: the newest field: an older positional construction keeps its meaning
    #: instead of silently shifting those two into the body list.
    bodies: list[bytes] = field(default_factory=list)


@dataclass(frozen=True)
class Frame:
    """One ``F0``…``F7`` message, or the remains of one.

    ``error`` is empty for a structurally complete frame. It is set when a
    frame cannot exist at all -- truncated or empty -- and the frame is
    still returned so the caller can see the bytes. No verdict about the
    message's content belongs here. No checksum is verified here either:
    a structurally whole frame whose bytes would fail an instrument's
    checksum still carries the empty error, because this layer hands
    bytes back and judging them is the unit's codec's question.
    """

    data: bytes
    error: str = ""


@dataclass(frozen=True)
class SplitResult:
    """The frames in a byte stream and the non-SysEx bytes between them."""

    frames: list[Frame]
    skipped: int


def _scan(
    data: bytes, *, drop_dangling: bool
) -> tuple[list[tuple[int, int, str]], int]:
    """Scan for ``F0``…``F7`` frames under one of the two disciplines.

    Returns ``(start, end, verdict)`` spans and the count of bytes dropped
    as dangling headers. With ``drop_dangling`` off -- the banked
    discipline -- a trailing ``F0`` is reported to the end of the buffer
    with the unterminated verdict. With it on -- the listed discipline -- a
    header with no terminator before the next header (or at all) is
    dropped: no span is returned for it and its bytes are counted as
    dropped, so scanning resumes at the next ``F0`` instead of merging the
    two into one corrupt superframe.
    """
    found: list[tuple[int, int, str]] = []
    dropped = 0
    cursor = 0
    while cursor < len(data):
        start = data.find(b"\xf0", cursor)
        if start < 0:
            break
        end = data.find(b"\xf7", start + 1)
        if end < 0:
            if not drop_dangling:
                found.append((start, len(data), UNTERMINATED_FRAME))
            else:
                dropped += len(data) - start
            break
        following = data.find(b"\xf0", start + 1)
        if drop_dangling and following != -1 and following < end:
            # The listed dialect's writer never repairs a message: a header
            # with no terminator before the next header never happened.
            dropped += following - start
            cursor = following
            continue
        verdict = EMPTY_FRAME if end - start == 1 else ""
        found.append((start, end + 1, verdict))
        cursor = end + 1
    return found, dropped


def _split(data: bytes, *, drop_dangling: bool) -> SplitResult:
    found, _ = _scan(data, drop_dangling=drop_dangling)
    frames = [Frame(data[start:end], verdict) for start, end, verdict in found]
    skipped = len(data) - sum(end - start for start, end, _ in found)
    return SplitResult(frames, skipped)


def split_frames(data: bytes) -> SplitResult:
    """Cut a byte stream at frame boundaries, counting everything else.

    Bytes before the first ``F0``, between messages and after the last
    ``F7`` are skipped and counted. A trailing ``F0`` with no ``F7`` is
    reported as a truncated frame, not discarded: the messages before it
    are still good, and the tail is the evidence of a cut-short transfer.
    This is the banked dialect's discipline; the listed dialect's, which
    drops a dangling header and resyncs instead, is
    :func:`split_frames_resync`.
    """
    return _split(data, drop_dangling=False)


def split_frames_resync(data: bytes) -> SplitResult:
    """Cut a byte stream at frame boundaries the listed dialect's way.

    The listed dialect's writer never invents a message to fill a gap: a
    header with no terminator before the next header is dropped and
    scanning resumes at that next header, so one dangling header cannot
    drag the message after it into a corrupt superframe. A trailing header
    with no terminator after it is dropped the same way. The dropped bytes
    and the junk between frames are both counted in ``skipped``. The
    banked dialect's discipline, which returns the remains with a verdict
    instead, is :func:`split_frames`.
    """
    return _split(data, drop_dangling=True)


def _form_signatures(data: bytes) -> list[int]:
    """Every ``FORM`` byte signature in the buffer.

    The signature is ASCII and can occur inside 7-bit packed data, so a
    signature alone is a candidate -- the callers decide which ones count.
    """
    offsets: list[int] = []
    pos = 0
    while True:
        index = data.find(b"FORM", pos)
        if index < 0:
            return offsets
        offsets.append(index)
        pos = index + 4


def _complete_spans(
    found: list[tuple[int, int, str]],
) -> list[tuple[int, int]]:
    """The spans of finished frames from a scan's spans and verdicts."""
    return [
        (start, end)
        for start, end, verdict in found
        if verdict != UNTERMINATED_FRAME
    ]


def _frame_spans(data: bytes) -> list[tuple[int, int]]:
    """The spans of complete ``F0``…``F7`` frames in the buffer.

    A ``FORM`` signature inside one of these spans is payload that happens
    to spell ASCII, never container structure. The listed scan's
    resynchronizing discipline finds them: a complete frame is complete
    under either discipline, and a dangling header it drops is not a span.
    """
    found, _ = _scan(data, drop_dangling=True)
    return _complete_spans(found)


def _outside_spans(index: int, spans: list[tuple[int, int]]) -> bool:
    """Whether an offset falls between spans rather than inside one."""
    return not any(start <= index < end for start, end in spans)


def _structural_forms(data: bytes) -> list[int]:
    """``FORM`` signatures that are container structure, not frame payload."""
    spans = _frame_spans(data)
    return [
        index
        for index in _form_signatures(data)
        if _outside_spans(index, spans)
    ]


def _banked_forms(data: bytes, signatures: list[int]) -> list[int]:
    """The signatures heading a banked ``FORM``: type word ``BANK``.

    A signature inside a complete frame is payload, never a bank boundary,
    even when that payload spells ``FORM...BANK``.
    """
    spans = _frame_spans(data)
    return [
        index
        for index in signatures
        if _outside_spans(index, spans)
        and index + _FORM_HEADER <= len(data)
        and data[index + 8 : index + _FORM_HEADER] == b"BANK"
    ]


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


def _read_banked(data: bytes, signatures: list[int]) -> SqsFile:
    """The banked dialect: ``FORM ... BANK``, sizes trusted."""
    list_size = int.from_bytes(data[4:_LIST_HEADER], "big")
    if list_size < _LIST_TYPE_SIZE or _LIST_HEADER + list_size > len(data):
        raise ValueError("truncated LIST container in .sqs file")

    forms = _banked_forms(data, signatures)
    if not forms:
        raise ValueError("no FORM ... BANK records found in .sqs file")

    pieces: list[bytes] = []
    native = 0
    mixed = 0
    empty = 0
    banks: list[bytes] = []
    bodies: list[bytes] = []
    for index, form_offset in enumerate(forms):
        bound = forms[index + 1] if index + 1 < len(forms) else len(data)
        carried: list[bytes] = []
        for body in _body_chunks(data, form_offset, bound):
            bodies.append(body)
            payload = _extract_stream(body)
            # An empty BODY is an empty bank, not a native body: a bank
            # that carries nothing still happened, and a container of
            # empty banks is empty rather than refused. Counted so the
            # refusal below can name what it skipped.
            empty += not body
            if not payload and body:
                # Neither a pure stream nor frame-free native data: the
                # SoundQuest-era writer embeds complete frames inside native
                # bytes. Scan with the banked discipline's own verdict
                # rules and take the frames the writer finished -- an
                # incomplete remainder stays with the non-frame bytes,
                # which are not payload and are accounted for only by the
                # count. An F0 F7 is one of the finished ones: it is
                # structurally whole, merely zero-length, and the
                # pure-stream path keeps it (the whole body is payload
                # there), so the scan keeps it too -- a body whose only
                # frames are empty ones is scanned, not native.
                complete = [
                    frame.data
                    for frame in split_frames(body).frames
                    if frame.error != UNTERMINATED_FRAME
                ]
                if complete:
                    payload = b"".join(complete)
                    mixed += 1
                else:
                    native += 1
            if payload:
                pieces.append(payload)
                carried.append(payload)
        banks.append(b"".join(carried))
    if not pieces and native:
        skipped = "" if not empty else f" ({empty} empty body skipped)"
        if empty > 1:
            skipped = f" ({empty} empty bodies skipped)"
        raise SqsUnsupported(
            "no extractable SysEx in .sqs file: it holds MidiQuest-native "
            "data, which this family cannot decode" + skipped
        )
    return SqsFile(
        stream=b"".join(pieces),
        native_bodies=native,
        mixed_bodies=mixed,
        banks=banks,
        dialect=DIALECT_BANKED,
        bodies=bodies,
    )


def _read_listed(data: bytes, signatures: list[int]) -> SqsFile:
    """The listed dialect: a ``LIST`` of ``FORM`` chunks, sizes not trusted.

    The scan is the authority here, not the walk: frames come from
    :func:`split_frames_resync` over the whole buffer, and a ``FORM``
    signature becomes a bank boundary only where it falls outside a
    complete frame's span -- the signature is ASCII and can occur inside
    7-bit packed data. Each frame joins the bank of the last boundary
    before it; the container's bank model has no slot for a message that
    precedes every boundary, so it stays in ``stream`` alone.
    """
    found, dropped = _scan(data, drop_dangling=True)
    spans = _complete_spans(found)
    boundaries = [pos for pos in signatures if _outside_spans(pos, spans)]
    banks: list[bytearray] = [bytearray() for _ in boundaries]
    pieces: list[bytes] = []
    for start, end in spans:
        pieces.append(data[start:end])
        index = bisect.bisect_right(boundaries, start) - 1
        if 0 <= index < len(banks):
            banks[index].extend(data[start:end])
    listed_banks = [bytes(bank) for bank in banks]
    return SqsFile(
        stream=b"".join(pieces),
        native_bodies=0,
        mixed_bodies=0,
        banks=listed_banks,
        dialect=DIALECT_LISTED,
        dropped=dropped,
        bodies=[],
    )


def is_sqs(source: bytes | str | PathLike[str]) -> bool:
    """Whether ``source`` looks like a MidiQuest container, not a plain stream.

    A plain ``.syx`` starts with ``F0``, a container with ``LIST``, so the
    two cannot be confused and four bytes decide. The check is deliberately
    cheap and deliberately shallow -- a container whose bodies hold
    MidiQuest-native data is still a container, and still ``True`` -- so
    branch selection never depends on what the bodies turn out to hold. A
    path is read four bytes at a time for the same reason :func:`read_sqs`
    takes one: a caller sniffs before it commits to reading. A missing file
    is a missing file: ``OSError`` reaches the caller.
    """
    if isinstance(source, (str, PathLike)):
        with open(source, "rb") as handle:
            return handle.read(len(_MAGIC)) == _MAGIC
    return source.startswith(_MAGIC)


def read_sqs_bytes(data: bytes) -> SqsFile:
    """Extract the SysEx a ``.sqs`` file carried, in file order.

    The IFF fences are checked first: an empty file or a missing ``LIST``
    is a broken container, not a native body, and raises ``ValueError``;
    a ``LIST``-stamped file too short to hold the type word the dialect
    decision reads -- eight to eleven bytes -- is too short to be
    anything and is refused the same way, with its size named. The
    dialect is then detected from the ``FORM`` records outside complete
    frames -- a signature inside one is payload, not structure -- and
    each dialect is read by its own writer's rules (see the module
    docstring): the banked dialect walks the sizes it can trust and refuses
    a chunk that overruns its bound; the listed dialect scans past the
    sizes it cannot trust and drops a dangling header where its writer
    would. Both dialects read a container with no frames as an empty
    :class:`SqsFile`; :class:`SqsUnsupported` is raised only by the banked
    dialect's MidiQuest-native refusal.

    A ``LIST`` with no structural ``FORM`` signature is decided by its type
    word, the only byte that distinguishes the two writers' empty
    containers: the banked writer stamps ``SQS `` and calls a FORM-less
    ``LIST`` broken, the listed writer stamps a blank type word and reads
    the same shape as a container with no banks.
    """
    if not data:
        raise ValueError("empty .sqs file")
    if data[:4] != _MAGIC:
        raise ValueError("not a valid .sqs file: missing LIST container")
    if len(data) < _FORM_HEADER:
        # A LIST header with no room for its type word, let alone a FORM
        # record, is too short to be anything: say the size, not a lie
        # about a missing LIST.
        raise ValueError(
            f"not a valid .sqs file: {len(data)} bytes is too short to "
            "be a container"
        )

    signatures = _structural_forms(data)
    if any(
        index + _FORM_HEADER <= len(data)
        and data[index + 8 : index + _FORM_HEADER] == b"BANK"
        for index in signatures
    ):
        return _read_banked(data, signatures)
    if signatures:
        return _read_listed(data, signatures)
    if data[8 : _LIST_HEADER + _LIST_TYPE_SIZE].strip():
        return _read_banked(data, signatures)
    return _read_listed(data, signatures)


def read_sqs(path: str | PathLike[str]) -> SqsFile:
    """Read a ``.sqs`` file and return its embedded SysEx stream.

    A missing file is a missing file: ``FileNotFoundError`` is allowed to
    reach the caller rather than being flattened into a parsing error.
    """
    with open(path, "rb") as handle:
        return read_sqs_bytes(handle.read())
