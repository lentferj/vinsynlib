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

"""The ``db-*`` flags, their policy and their row selection.

The flags are the part of the library that meets a command line, so the
tests check both ends: that argparse asks exactly the family's questions in
the family's order, and that the resulting namespace becomes the same
policy and filter a browser would have chosen. The mutually exclusive pairs
are checked as argparse errors, not as a later validation.
"""

from __future__ import annotations

import argparse
from dataclasses import FrozenInstanceError

import pytest

from vinsynlib.syxdb import (
    DuplicatePolicy,
    SelectionFilter,
    SyxRecord,
    add_cli,
    policy_of,
    selection_of,
)


def _parser(*, selection: bool = True) -> argparse.ArgumentParser:
    """A bare parser with the library's flags on it."""
    parser = argparse.ArgumentParser(prog="tool")
    add_cli(parser, selection=selection)
    return parser


def _action(parser: argparse.ArgumentParser, flag: str) -> argparse.Action:
    """The argparse action for one option string."""
    return next(
        action for action in parser._actions if flag in action.option_strings
    )


def _has(parser: argparse.ArgumentParser, flag: str) -> bool:
    """Whether one option string is on the parser at all."""
    return any(flag in action.option_strings for action in parser._actions)


def _help(action: argparse.Action) -> str:
    """The help as argparse prints it, with a doubled percent undone."""
    return (action.help or "").replace("%%", "%")


def _record(
    *,
    name: str = "Warm Pad",
    favourite: bool = False,
    rating: int = 0,
    tags: str = "",
    note: str = "",
) -> SyxRecord:
    """A row with just enough content to exercise the row filters."""
    return SyxRecord(
        id=1,
        kind="patch",
        record=b"NAME",
        name=name,
        name_key=name.lower(),
        sound_digest="sound",
        extra_digest="",
        full_digest="full",
        source_kind="",
        source_path="",
        source_slot=None,
        source_label="",
        imported_at=0.0,
        favourite=favourite,
        rating=rating,
        tags=tags,
        note=note,
        active=True,
    )


# --- parser wiring -----------------------------------------------------------


def test_every_flag_is_added_in_family_order() -> None:
    options = [
        option
        for action in _parser()._actions
        for option in action.option_strings
    ]
    assert options == [
        "-h",
        "--help",
        "--db",
        "--dry-run",
        "--no-dupe-check",
        "--discard-full",
        "--discard-sound",
        "--search",
        "--favs",
        "--non-favs",
        "--rating-at-least",
        "--rating-exactly",
    ]


@pytest.mark.parametrize(
    ("flag", "metavar", "text"),
    [
        (
            "--db",
            "PATH",
            "the library file, instead of the default beside the favourites "
            "database",
        ),
        (
            "--dry-run",
            None,
            "list what would be inserted, and insert nothing; creates no "
            "library file",
        ),
        (
            "--no-dupe-check",
            None,
            "insert every source record, never checking for duplicates",
        ),
        (
            "--discard-full",
            None,
            "silently skip records that are 100% duplicates",
        ),
        (
            "--discard-sound",
            None,
            "silently skip records that duplicate the sound, FX included "
            "or not",
        ),
        (
            "--search",
            "RE",
            "show only records whose name matches RE, case-insensitively "
            "unless the pattern says otherwise (?-i:...)",
        ),
        ("--favs", None, "only favourites"),
        ("--non-favs", None, "only non-favourites"),
        (
            "--rating-at-least",
            "0-5",
            "only rows rated this many stars or more",
        ),
        (
            "--rating-exactly",
            "0-5",
            "only rows rated exactly this many stars",
        ),
    ],
)
def test_flags_carry_their_metavar_and_help(
    flag: str, metavar: str | None, text: str
) -> None:
    action = _action(_parser(), flag)
    assert _help(action) == text
    assert action.metavar == metavar


def test_help_prints_the_percent_once() -> None:
    """argparse interpolates help strings; the wording must still survive."""
    help_text = _parser().format_help()
    assert "silently skip records that are 100% duplicates" in help_text
    assert "100%%" not in help_text


def test_rating_flags_take_integers() -> None:
    parser = _parser()
    assert _action(parser, "--rating-at-least").type is int
    assert _action(parser, "--rating-exactly").type is int


def test_policy_flags_share_one_destination() -> None:
    actions = [
        _action(_parser(), flag)
        for flag in ("--no-dupe-check", "--discard-full", "--discard-sound")
    ]
    assert {action.dest for action in actions} == {"dupe_policy"}
    assert {action.const for action in actions} == {
        "bypass",
        "discard-full",
        "discard-sound",
    }


