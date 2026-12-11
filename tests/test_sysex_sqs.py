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

"""Hand-built wires: the listed (nanosyned) dialect of the .sqs container.

The fixtures mirror nanosyned's own ``tests/test_sqs.py`` shapes -- the
LIST-of-FORM containers, the empty banks, the drifting sizes, the dangling
header -- with the instrument's filter deliberately left out: every frame
that is structurally whole comes back, foreign manufacturer included,
because filtering is the caller's question and the container's job is to
hand the bytes back whole.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from vinsynlib import sysex


def _chunk(chunk_id: bytes, content: bytes) -> bytes:
    """One IFF chunk, with no pad byte -- the listed writer skips them."""
    return chunk_id + len(content).to_bytes(4, "big") + content


def _padded_chunk(chunk_id: bytes, content: bytes) -> bytes:
    """One IFF chunk with the pad byte a chunk of odd length carries."""
    pad = b"\x00" if len(content) & 1 else b""
    return chunk_id + len(content).to_bytes(4, "big") + content + pad


def _container(*bodies: bytes) -> bytes:
    """A LIST of plain FORM chunks, one BODY each: the listed shape."""
    forms = b"".join(_chunk(b"FORM", _chunk(b"BODY", body)) for body in bodies)
    return _chunk(b"LIST", b"    " + forms)


def _banked(*bodies: bytes) -> bytes:
    """A minimal LIST / FORM ... BANK file with the given BODY chunks."""
    chunks = b"".join(_padded_chunk(b"BODY", body) for body in bodies)
    bank = b"BANK" + chunks
    form = b"FORM" + len(bank).to_bytes(4, "big") + bank
    listed = b"SQS " + form
    return b"LIST" + len(listed).to_bytes(4, "big") + listed


def _banked_forms(*forms_bodies: tuple[bytes, ...]) -> bytes:
    """A banked file of several FORM ... BANK records, one per bank."""
    forms = b""
    for bodies in forms_bodies:
        chunks = b"".join(_padded_chunk(b"BODY", body) for body in bodies)
        bank = b"BANK" + chunks
        forms += b"FORM" + len(bank).to_bytes(4, "big") + bank
    listed = b"SQS " + forms
    return b"LIST" + len(listed).to_bytes(4, "big") + listed


def _program(number: int) -> bytes:
    """A QS-shaped frame: the header nanosyned filters on, a body byte, F7."""
    return b"\xf0\x00\x00\x0e\x0e" + bytes([number]) + b"\xf7"


_FOREIGN = b"\xf0\x41\x10\x42\xf7"
_DANGLING = b"\xf0\x00\x00\x0e\x0e\x00\x01"


# -- the listed dialect: reading banks --------------------------------------


def test_a_listed_container_reads_one_bank_per_form() -> None:
    first, second = _program(0), _program(1)
    sqs = sysex.read_sqs_bytes(_container(first, second))
    assert sqs.dialect == sysex.DIALECT_LISTED
    assert sqs.banks == [first, second]
    assert sqs.stream == first + second


def test_every_frame_comes_out_in_order_with_junk_excluded() -> None:
    first, second, third = _program(0), _program(1), _program(2)
    raw = _container(
        first + b"junk\x00\x01\x02" + second,
        b"BANK\x00" + _FOREIGN + third,
    )
    sqs = sysex.read_sqs_bytes(raw)
    assert sqs.banks == [first + second, _FOREIGN + third]
    assert sqs.stream == first + second + _FOREIGN + third


def test_a_foreign_frame_comes_back_whole_with_no_verdict() -> None:
    # nanosyned's reader drops another manufacturer's message; here the
    # manufacturer's filter is the caller's, so the frames go back whole.
    program = _program(0)
    sqs = sysex.read_sqs_bytes(_container(_FOREIGN + program + _FOREIGN))
    assert sqs.banks == [_FOREIGN + program + _FOREIGN]
    frames = sysex.split_frames_resync(sqs.stream).frames
    assert frames == [
        sysex.Frame(_FOREIGN),
        sysex.Frame(program),
        sysex.Frame(_FOREIGN),
    ]
    assert all(frame.error == "" for frame in frames)


def test_an_unterminated_header_is_dropped_and_scanning_resumes() -> None:
    # The disagreement that started this: a dangling header must not drag
    # the following message into a corrupt superframe.
    first, second = _program(0), _program(1)
    sqs = sysex.read_sqs_bytes(_container(first + _DANGLING + second))
    assert sqs.banks == [first + second]
    assert sqs.stream == first + second
    assert sqs.dropped == len(_DANGLING)


def test_a_trailing_header_with_no_f7_is_dropped() -> None:
    program = _program(0)
    sqs = sysex.read_sqs_bytes(_container(program + _DANGLING))
    assert sqs.banks == [program]
    assert sqs.stream == program
    assert sqs.dropped == len(_DANGLING)


def test_a_stray_f0_before_a_frame_is_skipped() -> None:
    program = _program(0)
    sqs = sysex.read_sqs_bytes(_container(b"\xf0\x7e\x7f" + program))
    assert sqs.banks == [program]
    assert sqs.dropped == 3


def test_a_form_signature_inside_a_frame_does_not_split() -> None:
    embedded = b"\xf0\x00\x00\x0e\x0e" + b"FORM" + b"\xf7"
    other = _program(1)
    sqs = sysex.read_sqs_bytes(_container(embedded, other))
    assert sqs.banks == [embedded, other]


def test_a_form_bank_signature_inside_a_frame_does_not_mean_banked() -> None:
    # The payload spells FORMANT BANK. A signature inside a complete frame
    # is payload, never container structure, so detection stays listed and
    # the frame survives as its FORM's bank instead of being lost.
    embedded = b"\xf0\x42\x01FORMANT BANK\xf7"
    sqs = sysex.read_sqs_bytes(_container(embedded))
    assert sqs.dialect == sysex.DIALECT_LISTED
    assert sqs.stream == embedded
    assert sqs.banks == [embedded]


def test_a_form_signature_in_a_dropped_attempt_is_still_a_boundary() -> None:
    # A dropped attempt is not a frame span, so a signature inside it is
    # not protected: it becomes a boundary, and the message after the
    # attempt joins it rather than the bank the attempt started in.
    first, second = _program(0), _program(1)
    attempt = b"\xf0\x01FORM\x01"
    sqs = sysex.read_sqs_bytes(_container(first + attempt + second))
    assert sqs.banks == [first, second]
    assert sqs.dropped == len(attempt)


def test_a_bank_with_no_frame_is_kept_empty() -> None:
    program = _program(0)
    sqs = sysex.read_sqs_bytes(_container(b"", program))
    assert sqs.banks == [b"", program]


def test_a_message_before_the_first_form_joins_no_bank() -> None:
    # The container's bank model has no slot for it: it stays in stream,
    # so nothing is lost, but in no bank.
    early, kept = _program(0), _program(1)
    inner = _chunk(b"FORM", _chunk(b"BODY", kept))
    raw = _chunk(b"LIST", b"    " + early + inner)
    sqs = sysex.read_sqs_bytes(raw)
    assert sqs.stream == early + kept
    assert sqs.banks == [kept]


def test_stream_is_the_banks_joined_when_every_message_has_a_bank() -> None:
    first, second = _program(0), _program(1)
    sqs = sysex.read_sqs_bytes(_container(first, b"", second))
    assert sqs.banks == [first, b"", second]
    assert sqs.stream == first + second
    assert sqs.stream == b"".join(sqs.banks)


def test_a_listed_container_holding_no_frames_reads_empty() -> None:
    # Native-looking junk is not refused here: the listed scan knows
    # frames and junk, not body layouts, and SqsUnsupported stays the
    # banked dialect's MidiQuest-native refusal alone.
    sqs = sysex.read_sqs_bytes(_container(b"MQNT\x00\x01\x02\x03"))
    assert sqs.stream == b""
    assert sqs.banks == [b""]


def test_an_empty_listed_container_reads_empty() -> None:
    # A FORM-less LIST: the listed writer stamps a blank type word and
    # reads it as a container with no banks, where the banked writer
    # stamps SQS and calls the same shape broken (pinned in
    # test_sysex_frames).
    sqs = sysex.read_sqs_bytes(b"LIST\x00\x00\x00\x08    ")
    assert sqs.stream == b""
    assert sqs.banks == []
    assert sqs.dropped == 0
    assert sqs.native_bodies == 0


def test_a_listed_form_with_an_empty_body_is_an_empty_bank() -> None:
    sqs = sysex.read_sqs_bytes(_container(b""))
    assert sqs.stream == b""
    assert sqs.banks == [b""]


# -- the listed dialect: sizes are not trusted ------------------------------


def test_listed_sizes_that_lie_are_not_trusted() -> None:
    # A real nanosyned file's first FORM claims a size that ends 44 bytes
    # before the next FORM begins. The scan never reads one: every size
    # field in this fixture is a lie and the banks still come out right.
    first, second = _program(0), _program(1)
    zero = b"\x00\x00\x00\x00"

    def form(body: bytes) -> bytes:
        return b"FORM" + zero + b"BODY" + zero + body

    raw = b"LIST" + zero + b"    " + form(first) + form(second)
    sqs = sysex.read_sqs_bytes(raw)
    assert sqs.dialect == sysex.DIALECT_LISTED
    assert sqs.banks == [first, second]
    assert sqs.stream == first + second


# -- the banked dialect keeps its own discipline -----------------------------


def test_banked_forms_give_one_bank_each_with_stream_the_join() -> None:
    first, second, third = _program(0), _program(1), _program(2)
    sqs = sysex.read_sqs_bytes(_banked_forms((first, second), (third,)))
    assert sqs.dialect == sysex.DIALECT_BANKED
    assert sqs.banks == [first + second, third]
    assert sqs.stream == first + second + third


def test_banked_bodies_expose_raw_body_bytes_per_body() -> None:
    # The raw BODY contents are exposed alongside the extracted banks, one
    # entry per BODY chunk, so a consumer with a fixed-slot layout can
    # decode by its own rules instead of the stream extraction.
    first, second = _program(0), _program(1)
    native = b"MQNT\x00\x01\x02\x03"
    sqs = sysex.read_sqs_bytes(_banked_forms((first, native), (second,)))
    assert sqs.bodies == [first, native, second]
    # Listed dialect reports no bodies.
    listed = sysex.read_sqs_bytes(_container(first, second))
    assert listed.bodies == []


def test_a_banked_form_is_a_bank_even_beside_a_native_body() -> None:
    native = b"MQNT\x00\x01\x02\x03"
    stream = _program(0)
    sqs = sysex.read_sqs_bytes(_banked(native, stream))
    assert sqs.stream == stream
    assert sqs.native_bodies == 1
    assert sqs.banks == [stream]


def test_an_empty_banked_body_is_an_empty_bank_not_a_native_body() -> None:
    # A bank that carries nothing still happened: empty banks read as
    # empty, and only real native content earns the refusal.
    sqs = sysex.read_sqs_bytes(_banked(b""))
    assert sqs.stream == b""
    assert sqs.banks == [b""]
    assert sqs.native_bodies == 0
    assert sqs.dialect == sysex.DIALECT_BANKED


def test_a_banked_body_whose_frame_spells_form_bank_parses() -> None:
    # The frame inside the BODY spells FORMANT BANK: it is payload, not a
    # second bank boundary, so the file parses and keeps its one bank.
    embedded = b"\xf0\x42\x01FORMANT BANK\xf7"
    sqs = sysex.read_sqs_bytes(_banked(embedded))
    assert sqs.dialect == sysex.DIALECT_BANKED
    assert sqs.stream == embedded
    assert sqs.banks == [embedded]


def test_a_real_banked_form_wins_over_a_frame_spelling_form() -> None:
    # A genuine FORM ... BANK record still detects as banked when a frame
    # elsewhere in the buffer also contains FORM -- and the phantom
    # signature must not become a boundary that cuts the real bank short.
    embedded = b"\xf0\x42\x01FORMANT BANK\xf7"
    program = _program(0)
    sqs = sysex.read_sqs_bytes(_banked_forms((embedded,), (program,)))
    assert sqs.dialect == sysex.DIALECT_BANKED
    assert sqs.stream == embedded + program
    assert sqs.banks == [embedded, program]


def test_a_banked_chunk_that_overruns_its_bound_is_refused() -> None:
    # The banked dialect trusts sizes, so a lie is a broken file.
    raw = bytearray(_banked(_program(0)))
    raw[28:32] = (1 << 20).to_bytes(4, "big")
    with pytest.raises(ValueError, match="truncated chunk body"):
        sysex.read_sqs_bytes(bytes(raw))


# -- the banked dialect: mixed bodies ----------------------------------------
#
# The SoundQuest-era writer embeds complete F0...F7 frames inside a BODY that
# is otherwise MidiQuest-native: native bytes first, the messages some
# distance in, native bytes again after. The fixture below synthesizes that
# shape (never the real file's contents): a banked LIST whose middle FORM's
# BODY is a native-looking prefix, a few frames, and a native suffix.


_NATIVE_PREFIX = b"\x80\x81\x82\x83\x00\x01\x13\x29\x0b\x6d"
_NATIVE_SUFFIX = b"\x90\x91\xa2\x05\x44\x24"


def test_a_mixed_banked_body_yields_its_frames_as_the_bank_payload() -> None:
    # Refusing the body would silently lose the bank -- its frames decode
    # to real sounds. The frames are the bank's payload, exactly as a pure
    # stream would have been handed over; the native bytes around them are
    # not payload and are accounted for only by the count.
    first, second, third = _program(0), _program(1), _program(2)
    mixed = _NATIVE_PREFIX + second + third + _NATIVE_SUFFIX
    sqs = sysex.read_sqs_bytes(_banked_forms((first,), (mixed,), (b"",)))
    assert sqs.dialect == sysex.DIALECT_BANKED
    assert sqs.banks == [first, second + third, b""]
    assert sqs.stream == first + second + third
    # The raw bodies travel whole, mixed bytes and all, so a fixed-slot
    # consumer sees exactly what the container held rather than the
    # stream extraction's frames.
    assert sqs.bodies == [first, mixed, b""]
    assert sqs.mixed_bodies == 1
    assert sqs.native_bodies == 0
    assert sqs.dropped == 0


def test_a_mixed_banked_body_beside_a_native_body_counts_honestly() -> None:
    # A native body still counts as native; the mixed one counts as mixed.
    # Neither disturbs the other's bank.
    first = _program(0)
    mixed = _NATIVE_PREFIX + first + _NATIVE_SUFFIX
    native = b"MQNT\x00\x01\x02\x03"
    sqs = sysex.read_sqs_bytes(_banked_forms((mixed,), (native,)))
    assert sqs.banks == [first, b""]
    assert sqs.stream == first
    assert sqs.mixed_bodies == 1
    assert sqs.native_bodies == 1


def test_a_mixed_banked_body_keeps_no_verdict_frame() -> None:
    # An incomplete tail is the one verdict the scan excludes: the bank
    # carries what the writer finished, and the remains stay with the
    # native bytes they belong to.
    dangling = b"\xf0\x00\x00\x0e\x0e\x00\x01"
    mixed = _NATIVE_PREFIX + _program(0) + dangling
    sqs = sysex.read_sqs_bytes(_banked(mixed))
    assert sqs.banks == [_program(0)]
    assert sqs.stream == _program(0)
    assert sqs.mixed_bodies == 1


def test_the_mixed_body_scan_keeps_the_stream_paths_empty_frame() -> None:
    # The two paths must agree on the same bytes: a body starting F0 is
    # handed over whole -- empty frames and all -- so the same F0 F7
    # behind native bytes is evidence the writer wrote, and the scan
    # keeps it too.
    program = _program(0)
    stream_file = sysex.read_sqs_bytes(_banked(b"\xf0\xf7" + program))
    mixed = _NATIVE_PREFIX + b"\xf0\xf7" + program + _NATIVE_SUFFIX
    mixed_file = sysex.read_sqs_bytes(_banked(mixed))
    assert stream_file.banks == [b"\xf0\xf7" + program]
    assert mixed_file.banks == stream_file.banks
    assert mixed_file.mixed_bodies == 1
    assert mixed_file.native_bodies == 0


def test_a_mixed_body_of_only_empty_frames_is_scanned_not_native() -> None:
    # Empty frames are frames: the writer wrote them, so a body holding
    # nothing but them behind native bytes is scanned -- its frames are
    # the bank's payload -- not refused the kwsed native way.
    mixed = _NATIVE_PREFIX + b"\xf0\xf7" + _NATIVE_SUFFIX
    sqs = sysex.read_sqs_bytes(_banked(mixed))
    assert sqs.banks == [b"\xf0\xf7"]
    assert sqs.stream == b"\xf0\xf7"
    assert sqs.mixed_bodies == 1
    assert sqs.native_bodies == 0


def test_a_pure_stream_banked_body_is_not_frame_scanned() -> None:
    # The pure-stream path keeps its own tolerance: the whole body is the
    # payload, verdicts and all, so the mixed-body scan must not sharpen
    # it. Only a body the stream rules reject gets scanned.
    whole = _program(0) + b"\xf0\xf7"
    sqs = sysex.read_sqs_bytes(_banked(whole))
    assert sqs.banks == [whole]
    assert sqs.stream == whole
    assert sqs.mixed_bodies == 0


def test_a_banked_body_with_no_complete_frame_still_refuses() -> None:
    # The kwsed refusal is untouched: no complete F0...F7 in the body, no
    # payload anywhere, the file refused.
    with pytest.raises(sysex.SqsUnsupported, match="MidiQuest-native"):
        sysex.read_sqs_bytes(_banked(b"MQNT\x00\x01\x02\x03"))


def test_a_dangling_f0_behind_native_bytes_is_still_native() -> None:
    # The mixed scan finds frames, it never manufactures one: an
    # unterminated header is a verdict, not a frame, so the body stays
    # native and the file refuses.
    body = _NATIVE_PREFIX + b"\xf0\x00\x00\x0e\x0e\x00\x01"
    with pytest.raises(sysex.SqsUnsupported, match="MidiQuest-native"):
        sysex.read_sqs_bytes(_banked(body))


def test_a_stream_behind_a_native_prefix_with_no_f0_still_refuses() -> None:
    # The contrast that keeps the fix honest: the same writer has been
    # seen dropping a stream's leading F0 (kwsed's Wavestation case), and
    # behind a high-bit native prefix the structural repair must not fire
    # -- framing native bytes would manufacture sounds that were never in
    # the file. The repair's first-byte guard keeps refusing, and the
    # mixed scan finds frames, it never invents one.
    body = _NATIVE_PREFIX + b"\x00\x00\x0e\x0e\x01\xf7"
    with pytest.raises(sysex.SqsUnsupported, match="MidiQuest-native"):
        sysex.read_sqs_bytes(_banked(body))


# -- the two splitters, and the disagreement between them -------------------


def test_resync_drops_a_dangling_header_and_resumes() -> None:
    first, second = _program(0), _program(1)
    result = sysex.split_frames_resync(first + _DANGLING + second)
    assert result.frames == [sysex.Frame(first), sysex.Frame(second)]
    assert result.skipped == len(_DANGLING)


def test_resync_drops_a_trailing_dangling_header() -> None:
    program = _program(0)
    result = sysex.split_frames_resync(program + _DANGLING)
    assert result.frames == [sysex.Frame(program)]
    assert result.skipped == len(_DANGLING)


def test_resync_counts_junk_and_dropped_bytes_together() -> None:
    result = sysex.split_frames_resync(b"\x00\x01" + _DANGLING + _program(0))
    assert [frame.data for frame in result.frames] == [_program(0)]
    assert result.skipped == 2 + len(_DANGLING)


def test_resync_keeps_the_empty_frame_verdict() -> None:
    result = sysex.split_frames_resync(b"\xf0\xf7")
    assert result.frames == [sysex.Frame(b"\xf0\xf7", sysex.EMPTY_FRAME)]


def test_resync_on_empty_input_has_no_frames() -> None:
    assert sysex.split_frames_resync(b"") == sysex.SplitResult([], 0)


def test_resync_never_merges_a_dangling_header_into_the_next_frame() -> None:
    # The reported disagreement: split_frames merged the dangling
    # header into the following program as one corrupt frame with no
    # verdict at all -- there is no second header for it to learn from.
    # The listed discipline's resync cannot make that mistake.
    program = _program(3)
    merged = sysex.split_frames(_DANGLING + program)
    assert merged.frames == [sysex.Frame(_DANGLING + program)]
    assert merged.frames[0].error == ""
    result = sysex.split_frames_resync(_DANGLING + program)
    assert result.frames == [sysex.Frame(program)]
    assert result.skipped == len(_DANGLING)


# -- the sniff ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (_container(b""), True),
        (_banked(b"\xf0\x42\xf7"), True),
        (b"LIST\x00\x00\x00\x0c" + b"MQNT\x00\x01\x02\x03", True),
        (_program(0), False),
        (b"", False),
        (b"JUNK" + b"\x00" * 16, False),
    ],
)
def test_is_sqs_sniffs_the_four_byte_magic(raw: bytes, expected: bool) -> None:
    # Native-body containers are still containers: the sniff answers for
    # branch selection, never for what the bodies turn out to hold.
    assert sysex.is_sqs(raw) is expected


def test_is_sqs_takes_a_path_and_reads_four_bytes(tmp_path: Path) -> None:
    container = tmp_path / "bank.sqs"
    container.write_bytes(_container(_program(0)))
    assert sysex.is_sqs(container)
    stream = tmp_path / "bank.syx"
    stream.write_bytes(_program(0))
    assert not sysex.is_sqs(stream)
    with pytest.raises(FileNotFoundError):
        sysex.is_sqs(tmp_path / "absent.sqs")


def test_the_two_dialect_surface_is_public() -> None:
    for name in (
        "DIALECT_BANKED",
        "DIALECT_LISTED",
        "is_sqs",
        "split_frames_resync",
    ):
        assert name in sysex.__all__
