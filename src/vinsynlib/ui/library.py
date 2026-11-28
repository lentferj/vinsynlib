# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""The device adapters the library screen hands off to.

The screen owns the flow; the project owns the device. This module is the
seam between them, and nothing more: a bank of rows goes out, a preview
verdict comes back, and no MIDI is imported or performed here. Keeping the
seam as Protocols rather than a base class lets each instrument declare
only the capabilities it actually has. A read-mostly instrument such as
rxved can be a :class:`CaptureSource` and never implement :class:`Sender`
or :class:`Previewer` at all -- the screen asks before it offers a key,
instead of assuming a write path that the hardware does not have.

The hand-off is deliberately a frozen snapshot. The library never writes
to a device and a send never writes to the store; the project's own import
executor takes the bank from here with its usual gate, backup and
read-back verify. Rows carry the library's ``favourite`` and ``rating``
annotations, and the bank carries ``library_selection``, so a downstream
mapping screen may offer the same filters it would in the library while a
file import stays filter-free.

Preview outcomes are data, not a message string: a load that reads back
differently only in ROM-remap bits is a remap, not a mismatch, and a locked
write gate refuses before anything is sent. The caller decides what to
show; the adapter only says what happened and whether it auditioned.

Nothing in this module needs Textual. Importing the adapters must stay
cheap for a project that only reads patches.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = [
    "PREVIEW_FAILED",
    "PREVIEW_MISMATCH",
    "PREVIEW_REFUSED",
    "PREVIEW_REMAP",
    "PREVIEW_VERIFIED",
    "CaptureSource",
    "PreviewResult",
    "Previewer",
    "Sender",
    "SourceBank",
    "SourceRow",
]

#: The read-back matched the record byte for byte.
PREVIEW_VERIFIED = "verified"
#: The read-back differs only where the unit rewrites sample references.
PREVIEW_REMAP = "remap"
#: The read-back differs somewhere that matters.
PREVIEW_MISMATCH = "mismatch"
#: The write gate was locked; nothing was sent.
PREVIEW_REFUSED = "refused"
#: The exchange itself failed before a verdict could be reached.
PREVIEW_FAILED = "failed"


@dataclass(frozen=True)
class SourceRow:
    """One row of a send hand-off, copied out of the library.

    ``slot`` is the library's source slot when there is one; a row built
    from a file import may have none. The annotations travel with the
    bytes so the receiving screen can narrow a library selection without
    reaching back into the store.
    """

    name: str
    record: bytes
    kind: str
    slot: int | None = None
    favourite: bool = False
    rating: int = 0


@dataclass(frozen=True)
class SourceBank:
    """A labelled, immutable bank of rows handed to :class:`Sender`.

    ``library_selection`` says the rows came from the library rather than
    a file, so a downstream screen may offer the library's favourite and
    rating filters on this bank only.
    """

    label: str
    rows: tuple[SourceRow, ...] = ()
    library_selection: bool = False


@dataclass(frozen=True)
class PreviewResult:
    """What a preview did, as one of the module's outcome constants.

    ``detail`` carries the remap summary, the first differing offset, or
    the arming key that a refusal names. ``played`` records whether an
    audition actually happened, so a failed audition is not reported as
    a successful one.
    """

    outcome: str
    detail: str = ""
    played: bool = False


@runtime_checkable
class CaptureSource(Protocol):
    """Project-side capture: the device reads have already happened.

    The library calls this to learn what the project found, never to
    drive the exchange. ``items`` is ``(slot, name, record, kind)`` in
    device order; a read-mostly adapter may implement only this protocol.
    """

    def label(self) -> str: ...

    def items(self) -> list[tuple[int, str, bytes, str]]: ...


@runtime_checkable
class Sender(Protocol):
    """The project's whole write flow, gates included.

    A bank arrives as a frozen snapshot; this adapter decides how it is
    planned, backed up, written, verified and undone. Instruments with no
    write path simply do not implement this protocol.
    """

    def send(self, bank: SourceBank) -> None: ...


@runtime_checkable
class Previewer(Protocol):
    """Load, read back and classify a record without storing anything.

    The adapter owns the write-gate check and reports a
    :data:`PREVIEW_REFUSED` result when it is locked.
    """

    def preview(self, record: bytes, kind: str) -> PreviewResult: ...
