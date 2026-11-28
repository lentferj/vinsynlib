# Overnight run: centralize the sysex-db into vinsynlib

This file is the executable orchestration prompt for an unattended,
over-night implementation run. It is written to be re-runnable: an
orchestrator agent reads it top to bottom and executes phases 0–7 in
order without asking questions. The design rationale lives in
`docs/SYXDB-CENTRALIZATION.md` (read it first; every step below is
justified there).

## Ground rules for the orchestrator

1. **Scope.** vinsynlib only. No consumer repo (nanosyned, ensqsqed,
   x5ded, rxved, p2ked, emorphed, kwsed) is modified. Converting
   consumers is a later, separate run. In particular: the uncommitted
   working-tree changes in nanosyned belong to its author and must not
   be touched, committed or stashed.
2. **No release.** Do not bump `__version__`, do not tag, do not touch
   `CHANGELOG.md`'s released sections, do not publish anything. The
   branch ends with code, tests, README/docs updates and a *new*
   "Unreleased" changelog section describing the module.
3. **Branch.** All work happens on branch `sysex-db-lib`, created from
   `main`. One atomic commit per step, message given per step. Never
   commit outside the listed paths; never commit a red gate.
4. **Work distribution.** Every step is executed by a fresh subagent
   (`general` agent) so no agent ever hits the step limit. The
   orchestrator verifies each step itself before committing and moving
   on. If a step's diff is larger than its spec, split it and re-run.
5. **Gates (run from the repo root, all must pass before a commit):**
   `uv run ruff check src tests` · `uv run ruff format --check src tests`
   · `uv run mypy src` · `uv run pytest -q -p no:cacheprovider
   --override-ini addopts=`. The one known pre-existing failure is
   `tests/test_ux.py::test_the_librarys_own_version_is_reported_for_a_real_name`
   (venv has the yanked 0.5.0 installed); ignore exactly that test, fix
   anything else that breaks.
6. **LLM prioritization.** Per task, dispatch the subagent with the
   first model in the chain below; on any model error, rate-limit or
   empty/failed response, fall through to the next. The chain, in
   order — then wrap around the whole chain once more before giving up
   a task:

   a. `opencode-go/hy4-flash-free`
   b. `opencode/deepseek-v4.1-flash-free`
   c. `opencode-go/beam-free`
   d. `opencode/iceman-free`
   e. `opencode-go/iceman-contributor-free`
   f. `opencode/flint-40b-free`
   g. `opencode/mimo-v2.6-flash-free`
   h. `opencode/nemotron-3.5-lightning-free`
   i. `opencode/nemotron-3.5-super-vl-free`
   j. `opencode/seaglass-alpha-free`
   k. `opencode/tidepool-alpha-free`
   l. `opencode-go/hungerg-free`
   m. openrouter free tier, in order: `openrouter/baidu/ernie-5.5-flash-preview:free`,
      `openrouter/nvidia/nemotron-3.5-super-vl:free`,
      `openrouter/nvidia/nemotron-3.5-lightning:free`,
      `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`,
      `openrouter/recursive/flint-v1.0:free`,
      `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`,
      `openrouter/liquid/lfm-3-1.7b:free`
   n. `opencode-go/muse-spark-1.3-contributor`
   o. `opencode-go/deepseek-4.1-flash-1017` (exact user-specified id;
      if the provider rejects it, `opencode-go/deepseek-v4.1-flash`)

   The orchestrator itself (this session) uses whatever model it is
   running on; only subagents are switched.
7. **Subagent prompt template.** Every dispatched task gets: this
   file's path + `docs/SYXDB-CENTRALIZATION.md` to read; the repo path;
   the branch name; the step's spec verbatim from §1–§5 below; the
   gates from ground rule 5; the instruction that the subagent may
   write and run tests but must NOT commit (the orchestrator commits);
   and the family conventions: stdlib-only core (no new third-party
   deps; `textual` only inside `vinsynlib/ui/`, lazily imported is
   fine), GPL-2.0-or-later + SPDX headers on new files, Google-style
   docstrings in the house voice (reasons, not restatements), module
   `__all__`, no `print` in library code, mypy-clean signatures,
   tests in `tests/` named `test_<module>_<aspect>.py`.
