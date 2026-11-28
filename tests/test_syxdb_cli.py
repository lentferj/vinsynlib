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
            "TEXT",
            "show only records whose name contains TEXT",
        ),
        ("--favs", None, "show only favourites"),
        ("--non-favs", None, "show only non-favourites"),
        (
            "--rating-at-least",
            "N",
            "show only records rated this many stars or more",
        ),
        (
            "--rating-exactly",
            "N",
            "show only records rated exactly this many stars",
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
            SelectionFilter(rating_exactly=0),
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
    ("needle", "expected"),
    [
        ("pad", True),
        ("WARM", True),
        ("warm pad", True),
        ("arm", True),
        ("Lead", False),
        ("warm pad ", False),
    ],
)
def test_search_is_a_case_insensitive_substring_of_the_name(
    needle: str, expected: bool
) -> None:
    assert SelectionFilter(search=needle).matches(_record()) is expected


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
        SelectionFilter(rating_exactly=exact).matches(_record(rating=rating))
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
        search="pad", favs=True, rating_at_least=3, rating_exactly=4
    )
    record = _record(name=name, favourite=favourite, rating=rating)
    assert selection.matches(record) is expected
