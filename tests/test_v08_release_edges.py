# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors

"""Z02: contractual details often lost from brief release summaries."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def text(name: str) -> str:
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())


def test_readme_documents_ownership_and_public_api() -> None:
    readme = text("README.md")
    for term in (
        "cursor_record",
        "selected_record",
        "visible_records",
        "refresh_title",
        "update_detail",
        "drop_row",
        "choose_policy",
        "current_rows",
        "display_name",
        "TABLE_ID",
        "TITLE_ID",
        "DETAIL_ID",
        "preview_request",
        "show_preview_result",
        "auto_previewer",
        "PREVIEW_UNVERIFIED",
        "allow_folder_import",
        "folder_import",
        "commit_units",
        "on_picked",
        "after_unit",
        "on_complete",
        "thread=False",
        "main thread",
        "per-hit",
        "three",
        "0.9",
    ):
        assert term in readme, term


def test_both_window_tables_and_cli_wording_exist() -> None:
    ux = text("docs/UX-SPEC.md")
    for term in (
        "### Library window (0.8.0)",
        "### Dedupe window (0.8.0)",
        "`H`",
        "`home`",
        "`end`",
        "`T`",
        "`d`",
        "`B`",
        "`C`",
        "CLEAR LIBRARY",
        "review",
        "already hidden",
        "dry",
        "record N hidden",
        "record N was already hidden",
        "record N restored",
        "record N was not hidden",
    ):
        assert term in ux, term
