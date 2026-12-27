# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent optional-action edges; no acceptance-module imports."""

from __future__ import annotations

from typing import Any

import pytest
from textual.app import App
from textual.widgets import Static

from vinsynlib.ui.help import HelpModal
from vinsynlib.ui.library import KEY_HINTS, LibraryScreen


class Store:
    def list_records(self, **filters: Any) -> list[Any]:
        return []


@pytest.mark.parametrize(
    ("action", "message"),
    [
        ("cycle_kind", "no kind cycle"),
        ("detail", "no detail provider"),
        ("help", "no help sections"),
    ],
)
async def test_unwired_direct_action_and_busy(
    action: str, message: str
) -> None:
    screen = LibraryScreen(Store())
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert screen.check_action(action, ()) is False
        getattr(screen, f"action_{action}")()
        status = screen.query_one("#library-status", Static)
        assert str(status.render()) == message
        assert status.has_class("refused")
        screen._chain_live = True
        getattr(screen, f"action_{action}")()
        assert "busy" in str(status.render())
        screen._chain_live = False


async def test_empty_help_wired_but_empty_kinds_unwired() -> None:
    screen = LibraryScreen(Store(), kind_cycle=(), help_sections=())
    assert screen.check_action("cycle_kind", ()) is False
    assert screen.check_action("help", ()) is True
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_help()
        await pilot.pause()
        assert isinstance(pilot.app.screen, HelpModal)


async def test_provider_failure_does_not_open_modal() -> None:
    class Screen(LibraryScreen):
        def selected_record(self) -> Any:
            return object()

    def detail(row: Any) -> list[str]:
        raise LookupError("decoder unavailable")

    screen = Screen(Store(), detail_provider=detail)
    async with App[None]().run_test() as pilot:
        await pilot.app.push_screen(screen)
        await pilot.pause()
        screen.action_detail()
        assert pilot.app.screen is screen
        status = screen.query_one("#library-status", Static)
        assert str(status.render()) == "detail refused: decoder unavailable"
        assert status.has_class("refused")


async def test_kind_cycle_is_copied_and_case_exact_with_wrapper() -> None:
    from types import SimpleNamespace

    class Rows(Store):
        def list_records(self, **filters: Any) -> list[Any]:
            assert "kind" not in filters
            return [SimpleNamespace(kind="A"), SimpleNamespace(kind="a")]

    kinds = ["A", "a"]

    class Screen(LibraryScreen):
        def _refill_keeping_place(self) -> None:
            self._rows = self.visible_records()

        def _say(self, message: str, *, refused: bool = False) -> None:
            pass

    screen = Screen(Rows(), kind_cycle=kinds)
    kinds.clear()
    # Avoid mounting skeletal rows; exercise cycle and wrapper postfilter.
    screen.action_cycle_kind()
    assert [r.kind for r in screen.visible_records()] == ["A"]
    screen.action_cycle_kind()
    assert [r.kind for r in screen.visible_records()] == ["a"]
    screen.action_cycle_kind()
    assert len(screen.visible_records()) == 2


def test_optional_hints_not_unconditionally_advertised() -> None:
    for prefix in ("T ", "d ", "? "):
        assert not any(hint.startswith(prefix) for hint in KEY_HINTS)
    priority = {
        binding.key: binding.priority for binding in LibraryScreen.BINDINGS
    }
    assert priority["home"] is True
    assert priority["end"] is True