def test_omitted_flags_have_quiet_defaults() -> None:
    args = _parser().parse_args([])
    assert args.db is None
    assert args.dry_run is False
    assert args.dupe_policy is None
    assert args.search is None
    assert args.favs is False
    assert args.non_favs is False
    assert args.rating_at_least is None
    assert args.rating_exactly is None


def test_dry_run_defaults_to_present() -> None:
    """The default is the family's historical spelling: --dry-run is on."""
    parser = _parser()
    assert "--dry-run" in parser.format_help()
    assert parser.parse_args([]).dry_run is False


def test_dry_run_false_omits_the_flag_entirely() -> None:
    """A capture has no dry run: no flag, no help line, no attribute.

    An accepted-and-ignored flag would lie about what the command did,
    which is exactly what add_cli refuses to ship; so the flag is not
    there at all, and the namespace says nothing about it.
    """
    parser = argparse.ArgumentParser(prog="tool")
    add_cli(parser, dry_run=False)
    help_text = parser.format_help()
    for flag in ("--dry-run", "insert nothing"):
        assert flag not in help_text
    args = parser.parse_args([])
    assert not hasattr(args, "dry_run")


def test_selection_false_leaves_the_filters_off() -> None:
    parser = _parser(selection=False)
    help_text = parser.format_help()
    for flag in (
        "--search",
        "--favs",
        "--non-favs",
        "--rating-at-least",
        "--rating-exactly",
    ):
        assert flag not in help_text
    assert selection_of(parser.parse_args([])) == SelectionFilter()


# --- the four knobs ----------------------------------------------------------


#: Every flag ``add_cli`` can emit, mapped to the destination a parsed
#: namespace carries it in. The order of the keys is the family's
#: canonical flag order: ``--db``, ``--dry-run``, the policy trio, the
#: selection block.
_FLAGS = {
    "--db": "db",
    "--dry-run": "dry_run",
    "--no-dupe-check": "dupe_policy",
    "--discard-full": "dupe_policy",
    "--discard-sound": "dupe_policy",
    "--search": "search",
    "--favs": "favs",
    "--non-favs": "non_favs",
    "--rating-at-least": "rating_at_least",
    "--rating-exactly": "rating_exactly",
}

_DB = ["--db"]
_DRY_RUN = ["--dry-run"]
_POLICY = ["--no-dupe-check", "--discard-full", "--discard-sound"]
_SELECTION = [
    "--search",
    "--favs",
    "--non-favs",
    "--rating-at-least",
    "--rating-exactly",
]


@pytest.mark.parametrize(
    ("knobs", "expected"),
    [
        ({}, _DB + _DRY_RUN + _POLICY + _SELECTION),
        ({"selection": False}, _DB + _DRY_RUN + _POLICY),
        ({"dry_run": False}, _DB + _POLICY + _SELECTION),
        ({"policy": False}, _DB + _DRY_RUN + _SELECTION),
        # selection=True is the default; kept to state the combination.
        ({"policy": False, "selection": True}, _DB + _DRY_RUN + _SELECTION),
        ({"policy": False, "dry_run": False}, _DB + _SELECTION),
    ],
)
def test_the_knobs_pick_exactly_the_flags_emitted(
    knobs: dict[str, bool], expected: list[str]
) -> None:
    """Each knob decides its own block; ``--db`` is the one unconditional.

    A turned-off knob takes its block off the parser entirely -- no flag,
    no help line, and no attribute left on a parsed namespace, because a
    namespace that carried the attribute would tempt a caller into
    reading a question the command never asked.
    """
    parser = argparse.ArgumentParser(prog="tool")
    add_cli(parser, **knobs)  # type: ignore[arg-type]
    assert [flag for flag in _FLAGS if _has(parser, flag)] == expected
    args = parser.parse_args([])
    for flag, dest in _FLAGS.items():
        if flag in expected:
            assert hasattr(args, dest)
        else:
            assert not hasattr(args, dest)


def test_policy_false_makes_room_for_a_consumer_dry_run() -> None:
    """db-send's case: the command owns a --dry-run of its own.

    The send's ``--dry-run`` means "print the plan, store nothing", not
    the import's "insert nothing" -- different questions, so the shared
    flag cannot be hung beside it. Before the policy knob that left a
    send choosing between a collision at parser build and forgoing the
    shared group it does want; with both knobs off, the parser builds
    with the consumer's flag beside the selection block, and the wording
    that survives is the consumer's own.
    """
    parser = argparse.ArgumentParser(prog="db-send")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="print the plan, store nothing",
    )
    add_cli(parser, policy=False, dry_run=False)
    args = parser.parse_args(["--dry-run", "--favs"])
    assert args.dry_run is True
    assert args.favs is True
    assert not hasattr(args, "dupe_policy")
    # A namespace from a parser without the trio still asks per hit.
    assert policy_of(args) is DuplicatePolicy.PER_HIT
    help_text = parser.format_help()
    assert "print the plan, store nothing" in help_text
    assert "insert nothing" not in help_text