8. **Reference implementations.** The subagents may read the three
   sysex-db branches for behavior, not copy style wholesale:
   `/home/lentferj/git-repos/nanosyned` (branch `sysex-db`; store in
   `nano/syxdb.py`, browser `nanosyned/syxdbui.py`),
   `/home/lentferj/git-repos/ensqsqed` (`sq/syxdb.py`,
   `ensqsqed/library.py`), `/home/lentferj/git-repos/x5ded`
   (`x5/syxdb.py`, `x5ded/library.py`). These carry the family
   semantics the shared module must reproduce: same schema, same
   dataclasses, same merge rules, same policy table, same tier texts,
   `#n` display rule, worker discipline. Nanosyned's uncommitted
   changes add two facts the design must respect: a send hand-off may
   carry per-row library annotations (`favourite`/`rating` plus a
   `library_selection` flag on the bank) that downstream screens
   filter on; and preview results distinguish verified / remap-only /
   mismatch / refused.
9. **End of run.** After phase 7 (review + fixes), push the branch:
   `git push -u origin sysex-db-lib`. Report the branch, the commit
   list, gate results and any deferred findings. Nothing merges; the
   human reviews in the morning.

---

## Phase 0 — branch and scaffold

**Step 0.1 (orchestrator).** From a clean `main`:
`git checkout -b sysex-db-lib`. Commit `docs/SYXDB-CENTRALIZATION.md`
and this file: `docs: the sysex-db centralization plan and overnight
run prompt`.

## Phase 1 — `vinsynlib/syxdb.py`: masks, digests, tiers

