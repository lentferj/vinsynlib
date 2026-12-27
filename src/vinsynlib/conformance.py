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

"""The checks that keep the family one family.

Each function here answers one question and returns the problems it found
as a list of sentences, so a project's test can be the whole contract in a
dozen lines:

    from vinsynlib import conformance

    def test_the_family_contract():
        problems = (
            conformance.check_flags(build_parser(), required={"port", "demo"})
            + conformance.check_bindings(X5dedApp, channel=True)
            + conformance.check_legend(KEY_HINTS)
        )
        assert not problems, "\\n".join(problems)

Returning sentences rather than asserting is deliberate. A test that says
``--midi-channel is not a name this family uses; use --device-channel`` is
worth more than one that says ``False``.

What is checked, and why only these:

* **Flags.** The name, the help text and the old spelling all come from
  :mod:`vinsynlib.spec`, so a tool cannot quietly reword ``--scan`` or drop
  its alias without a test noticing.
* **Bindings.** The shared keys bind the shared actions. A tool that
  renames ``f`` has to say why, in its own test.
* **The library.** The shared browser binds the library's own keys, and
  none of them means something the family's browser already means on
  another key. A library that moves ``send`` off ``i`` breaks the promise
  that the same keypress does the same thing everywhere.
* **The legend.** The shared blocks appear, in the shared order, and the
  tool's own hints sit in the one place the family leaves room for them --
  because a legend is a promise about which keys work, and a promise that
  drifts is worse than no promise.
* **Terms.** The tool declared its vocabulary, and the words it uses for
  the concepts it has are the declared ones.

Not checked, deliberately: the hardware. Which bank byte selects what is
the instrument's business and the family's has no opinion.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import Any

from . import keys as keys_module
from . import spec
from .terms import FAMILY, Terminology

__all__ = [
    "LIBRARY_CONDITIONAL_KEYS",
    "LIBRARY_KEYS",
    "check_bindings",
    "check_flags",
    "check_legend",
    "check_library_screen",
    "check_terms",
]


def check_flags(
    parser: argparse.ArgumentParser,
    *,
    required: Sequence[str] = (),
    forbidden: Sequence[str] = (),
) -> list[str]:
    """Every required option present, worded the family's way.

    ``required`` names canonical flags from :data:`spec.CANONICAL_FLAGS`.
    A required flag that is missing, or present with help text that does not
    start with the family's help text, or present without its documented older
    spelling, is a problem.
    """
    problems: list[str] = []
    known = {action.dest: action for action in parser._actions}
    by_name = {f.name: f for f in spec.CANONICAL_FLAGS}

    for name in required:
        flag = by_name.get(name)
        if flag is None:
            problems.append(
                f"{name!r} is not a flag this family uses; have "
                f"{', '.join(sorted(by_name))}"
            )
            continue
        action = known.get(flag.name.replace("-", "_"))
        if action is None:
            problems.append(f"--{name} is missing")
            continue
        action_help = action.help or ""
        # The family's help, verbatim; the family's help plus a tool's own
        # sentence appended; or, for a tool with no settings cache, the
        # variant the spec declares for exactly that case. Nothing else -- a
        # shorter prefix is not accepted, so a tool cannot quietly drop half a
        # flag's help and still pass.
        accepted = [flag.help]
        if flag.help_without_config:
            accepted.append(flag.help_without_config)
        if not (action_help in accepted or action_help.startswith(flag.help)):
            problems.append(
                f"--{name} help text does not match the family's:\n"
                f"    family: {' or '.join(accepted)}\n"
                f"    here:   {action_help}"
            )
        present = set(action.option_strings)
        missing = set(flag.options()) - present
        if missing:
            problems.append(
                f"--{name} no longer accepts "
                f"{', '.join(sorted(missing))}; older command lines use it"
            )

    for name in forbidden:
        if name.replace("-", "_") in known:
            problems.append(f"--{name} should not be offered by this tool")

    return problems


def _bindings_of(app: Any) -> dict[str, str]:
    """``key -> action name`` as the runtime merge resolves them.

    Textual does not read a screen's own ``BINDINGS`` alone:
    ``DOMNode._merge_bindings`` walks the whole MRO, a subclass's entry
    winning per key, and a class that sets ``_inherit_bindings = False``
    cutting the inherited ones off below it. That walk is what runs when
    a key is pressed, so it is what the checks read -- a consumer screen
    that adds a key the documented way still runs every inherited one,
    and reporting those unbound would be a false positive against the
    app's own Pilot tests. The walk below is DOMNode's, minus the
    ``issubclass(base, DOMNode)`` guard, which would cost an import of
    Textual this module deliberately does not make: a class that never
    declared ``_inherit_bindings`` inherits ``True``, a plain fake in a
    test keeps working, and a plain mixin's bindings are judged like any
    other.

    Each entry of ``BINDINGS`` is read in both spellings ``BindingType``
    allows -- a ``Binding`` object, or a tuple of two or three strings
    (``key``, ``action``, an optional label Textual discards here) --
    because ``Binding.make_bindings`` unpacks the tuple the same way, key
    first and action second, and a consumer that declares the tuple
    spelling runs it at runtime all the same. The key is read as
    declared: Textual's further normalization in ``make_bindings``
    (splitting a comma-spelled compound key, renaming a lone ``*`` to
    ``asterisk``) is not replicated, for either spelling. Anything else a
    consumer might put in ``BINDINGS`` -- a tuple of the wrong length, a
    tuple of tuples -- is a ``BindingError`` Textual raises the moment
    the app builds its own ``BindingsMap``, not something this check can
    judge, and such entries are skipped rather than reported.
    """
    klass = app if isinstance(app, type) else type(app)
    out: dict[str, str] = {}
    for base in reversed(klass.__mro__):
        if not getattr(base, "_inherit_bindings", True):
            out.clear()
        for binding in base.__dict__.get("BINDINGS", []) or []:
            if isinstance(binding, tuple):
                if len(binding) not in (2, 3):
                    continue
                key = binding[0]
                action = binding[1]
            else:
                key = getattr(binding, "key", None)
                action = getattr(binding, "action", None)
            if key and isinstance(key, str) and isinstance(action, str):
                out[key] = action
    return out


def _shared(
    tier: str,
    *,
    favourites: bool,
    channel: bool,
    select: bool,
) -> list[keys_module.Key]:
    """The shared keys that apply to a tool with these concepts.

    One place decides what "applies" means, so that the key check and the
    action check cannot drift into disagreeing about which keys a tool is
    being asked about.
    """
    table = (
        keys_module.EDITOR_KEYS
        if tier == "editor"
        else keys_module.BROWSER_KEYS
    )
    if tier != "editor" and favourites:
        table = table + keys_module.FAVOURITE_KEYS

    wanted: list[keys_module.Key] = []
    for key in table:
        if key.key == "enter" and not select:
            continue
        if not channel and key.legend in ("[ ] channel", "c set channel"):
            continue
        wanted.append(key)
    return wanted


def check_bindings(
    app: Any,
    *,
    tier: str = "browser",
    favourites: bool = True,
    channel: bool = True,
    select: bool = True,
) -> list[str]:
    """The shared keys bind the shared actions, or say why not.

    The keyword flags mirror :func:`keys.legend`: a tool without a
    favourites store is not asked for ``f``.
    """
    have = _bindings_of(app)
    problems: list[str] = []

    # The key side: is the family's key bound to the family's action?
    shared = _shared(
        tier, favourites=favourites, channel=channel, select=select
    )
    for key in shared:
        action = have.get(key.key)
        if action is None:
            problems.append(
                f"{key.key} is not bound; the family binds it to {key.action}"
            )
        elif action != key.action:
            problems.append(
                f"{key.key} is bound to {action}; the family binds it to "
                f"{key.action}"
            )

    # The action side: where did each family action actually go? A key that
    # has been *renamed* -- f moved to a -- leaves every family key unbound,
    # and checking only the keys would report a list of unbound keys and say
    # nothing about where the action went.
    where: dict[str, list[str]] = {}
    for app_key, action in have.items():
        where.setdefault(action, []).append(app_key)
    for key in shared:
        if key.key in where.get(key.action, []):
            continue
        elsewhere = ", ".join(sorted(where.get(key.action, []))) or "nothing"
        problems.append(
            f"{key.action} is not reachable from {key.key}; it is bound to "
            f"{elsewhere}"
        )
    return problems


#: The shared library browser's bindings, in ``BINDINGS`` order. These are
#: Textual binding names -- ``asterisk`` and ``slash`` are what a binding
#: declares, even though the legend prints ``*`` and ``/``. ``escape`` and
#: ``q`` are deliberately absent: closing a modal is Textual's business and
#: every screen is free to spell it its own way. Kept here rather than
#: imported from :mod:`vinsynlib.ui.library` so a tool with no terminal UI
#: can still run the conformance checks without the ``ui`` extra.
#:
#: This is the stricter 0.8 contract: the shared library screen binds
#: these keys by class declaration, but a capability can be disabled at
#: runtime (for example a hidden store may drop ``H``). The check reads
#: the class's static bindings, not a running instance.
LIBRARY_KEYS: tuple[tuple[str, str], ...] = (
    ("f", "toggle_favourite"),
    ("asterisk", "set_rating"),
    ("t", "edit_tags"),
    ("n", "edit_note"),
    ("slash", "search"),
    ("V", "rating_filter"),
    ("v", "cycle_view"),
    ("s", "cycle_sort"),
    ("w", "toggle_write_gate"),
    ("I", "import"),
    ("c", "capture"),
    ("D", "dedupe"),
    ("i", "send"),
    ("l", "preview"),
    ("a", "toggle_auto_preview"),
    ("p", "toggle_auto_play"),
    ("E", "erase"),
    ("H", "toggle_hide"),
    ("home", "cursor_home"),
    ("end", "cursor_end"),
)

#: Library keys that are required only when the matching constructor
#: feature is requested. Each entry is ``(key, action)`` in the same form
#: as :data:`LIBRARY_KEYS`. ``C`` is only required when both the
#: ``clear_sidecars`` and ``backup_dir`` features are requested.
LIBRARY_CONDITIONAL_KEYS: tuple[tuple[str, str], ...] = (
    ("T", "cycle_kind"),
    ("d", "detail"),
    ("question_mark", "help"),
    ("B", "backup_library"),
    ("C", "clear_library"),
)


def _library_collisions(
    have: dict[str, str],
    library_keys: tuple[tuple[str, str], ...] = LIBRARY_KEYS,
) -> list[str]:
    """Keys that make one action mean something in two tables at once."""
    family = _shared("browser", favourites=True, channel=True, select=True)
    family_by_action = {key.action: key.key for key in family}
    family_by_key = {key.key for key in family}
    library_by_action = {action: key for key, action in library_keys}
    library_by_key = {key for key, _ in library_keys}

    problems: list[str] = []
    for screen_key, bound_action in have.items():
        family_key = family_by_action.get(bound_action)
        library_key = library_by_action.get(bound_action)
        owners: list[str] = []
        if screen_key in library_by_key and family_key not in (
            None,
            screen_key,
        ):
            owners.append(f"the family binds {bound_action} to {family_key}")
        if screen_key in family_by_key and library_key not in (
            None,
            screen_key,
        ):
            owners.append(f"the library binds {bound_action} to {library_key}")
        if owners:
            problems.append(
                f"{screen_key} collides with a shared key: it is bound to "
                f"{bound_action}, while " + " and ".join(owners)
            )
    return problems


def check_library_screen(  # noqa: PLR0913, C901 -- one kwarg per feature
    screen_class: Any,
    *,
    kind_cycle: Sequence[str] | None = None,
    detail_provider: Any = None,
    help_sections: Any = None,
    backup_dir: Any = None,
    clear_sidecars: Sequence[Any] | None = None,
    auto_preview: bool = True,
) -> list[str]:
    """The library's keys bind the library's actions, or say why not.

    A consumer's screen inherits these bindings and may add its own. What it
    may not do is take a shared key for something else, or move a shared
    action onto another key: the library is the one place where every tool
    claims to behave the same, so a keypress that means ``send`` here and
    ``capture`` there is a promise broken.

    This is the stricter 0.8 contract. The check reads the class's static
    bindings (the MRO/tuple and ``Binding`` declarations, via the same walk
    Textual resolves at runtime), not a running instance: a runtime
    capability can still disable a key. Optional keys are required only when
    the matching constructor feature is requested; pass the same optional
    values used when constructing the screen. ``auto_preview=False``
    permits the ``a``/``toggle_auto_preview`` binding to be absent.

    ``kind_cycle``, ``detail_provider``, ``help_sections`` and ``backup_dir``
    respectively require ``T``/``cycle_kind``, ``d``/``detail``,
    ``question_mark``/``help`` and ``B``/``backup_library``. ``C``/
    ``clear_library`` is required only when both ``clear_sidecars`` and
    ``backup_dir`` are not None. Empty tuples are provided values, not
    absence. The option objects are never called or instantiated.

    Collisions use the same family table as :func:`check_bindings` and the
    union of mandatory and conditional library keys. A key and an action
    that agree on both sides are not a collision -- ``t`` means tags in the
    browser and in the library -- so the check reports an action that
    belongs to one table being reached from a key that belongs to the other.
    That is the drift a subclass can introduce without ever dropping a
    shared key. Unrelated additional consumer keys are not flagged.

    Example::

        problems = check_library_screen(MyScreen, detail_provider=my_detail)
    """
    have = _bindings_of(screen_class)
    problems: list[str] = []

    required: list[tuple[str, str]] = [
        pair for pair in LIBRARY_KEYS if auto_preview or pair[0] != "a"
    ]
    conditional: list[tuple[str, str]] = []
    if kind_cycle is not None:
        conditional.append(("T", "cycle_kind"))
    if detail_provider is not None:
        conditional.append(("d", "detail"))
    if help_sections is not None:
        conditional.append(("question_mark", "help"))
    if backup_dir is not None:
        conditional.append(("B", "backup_library"))
        if clear_sidecars is not None:
            conditional.append(("C", "clear_library"))
    required.extend(conditional)

    for key, action in required:
        bound = have.get(key)
        if bound is None:
            problems.append(
                f"{key} is not bound; the library binds it to {action}"
            )
        elif bound != action:
            problems.append(
                f"{key} is bound to {bound}; the library binds it to {action}"
            )

    # The action side, as in `check_bindings`: a renamed key leaves the
    # shared action unbound, and saying where it went is the useful part.
    where: dict[str, list[str]] = {}
    for screen_key, bound_action in have.items():
        where.setdefault(bound_action, []).append(screen_key)
    for key, action in required:
        if key in where.get(action, []):
            continue
        elsewhere = ", ".join(sorted(where.get(action, []))) or "nothing"
        problems.append(
            f"{action} is not reachable from {key}; it is bound to {elsewhere}"
        )

    problems.extend(
        _library_collisions(
            have, tuple(LIBRARY_KEYS + LIBRARY_CONDITIONAL_KEYS)
        )
    )
    return problems


def check_legend(
    blocks: Sequence[str],
    *,
    extras: Sequence[str] = (),
    favourites: bool = True,
    channel: bool = True,
    select: bool = True,
) -> list[str]:
    """The shared hints appear, in the shared order, with extras in place."""
    expected = list(
        keys_module.legend(
            extras, favourites=favourites, channel=channel, select=select
        )
    )
    problems: list[str] = []
    for hint in expected:
        if hint not in blocks:
            problems.append(f"the legend is missing {hint!r}")
    for hint in blocks:
        if hint not in expected:
            problems.append(
                f"the legend shows {hint!r}, which is not in the family's"
            )
    # Order. `shared` is the blocks this tool owns that the family also
    # defines; `order` is the same set in the family's order. Comparing the
    # block sequence against it catches a reordering, and a block that
    # appears twice shows up as a difference rather than passing.
    shared = {
        b for b in blocks if b in keys_module.CANONICAL_LEGEND or b in extras
    }
    order = [b for b in expected if b in shared]
    if [b for b in blocks if b in shared] != order:
        problems.append(
            "the legend's hints are not in the family's order: expected "
            + ", ".join(order)
        )
    return problems


def check_terms(terms: Terminology) -> list[str]:
    """The declared vocabulary is the one the family allows."""
    problems: list[str] = []
    try:
        Terminology(
            app_name=terms.app_name,
            sound=terms.sound,
            container=terms.container,
            device=terms.device,
        )
    except ValueError as exc:
        problems.append(str(exc))
    # `Terminology.word` looks in `own` *before* FAMILY, so a tool's own
    # word silently shadows the family's when the two share a concept. That
    # is the one collision the module docstring warns about, and it was
    # invisible here because the check never looked at `own`.
    for concept in terms.own:
        if concept in FAMILY:
            problems.append(
                f"{terms.app_name}: {concept!r} is a family word "
                f"({FAMILY[concept]!r}), so {terms.app_name} cannot have its "
                f"own spelling of it in Terminology.own"
            )
    return problems