# --- policy_of ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], DuplicatePolicy.PER_HIT),
        (["--no-dupe-check"], DuplicatePolicy.BYPASS),
        (["--discard-full"], DuplicatePolicy.DISCARD_FULL),
        (["--discard-sound"], DuplicatePolicy.DISCARD_SOUND),
    ],
)
def test_policy_of_maps_each_flag(
    argv: list[str], expected: DuplicatePolicy
) -> None:
    assert policy_of(_parser().parse_args(argv)) is expected


def test_policy_of_without_the_flags_at_all() -> None:
    """A namespace from a parser that never had them still asks per hit."""
    assert policy_of(argparse.Namespace()) is DuplicatePolicy.PER_HIT


def _alias_parser() -> argparse.ArgumentParser:
    """A parser carrying an adopter's ``--discard`` alias of the full tier."""
    parser = argparse.ArgumentParser(prog="tool")
    add_cli(
        parser,
        selection=False,
        policy_aliases=[(("--discard",), DuplicatePolicy.DISCARD_FULL)],
    )
    return parser


def test_policy_alias_selects_its_target_policy() -> None:
    """A script's old spelling still means the tier it named."""
    args = _alias_parser().parse_args(["--discard"])
    assert policy_of(args) is DuplicatePolicy.DISCARD_FULL


def test_policy_alias_help_names_the_canonical_flag() -> None:
    action = _action(_alias_parser(), "--discard")
    assert _help(action).startswith("alias of --discard-full:")
    assert "100% duplicates" in _help(action)


@pytest.mark.parametrize(
    "argv",
    [
        ["--discard", "--no-dupe-check"],
        ["--discard", "--discard-sound"],
        ["--discard", "--discard-full"],
        ["--discard-full", "--discard"],
    ],
)
def test_policy_alias_joins_the_one_mutex_group(argv: list[str]) -> None:
    """Two policies are an argparse error, never last-flag-wins."""
    with pytest.raises(SystemExit) as exc:
        _alias_parser().parse_args(argv)
    assert exc.value.code == 2


def test_policy_aliases_without_a_policy_block_are_refused() -> None:
    """An accepted-and-ignored alias is the trap the parameter closes."""
    parser = argparse.ArgumentParser(prog="tool")
    with pytest.raises(ValueError, match="need a policy block"):
        add_cli(
            parser,
            policy=False,
            policy_aliases=[(("--discard",), DuplicatePolicy.DISCARD_FULL)],
        )


@pytest.mark.parametrize(
    "argv",
    [
        ["--no-dupe-check", "--discard-full"],
        ["--no-dupe-check", "--discard-sound"],
        ["--discard-full", "--discard-sound"],
    ],
)
def test_conflicting_policies_are_an_argparse_error(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["--favs", "--non-favs"],
        ["--rating-at-least", "3", "--rating-exactly", "4"],
    ],
)
def test_conflicting_selection_flags_are_an_argparse_error(
    argv: list[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(argv)
    assert exc.value.code == 2


# --- selection_of ------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], SelectionFilter()),
        (["--search", "Bass"], SelectionFilter(search="Bass")),
        (["--favs"], SelectionFilter(favs=True)),
        (["--non-favs"], SelectionFilter(favs=False)),
        (
            ["--rating-at-least", "4"],
            SelectionFilter(rating_at_least=4),
        ),
        (
            ["--rating-exactly", "0"],
            SelectionFilter(rating_equal=0),
        ),
        (
            ["--search", "pad", "--favs", "--rating-at-least", "3"],
            SelectionFilter(search="pad", favs=True, rating_at_least=3),
        ),
    ],
)
def test_selection_of_round_trip(
    argv: list[str], expected: SelectionFilter
) -> None:
    assert selection_of(_parser().parse_args(argv)) == expected


def test_selection_filter_is_frozen() -> None:
    selection = SelectionFilter(search="pad")
    with pytest.raises(FrozenInstanceError):
        selection.search = "lead"  # type: ignore[misc]


# --- SelectionFilter.matches -------------------------------------------------


@pytest.mark.parametrize("name", ["Warm Pad", "lead bass", ""])
def test_an_empty_filter_matches_every_row(name: str) -> None:
    assert SelectionFilter().matches(_record(name=name))