**Step 1.1 — module skeleton and Mask/RecordCodec.**
Create `src/vinsynlib/syxdb.py` with: module docstring (why: three
siblings each shipped this store; this is the shared semantics with the
manufacturer's part injected); `KindSpec` frozen dataclass (`name:
str`, `record_bytes: int`, plus optional `help`); `Mask` frozen class
built from `(start, count)` byte/bit ranges with `bits() ->
Iterator[int]` (absolute bit indices), `overlaps`, `is_empty`,
`__len__`; `RecordCodec` — an abstract base (not a Protocol, so
`vulture` and mypy both see it) with: `kinds: dict[str, KindSpec]`,
`name(record, kind) -> str`, `sound_mask(kind) -> Mask`,
`extra_mask(kind) -> Mask | None` (default `None` — the remap/volatile
tier, nanosyned's case), `fx_bytes(record, kind) -> bytes | None`
(default `None` — no FX tier, ensqsqed's case). Module functions
`masked_sound(record, kind, codec) -> bytes` (zero the mask bits,
byte-wise, exactly as nanosyned does:
`data[bit >> 3] &= ~(1 << (bit & 7))`), `sound_digest(record, kind,
codec) -> str` (SHA-256 hex of masked), `full_digest(record) -> str`
(SHA-256 hex of raw), `tier(a, b, codec) -> str` (`"full"` when sound
digests equal and FX bytes equal-or-both-None, `"fx-only"` when only
sound digests equal, `ValueError` otherwise). Tests
`tests/test_syxdb_digest.py`: a `FakeCodec` (two kinds, different
sizes, name mask, extra mask, fx slice); assert mask bit iteration,
digest rename-invariance, fx-tier behavior, `ValueError` on differing
sounds, bit-clearing exactness against hand-computed bytes. Commit:
`syxdb: the record codec, masks and digest tiers`.

**Step 1.2 — the SQLite substrate.**
`_LockedConnection` (RLock; `check_same_thread=False`;
`row_factory = sqlite3.Row`; `execute` fetches rows inside the lock
into a `_Result` with `fetchone/fetchall/rowcount/__iter__`;
`script`, `commit`, `transaction()` context manager with
rollback-on-exception, `close`) and `SyxLibrary.__init__` opening the
store: create parent dirs unless `:memory:`, `journal_mode=WAL`,
`_SCHEMA` (below), `PRAGMA user_version` fence — a newer version
raises `RuntimeError` naming the file and versions, older-than-current
raises `NotImplementedError` for now (backfill migrations arrive with
adopters), fresh DB sets the version. `_SCHEMA`: the `records` table
exactly as the three siblings define it (columns: `id INTEGER PRIMARY
KEY, kind TEXT NOT NULL, record BLOB NOT NULL, name TEXT NOT NULL
DEFAULT '', name_key TEXT NOT NULL DEFAULT '', sound_digest TEXT NOT
NULL DEFAULT '', extra_digest TEXT NOT NULL DEFAULT '', full_digest
TEXT NOT NULL DEFAULT '', source_kind TEXT NOT NULL DEFAULT '',
source_path TEXT NOT NULL DEFAULT '', source_slot INTEGER,
source_label TEXT NOT NULL DEFAULT '', imported_at REAL NOT NULL
DEFAULT 0, favourite INTEGER NOT NULL DEFAULT 0, rating INTEGER NOT
NULL DEFAULT 0, tags TEXT NOT NULL DEFAULT '', note TEXT NOT NULL
DEFAULT '', active INTEGER NOT NULL DEFAULT 1`) with the shared index
set (`(kind, sound_digest)`, `(kind, extra_digest)`, `(kind,
name_key)`, `(rating DESC)`, `(active)`). Note in a comment why the
name is `extra_digest` (nanosyned's `remap_digest` generalized) and
why there is no `tier` column (ensqsqed reserved one; tiers are
computed). `close()` plus context-manager `__enter__/__exit__`.
Tests: open/create/refuse-newer/refuse-older/`:memory:`/transaction
rollback/close-twice-safe. Commit: `syxdb: the sqlite substrate`.

**Step 1.3 — insert and query.**
`insert_record(record, *, kind, source_kind="", source_path="",
source_slot=None, source_label="", name=None, favourite=False,
rating=0, tags="", note="") -> int`: validate kind against codec
(`ValueError` naming the kind), validate size (codec's
`record_bytes`, exact, `ValueError`), derive name via codec (strip
human-supplied names both ends; derived names keep the instrument's
own padding — rstrip only), `name_key = name.lower()`, digests via
phase 1.1, `imported_at = time.time()`. Query side:
`get(id) -> SyxRecord` (`KeyError` on missing),
`list_records(*, kind=None, search=None, favourites=None,
rating_equal=None, rating_at_least=None, order="id", inactive=False)
-> list[SyxRecord]` with the `_ORDERS` table (`id`, `name` =
`name_key, id`, `rating` = `rating DESC, name_key, id`, `added` =
`imported_at DESC, id DESC`; unknown order `ValueError`), `search`
(positional alias), `count(*, kind=None, inactive=False)`. The frozen
`SyxRecord` dataclass carries every column with the types the siblings
use (`record: bytes`, `imported_at: float`, `favourite/active: bool`,
`source_slot: int | None`). Tests: round-trips, validation errors,
every order, filters combined, search matches name only (house rule:
tags/notes are not search fields). Commit: `syxdb: insert and query`.

**Step 1.4 — duplicates, groups, merge.**
`find_matches(record, kind=None) -> list[SyxMatch]` (active rows only;
by `(kind, sound_digest)`, falling back to `(kind, extra_digest)` when
none — the remap tier, flagged `"remap"` in the match and never
auto-discarded by policies); `SyxMatch` frozen (`row`, `tier`,
`names_differ`); `duplicate_groups(*, kind=None, inactive=False) ->
list[DuplicateGroup]` grouped by digest, survivor per
`_survivor_key = (-rating, not favourite, imported_at, id)`, groups
ordered by earliest id; `discard(record_id, *, merge_into=None)` —
hard delete, with the merge rule (rating max, favourite or, tags/note
only where survivor empty, imported_at min), `ValueError` on
self-merge, `KeyError` on missing id. `DuplicateGroup` frozen with
`with_tiers()` (survivor first, each other row tiered against best).
Tests: tier fallback ordering, names_differ flag, group ordering,
merge field-by-field against a hand-built expectation, error cases.
Commit: `syxdb: duplicate tiers, groups and the merge rule`.

**Step 1.5 — annotators and display names.**
`set_favourite`, `toggle_favourite -> bool`, `set_rating` (0–5,
`ValueError` outside), `set_tags`, `set_note`, `set_active` (soft
hide), `display_names(rows) -> dict[int, str]` — `#n` suffix, 1-based
rank by id within `name_key`, only when the name occurs more than once
among the rows shown. Tests: toggles, rating bounds, soft hide hides,
display_names exactness (duplicate names in and out of the shown
set). Commit: `syxdb: annotations and display names`.

**Step 1.6 — binding and paths.**
`default_path(app_name) -> str` (beside the favorites DB, via
`vinsynlib.favorites.data_dir`), `bind(app_name, codec) -> Bound` with
`Bound.data_dir()`, `Bound.default_path()`, `Bound.store(path=None)
-> SyxLibrary` — mirroring `favorites.bind` so the three apps'
`default_path()` helpers become one-liners at adoption. Tests with
`tmp_path` and a fake codec; no network, no real home dir (monkeypatch
`favorites.data_dir`). Commit: `syxdb: per-app binding and paths`.

## Phase 2 — the policy engine

**Step 2.1 — policies and decisions.**
`DuplicatePolicy` enum (`BYPASS`, `DISCARD_FULL`, `DISCARD_SOUND`,
`PER_HIT`), `TIER_TEXT` (verbatim from the siblings: `"100% duplicate
(sound and FX identical)"`, `"same sound, FX settings differ"`,
`"same program, sample references differ (unit ROM remap)"` — keep the
last keyed to the remap tier), `apply_policy(matches, policy) ->
Decision` where `Decision` is `Insert` (no skip) / `Skip(match,
reason)` / `Ask(matches)` — bypass inserts unchecked, discard-full
skips `full` only, discard-sound skips `full` and `fx-only`, per-hit
always asks, `remap` matches always ask under every non-bypass policy.
`ImportRun` helper: accumulates `inserted_ids`, `skipped`, `asked`;
`revert(store)` deletes exactly the inserted rows (keep-or-revert
semantics). Tests per policy including the remap-always-asks rule and
revert exactness. Commit: `syxdb: the duplicate policy engine`.

**Step 2.2 — CLI flags.**
`add_cli(parser, *, selection=True)` adding the family's flags in
canonical order: `--db PATH`, `--dry-run`, `--no-dupe-check`,
`--discard-full`, `--discard-sound` (the last three mutually
exclusive), and with `selection=True` the `db-send`/`db-list` filters
`--search`, `--favs`, `--non-favs`, `--rating-at-least N`,
`--rating-exactly N` (the last two mutually exclusive). `policy_of(args)
-> DuplicatePolicy` (mutually-exclusive conflicts are argparse
errors), `selection_of(args) -> SelectionFilter` (a small frozen
dataclass with `matches(record) -> bool`). Help texts in the family
voice, short. Tests: parser wiring, conflicts, filter matching.
Commit: `syxdb: the db-* CLI flag group`.

## Phase 3 — `vinsynlib/ui/library.py`: the browser

This phase imports `textual` — put the module in `src/vinsynlib/ui/`
and follow the existing ui/ patterns (`AppProtocol` for the app,
constructor injection, `dismiss` results, `push_screen` callbacks).
Split it as `ui/library/` if the single file would pass ~1,200 lines;
otherwise one file is fine.

**Step 3.1 — device adapter protocols.**
`CaptureSource` (project-side capture: `label() -> str`,
`items() -> list[tuple[int, str, bytes, str]]` — slot, name, record,
kind — already read), `Sender` (`send(source_bank) -> None`, the
project's write flow including its gates), `Previewer`
(`preview(record, kind) -> PreviewResult`). `PreviewResult` frozen:
`outcome` in `{"verified", "remap", "mismatch", "refused", "failed"}`
+ `detail: str` (remap summary / first differing offset / refusal
text) + `played: bool`. `SourceRow`/`SourceBank` shared dataclasses
for the send hand-off: rows carry `favourite: bool = False`,
`rating: int = 0`, `library_selection: bool = False` (nanosyned §48).
Fakes for tests. Commit: `ui/library: the device adapter protocols`.

**Step 3.2 — screen skeleton.**
`LibraryScreen(ModalScreen[None])` with the constructor seams the
siblings inject (`library` duck-typed via `_coerce_library`: callable
`list_records` ⇒ store, `None` ⇒ `default_path` store, else
`os.fspath` path; `favorites`, `write_gate`, `ui_state_path`, plus
adapter callables and `send_handler`), the DataTable with the shared
columns (id, name, ★ via `favorites.rating_cell`, ♥, kind, source,
slot, added), `_refill_keeping_place` (cursor + scroll preservation),
`_update_detail`, esc close with back-out order (search → rating
filter → view → dismiss) and refusal while a chain is live. Tests with
`ui.browser.BrowserApp` + Pilot: renders rows, keeps place on refill,
refuses close mid-chain. Commit: `ui/library: the browser skeleton`.

**Step 3.3 — annotation actions.**
`f` favourite, `*` rating via `ChoiceScreen`, `t`/`n` tags and note
via `PromptScreen`, `/` search (name-only), `V` rating filter
(`RatingFilterScreen`), `v` view cycle (all → favs → non-favs), `s`
sort cycle (id/name/rating/added). Tests: each action mutates the
store and keeps the cursor. Commit: `ui/library: annotation actions`.

**Step 3.4 — import chain.**
`I` → adapter-supplied path/sources → policy `ChoiceScreen` (4
choices) → `_run_inserts` walking items with per-hit `ConfirmScreen`
(insert/discard/`q`-stop → keep-or-revert prompt), `--dry-run`
equivalent (`apply=False`) reporting without inserting. Tests: all
four policies, stop-keeps, stop-reverts, dry-run touches nothing.
Commit: `ui/library: the import chain`.

**Step 3.5 — capture, dedupe, erase.**
`c` capture: calls the `CaptureSource`, copies favourite/rating
annotations onto inserted rows, per-item failure naming. `D` dedupe:
report, then per-group confirm (keep N, discard k) with the merge
rule. `E` erase: danger `ConfirmScreen`, refused mid-chain. Tests with
fakes. Commit: `ui/library: capture, dedupe, erase`.

**Step 3.6 — send, preview, toggles.**
`i` send: builds `SourceBank` from selection (single kind enforced),
hands to `send_handler` with rows carrying library annotations;
nothing written here. `l`/`a`/`p` preview/auto-preview/auto-play:
`Previewer` behind the write gate (`refused` outcome shown with the
arming key), 0.5 s debounce on row highlight, skipped behind modals or
while busy, toggles persisted via `ui_state_path` (keys
`library.autopreview` / `library.autoplay`). `w` gate toggle.
`KEY_HINTS` legend tuple. Tests: send builds the right bank, preview
outcomes surface in the status line, toggles persist. Commit:
`ui/library: send, preview and the gate`.

## Phase 4 — shared `.sqs` reading

**Step 4.1.**
`vinsynlib/sysex.py`: the container-level `.sqs` reader — extract the
embedded SysEx byte stream from a MidiQuest/SoundQuest file and split
it into raw `F0…F7` frames with a per-frame checksum/length verdict.
Use `kws/soundquest.py` (kwsed) as the parsing reference and
`emu/dumps.py` (emorphed) for the frame-splitting discipline; refuse
MidiQuest-native bodies with a named error (kwsed's rule). No
instrument knowledge — frames go back to the caller. Tests: crafted
fixtures, a truncated frame, a bad checksum, a native body. Commit:
`sysex: the shared sqs container reader`.

## Phase 5 — docs and checks

**Step 5.1.**
README module map gains `syxdb.py`, `ui/library/` and `sysex.py` (one
line each, house voice). `TODO.md`: mark the centralization plan
adopted, note the deferred consumer conversions. New "Unreleased"
section atop `CHANGELOG.md` describing the three modules and the
migration path for the three sysex-db branches. Commit:
`docs: the sysex-db modules in the README and changelog`.

**Step 5.2.**
`conformance.py`/`devchecks.py`: add `check_library_screen(app)` —
shared library bindings present (`f * t n / V v s I c D i l w E esc`)
and no family-key collisions — plus a devcheck that a consumer's
`RecordCodec` masks never overlap (sound vs extra). Tests. Commit:
`devchecks: the library conformance hooks`.

## Phase 6 — final gates

Orchestrator: full gate suite plus `uv run vulture src tests`,
`uv run deptry .`, `uv build` + `twine check` (build sanity only —
no upload). Fix anything red via subagents. Squash-free history stays
as-is.

## Phase 7 — review and fixes

1. Run the code-review protocol on the branch: `git diff main...HEAD`
   (plus `git status` for untracked files), read every changed file in
   full, review for bugs (logic, off-by-one, edge cases, swallowed
   errors), structure, and behavior changes — per the house review
   prompt the orchestrator was given (`/review branch`). Dispatch
   nothing; the orchestrator writes the findings list itself.
2. Every finding becomes a fix task for a subagent (same LLM chain),
   one finding per task where separable, each verified and committed
   (`fix: <finding>`) before the next.
3. Re-run the full gates after the last fix. If the review found
   nothing, say so explicitly in the report.
4. Push: `git push -u origin sysex-db-lib`. Final report: branch,
   commits, gate results, findings and their dispositions, deferred
   work (consumer conversions — deliberately out of scope).
