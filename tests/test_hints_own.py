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

"""Extra checks for the legend's hint cap."""

from __future__ import annotations

import pytest

from vinsynlib.keys import CANONICAL_LEGEND
from vinsynlib.ui import hints

TWELVE = tuple(f"{n} hint{n}" for n in range(12))


def test_exports_are_exact() -> None:
    assert hints.__all__ == [
        "KeyHints",
        "Legend",
        "LegendCapExceeded",
        "enforce_cap",
        "wrap_blocks",
    ]


def test_enforce_cap_takes_any_iterable() -> None:
    assert hints.enforce_cap(iter(TWELVE), cap=3) == TWELVE[:3]


def test_strict_accepts_a_legend_at_the_cap() -> None:
    assert hints.enforce_cap(TWELVE[:10], strict=True) == TWELVE[:10]


def test_cap_exceeded_is_a_value_error() -> None:
    assert issubclass(hints.LegendCapExceeded, ValueError)


def test_legend_without_blocks_uses_the_canonical_legend_untrimmed() -> None:
    legend = hints.Legend()
    assert len(CANONICAL_LEGEND) > 10
    assert legend.blocks == CANONICAL_LEGEND
    assert legend.cap == 10


def test_legend_forwards_textual_kwargs() -> None:
    assert hints.Legend(TWELVE, cap=4, id="cap").id == "cap"


def test_legend_strict_default_cap() -> None:
    with pytest.raises(hints.LegendCapExceeded, match="12 hints, cap is 10"):
        hints.Legend(TWELVE, strict=True)