@pytest.mark.parametrize(
    ("pattern", "name", "expected"),
    [
        ("pad", "Warm Pad", True),
        ("WARM", "Warm Pad", True),
        ("warm pad", "Warm Pad", True),
        ("Warm", "warm pad", True),
        ("^Warm", "Warm Pad", True),
        ("^Pad", "Warm Pad", False),
        ("Pad$", "Warm Pad", True),
        ("Bell$", "Warm Pad", False),
        ("pad|bell", "Cold Bell", True),
        ("^warm.*pad$", "Warm Pad", True),
        ("w.rm", "Warm Pad", True),
        ("warm pad ", "Warm Pad", False),
        # The opt-out the help text names: the group says its own case.
        ("(?-i:warm)", "Warm Pad", False),
        ("(?-i:Warm)", "Warm Pad", True),
    ],
)
def test_search_is_a_case_insensitive_regex_on_the_name(
    pattern: str, name: str, expected: bool
) -> None:
    selection = SelectionFilter(search=pattern)
    assert selection.matches(_record(name=name)) is expected


def test_an_empty_search_matches_every_name() -> None:
    """The empty pattern is the no-filter answer, not an invalid one."""
    assert SelectionFilter().matches(_record(name=""))
    assert selection_of(_parser().parse_args(["--search", ""])).matches(
        _record(name="anything")
    )


@pytest.mark.parametrize(
    ("pattern", "why"),
    [
        ("(", "unterminated subpattern"),
        ("*", "nothing to repeat"),
    ],
)
def test_an_invalid_pattern_is_refused_by_selection_of(
    pattern: str, why: str
) -> None:
    with pytest.raises(ValueError, match="regular expression") as exc:
        selection_of(_parser().parse_args(["--search", pattern]))
    # The store's refusal shape, so the family's one error line is one
    # shape whoever compiled the pattern.
    assert f"{pattern!r} is not a valid regular expression" in str(exc.value)
    assert why in str(exc.value)


def test_an_invalid_pattern_is_refused_at_construction() -> None:
    """Direct construction gets the same refusal, not a later failure."""
    with pytest.raises(ValueError, match="regular expression"):
        SelectionFilter(search="(")


def test_a_refused_filter_leaves_the_run_untouched() -> None:
    """A command that builds its filter first touches no rows at all.

    The refusal comes from construction, before any row is read and any
    row is deleted; there is no partly-filtered middle state to leak.
    """
    rows = [_record(name="Warm Pad"), _record(name="Cold Bell")]
    deleted: list[int] = []
    with pytest.raises(ValueError, match="regular expression"):
        selection = selection_of(_parser().parse_args(["--search", "("]))
        deleted.extend(row.id for row in rows if selection.matches(row))
    assert deleted == []
    assert [row.name for row in rows] == ["Warm Pad", "Cold Bell"]


def test_search_does_not_look_at_tags_or_notes() -> None:
    record = _record(tags="bass heavy", note="mentions lead")
    assert not SelectionFilter(search="bass").matches(record)
    assert not SelectionFilter(search="lead").matches(record)
    assert SelectionFilter(search="pad").matches(record)


@pytest.mark.parametrize(
    ("favs", "favourite", "expected"),
    [
        (None, False, True),
        (None, True, True),
        (True, True, True),
        (True, False, False),
        (False, False, True),
        (False, True, False),
    ],
)
def test_favourite_filter_is_three_way(
    favs: bool | None, favourite: bool, expected: bool
) -> None:
    assert (
        SelectionFilter(favs=favs).matches(_record(favourite=favourite))
        is expected
    )


@pytest.mark.parametrize(
    ("minimum", "rating", "expected"),
    [
        (None, 0, True),
        (0, 0, True),
        (3, 2, False),
        (3, 3, True),
        (3, 5, True),
    ],
)
def test_rating_at_least(
    minimum: int | None, rating: int, expected: bool
) -> None:
    assert (
        SelectionFilter(rating_at_least=minimum).matches(
            _record(rating=rating)
        )
        is expected
    )


@pytest.mark.parametrize(
    ("exact", "rating", "expected"),
    [
        (None, 0, True),
        (0, 0, True),
        (0, 4, False),
        (4, 4, True),
        (4, 5, False),
    ],
)
def test_rating_exactly(
    exact: int | None, rating: int, expected: bool
) -> None:
    assert (
        SelectionFilter(rating_equal=exact).matches(_record(rating=rating))
        is expected
    )


@pytest.mark.parametrize(
    ("name", "favourite", "rating", "expected"),
    [
        ("Warm Pad", True, 4, True),
        ("Cold Bell", True, 4, False),
        ("Warm Pad", False, 4, False),
        ("Warm Pad", True, 3, False),
        ("Warm Pad", True, 5, False),
    ],
)
def test_every_question_must_be_answered(
    name: str, favourite: bool, rating: int, expected: bool
) -> None:
    selection = SelectionFilter(
        search="pad", favs=True, rating_at_least=3, rating_equal=4
    )
    record = _record(name=name, favourite=favourite, rating=rating)
    assert selection.matches(record) is expected
