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

"""Duplicate policies, their decisions, and keep-or-revert.

The policy table is the part of import and capture that decides whether a
hit is stored, dropped or put to the user. It is exercised here against a
fixed list spanning all three tiers, because the remap rule depends on the
whole list and not on one hit: a single ROM-translated row must reach a
human even when its neighbours would have been discarded silently.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from vinsynlib.syxdb import (
    TIER_TEXT,
    Ask,
    Decision,
    DuplicatePolicy,
    ImportRun,
    Insert,
    KindSpec,
    Mask,
    RecordCodec,
    Skip,
    SyxLibrary,
    SyxMatch,
    SyxRecord,
    apply_policy,
)


def _match(record_id: int, tier: str, names_differ: bool = False) -> SyxMatch:
    """A match with just enough of a row to name it in a decision."""
    row = SyxRecord(
        id=record_id,
        kind="patch",
        record=b"NAME",
        name="Name",
        name_key="name",
        sound_digest="sound",
        extra_digest="extra",
        full_digest="full",
        source_kind="",
        source_path="",
        source_slot=None,
        source_label="",
        imported_at=0.0,
        favourite=False,
        rating=0,
        tags="",
        note="",
        active=True,
    )
    return SyxMatch(row=row, tier=tier, names_differ=names_differ)


#: Every tier in one list: a policy cannot pass by looking only at the hit
#: it happens to care about, and the remap sits between the two others.
MIXED = [
    _match(1, "fx-only"),
    _match(2, "remap"),
    _match(3, "full", names_differ=True),
]

#: The same shape without a ROM-translated hit, where an automatic policy
#: is allowed to discard.
SOUND_ONLY = [
    _match(1, "fx-only"),
    _match(2, "full", names_differ=True),
    _match(3, "fx-only"),
]


class PlainCodec(RecordCodec):
    """One 4-byte kind with no masked bits: a record is itself."""

    kinds = {"patch": KindSpec("patch", 4)}

    def name(self, record: bytes, kind: str) -> str:
        return record.decode("ascii", errors="replace")

    def sound_mask(self, kind: str) -> Mask:
        return Mask()


@pytest.fixture
def library() -> Iterator[SyxLibrary]:
    """An in-memory store so a revert never touches a user's library."""
    with SyxLibrary(":memory:", codec=PlainCodec()) as store:
        yield store


# --- policy table ------------------------------------------------------------


def test_tier_text_is_verbatim() -> None:
    assert TIER_TEXT == {
        "full": "100% duplicate (sound and FX identical)",
        "fx-only": "same sound, FX settings differ",
        "remap": "same program, sample references differ (unit ROM remap)",
    }


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        (DuplicatePolicy.BYPASS, Insert()),
        (DuplicatePolicy.DISCARD_FULL, Ask(MIXED)),
        (DuplicatePolicy.DISCARD_SOUND, Ask(MIXED)),
        (DuplicatePolicy.PER_HIT, Ask(MIXED)),
    ],
)
def test_remap_always_asks_under_every_policy(
    policy: DuplicatePolicy, expected: Decision
) -> None:
    """Bypass never looks; every checking policy must surface the remap."""
    assert apply_policy(MIXED, policy) == expected


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        (DuplicatePolicy.BYPASS, Insert()),
        (
            DuplicatePolicy.DISCARD_FULL,
            Skip(SOUND_ONLY[1], f"{TIER_TEXT['full']}; names differ"),
        ),
        (
            DuplicatePolicy.DISCARD_SOUND,
            Skip(SOUND_ONLY[0], TIER_TEXT["fx-only"]),
        ),
        (DuplicatePolicy.PER_HIT, Ask(SOUND_ONLY)),
    ],
)
def test_every_policy_without_a_remap_hit(
    policy: DuplicatePolicy, expected: Decision
) -> None:
    """Auto-discard skips only its own tiers and keeps the first such hit."""
    assert apply_policy(SOUND_ONLY, policy) == expected


@pytest.mark.parametrize("policy", list(DuplicatePolicy))
def test_no_matches_always_inserts(policy: DuplicatePolicy) -> None:
    assert apply_policy([], policy) == Insert()


@pytest.mark.parametrize("names_differ", [False, True])
@pytest.mark.parametrize("tier", ["full", "fx-only"])
def test_skip_reason_is_tier_text_plus_the_rename_warning(
    tier: str, names_differ: bool
) -> None:
    decision = apply_policy(
        [_match(7, tier, names_differ)], DuplicatePolicy.DISCARD_SOUND
    )
    assert isinstance(decision, Skip)
    expected = TIER_TEXT[tier]
    if names_differ:
        expected += "; names differ"
    assert decision.reason == expected
    assert decision.match.tier == tier
    assert decision.match.names_differ is names_differ


