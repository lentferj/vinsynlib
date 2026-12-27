# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Z01: legacy API, conditional collisions, and import boundaries."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from vinsynlib import conformance as c


def test_conditional_table_has_exact_pairs() -> None:
    assert c.LIBRARY_CONDITIONAL_KEYS == (
        ("T", "cycle_kind"),
        ("d", "detail"),
        ("question_mark", "help"),
        ("B", "backup_library"),
        ("C", "clear_library"),
    )


def test_inherited_tuple_bindings_remain_supported() -> None:
    class Base:
        BINDINGS = c.LIBRARY_KEYS

    class Added(Base):
        BINDINGS = (("d", "detail"), ("M", "main_route"))

    assert not c.check_library_screen(Added, detail_provider=object())


def test_optional_remap_reports_both_directions_without_calling_callback() -> (
    None
):
    def callback(*_args: Any) -> None:
        raise AssertionError("conformance must never call device callbacks")

    class Remapped:
        BINDINGS = (*c.LIBRARY_KEYS, ("x", "detail"), ("d", "different"))

    issues = c.check_library_screen(Remapped, detail_provider=callback)
    assert "d is bound to different; the library binds it to detail" in issues
    assert "detail is not reachable from d; it is bound to x" in issues


def test_imports_stay_without_textual_or_ui() -> None:
    path = Path(c.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    assert not any(
        name.startswith("textual") or ".ui" in name or name.startswith("ui")
        for name in names
    )
