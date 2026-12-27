# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Z01: mandatory and conditional keys without needing a UI."""

from __future__ import annotations

from typing import Any

import pytest

from vinsynlib import conformance as c


def screen(bindings: list[tuple[str, str]]) -> type:
    return type("Screen", (), {"BINDINGS": bindings})


def test_new_mandatory_keys_are_not_optional() -> None:
    for pair in (
        ("H", "toggle_hide"),
        ("home", "cursor_home"),
        ("end", "cursor_end"),
    ):
        assert pair in c.LIBRARY_KEYS
        have = [b for b in c.LIBRARY_KEYS if b != pair]
        problems = c.check_library_screen(screen(have))
        assert (
            f"{pair[0]} is not bound; the library binds it to {pair[1]}"
            in problems
        )


@pytest.mark.parametrize(
    ("option", "value", "key", "action"),
    [
        ("kind_cycle", (), "T", "cycle_kind"),
        ("detail_provider", object(), "d", "detail"),
        ("help_sections", (), "question_mark", "help"),
        ("backup_dir", object(), "B", "backup_library"),
    ],
)
def test_optional_keys_only_required_when_requested(
    option: str, value: Any, key: str, action: str
) -> None:
    base = list(c.LIBRARY_KEYS)
    cls = screen(base)
    assert c.check_library_screen(cls) == []
    absent: dict[str, Any] = {option: None}
    assert c.check_library_screen(cls, **absent) == []
    issues = c.check_library_screen(cls, **{option: value})
    assert f"{key} is not bound; the library binds it to {action}" in issues
    assert any(f"{action} is not reachable from {key}" in p for p in issues)
    assert not c.check_library_screen(
        screen([*base, (key, action)]), **{option: value}
    )


def test_clear_needs_sidecars_and_destination_including_empty_tuple() -> None:
    bindings = [*c.LIBRARY_KEYS, ("B", "backup_library")]
    cls = screen(bindings)
    assert not c.check_library_screen(cls, clear_sidecars=())
    assert not c.check_library_screen(cls, backup_dir=object())
    issues = c.check_library_screen(
        cls, backup_dir=object(), clear_sidecars=()
    )
    assert any("C is not bound" in p for p in issues)
    assert not c.check_library_screen(
        screen([*bindings, ("C", "clear_library")]),
        backup_dir=object(),
        clear_sidecars=(),
    )


def test_auto_preview_permission_can_disable_requirement() -> None:
    cls = screen([b for b in c.LIBRARY_KEYS if b[0] != "a"])
    assert c.check_library_screen(cls)
    assert c.check_library_screen(cls, auto_preview=False) == []
