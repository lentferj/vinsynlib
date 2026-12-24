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

"""The legend's hint cap: trimmed by default, refused when strict."""

from __future__ import annotations

import pytest

from vinsynlib.ui import hints

TWELVE = tuple(f"{n} hint{n}" for n in range(12))


def test_a_short_legend_is_kept_whole() -> None:
    assert hints.enforce_cap(TWELVE[:3]) == TWELVE[:3]
    assert hints.enforce_cap(TWELVE[:10]) == TWELVE[:10]


def test_a_long_legend_is_trimmed_to_the_cap() -> None:
    assert hints.enforce_cap(TWELVE) == TWELVE[:10]
    assert hints.enforce_cap(TWELVE, cap=4) == TWELVE[:4]


def test_strict_refuses_instead_of_trimming() -> None:
    with pytest.raises(hints.LegendCapExceeded, match="12 hints, cap is 10"):
        hints.enforce_cap(TWELVE, strict=True)


def test_the_legend_widget_caps_at_construction() -> None:
    legend = hints.Legend(TWELVE, cap=5)
    assert isinstance(legend, hints.KeyHints)
    assert legend.blocks == TWELVE[:5]
    assert legend.cap == 5
    with pytest.raises(hints.LegendCapExceeded):
        hints.Legend(TWELVE, cap=5, strict=True)