def test_ask_copies_the_match_list() -> None:
    """A later lookup reusing the list cannot rewrite an earlier decision."""
    matches = list(SOUND_ONLY)
    decision = apply_policy(matches, DuplicatePolicy.PER_HIT)
    assert isinstance(decision, Ask)
    matches.clear()
    assert decision.matches == SOUND_ONLY


def test_policies_accept_the_enum_values_from_the_cli() -> None:
    assert [policy.value for policy in DuplicatePolicy] == [
        "bypass",
        "discard-full",
        "discard-sound",
        "per-hit",
    ]


# --- import run --------------------------------------------------------------


def test_revert_removes_only_the_rows_this_run_inserted(
    library: SyxLibrary,
) -> None:
    before = [
        library.insert_record(b"OLD1", kind="patch"),
        library.insert_record(b"OLD2", kind="patch"),
    ]
    run = ImportRun()
    during = [
        library.insert_record(b"NEW1", kind="patch"),
        library.insert_record(b"NEW2", kind="patch"),
    ]
    for record_id in during:
        rec = library.get(record_id)
        run.record_insert(rec.id, rec.full_digest)
    assert [rid for rid, _ in run.inserted_ids] == during

    assert run.revert(library) == 2
    assert [row.id for row in library.list_records()] == before
    for record_id in during:
        with pytest.raises(KeyError):
            library.get(record_id)


def test_revert_of_an_empty_run_removes_nothing(library: SyxLibrary) -> None:
    before = library.insert_record(b"OLD1", kind="patch")
    run = ImportRun()

    assert run.revert(library) == 0
    assert [row.id for row in library.list_records()] == [before]


def test_revert_is_idempotent(library: SyxLibrary) -> None:
    run = ImportRun()
    rid = library.insert_record(b"NEW1", kind="patch")
    rec = library.get(rid)
    run.record_insert(rec.id, rec.full_digest)

    assert run.revert(library) == 1
    assert run.inserted_ids == []
    assert run.revert(library) == 0


def test_revert_tolerates_a_row_deleted_outside_the_run(
    library: SyxLibrary,
) -> None:
    run = ImportRun()
    first = library.insert_record(b"NEW1", kind="patch")
    second = library.insert_record(b"NEW2", kind="patch")
    rec1 = library.get(first)
    rec2 = library.get(second)
    run.record_insert(rec1.id, rec1.full_digest)
    run.record_insert(rec2.id, rec2.full_digest)
    library.discard(first)

    assert run.revert(library) == 1
    assert library.list_records() == []


def test_revert_skips_row_with_changed_identity(library: SyxLibrary) -> None:
    run = ImportRun()
    rid = library.insert_record(b"NEW1", kind="patch")
    rec = library.get(rid)
    run.record_insert(rec.id, rec.full_digest)
    # edit the row bytes so identity (full_digest) changes
    library.set_record(rid, b"ZZ\x02X", kind="patch")
    assert run.revert(library) == 0
    # row still there with edited bytes
    assert library.get(rid).record == b"ZZ\x02X"


def test_revert_skips_recycled_id_replacement(library: SyxLibrary) -> None:
    """If another row reuses the same id, revert must not delete it."""
    run = ImportRun()
    rid1 = library.insert_record(b"NEW1", kind="patch")
    rec1 = library.get(rid1)
    run.record_insert(rec1.id, rec1.full_digest)
    # Remove the row outside the run.
    library.discard(rid1)
    # Insert a different row; in practice id reuse can happen for rowid tables
    # when the max was deleted. Force by inserting into the same id slot is not
    # directly possible via API, but try normal insert and if it reuses id, test holds.
    rid2 = library.insert_record(b"KEEP", kind="patch")
    # If ids differ, the scenario can't be forced via normal API in all cases,
    # but the identity check still protects: record had (rid1, digest1),
    # current row at rid1 is gone (KeyError) so skip — which is also safe.
    # The important regression is covered by identity-mismatch test above.
    if rid2 == rid1:
        assert run.revert(library) == 0
        assert library.get(rid2).record == b"KEEP"
    else:
        # Cannot reproduce same-id reuse via public API reliably; the
        # identity-mismatch test covers the core protection.
        assert run.revert(library) == 0
        assert {r.record for r in library.list_records()} == {b"KEEP"}


def test_run_keeps_the_decisions_it_reported() -> None:
    run = ImportRun()
    decision = apply_policy(SOUND_ONLY, DuplicatePolicy.DISCARD_FULL)
    assert isinstance(decision, Skip)
    run.skipped.append(decision)
    run.asked.append(Ask(MIXED))

    assert run.skipped == [decision]
    assert run.asked == [Ask(MIXED)]
    assert run.inserted_ids == []
