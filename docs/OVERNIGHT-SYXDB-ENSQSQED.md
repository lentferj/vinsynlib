# Overnight run: adopt the vinsynlib sysex-db in ensqsqed

Recorded 2026-11-30. This file is the executable orchestration prompt for
an unattended, over-night implementation run. It is written to be
re-runnable: an orchestrator agent reads it top to bottom and executes
phases 0–9 in order without asking questions. The design rationale for
the centralisation lives in `docs/SYXDB-CENTRALIZATION.md`; the library
side already exists on `sysex-db-lib`/`sysex-db-lib-adopt` (see
`docs/OVERNIGHT-SYXDB-RUN.md` and `docs/OVERNIGHT-SYXDB-ADOPTION.md`).
nanosyned is the first completed adopter and its branch
`nanosyned:syxdb-library` is the reference conversion.

This run is the **second consumer conversion**: ensqsqed drops its local
copies of the store, the codec facts, the browser and the `.sqs`
container reader and uses `vinsynlib.syxdb`, `vinsynlib.ui.library` and
`vinsynlib.sysex` instead. x5ded and the remaining siblings follow in
later runs; nothing about their repos is touched here.

## Ground rules for the orchestrator

1. **Scope.** Exactly two repos change: `vinsynlib` (library-side
   obstacle fixes only, on the existing adoption branch) and
   `ensqsqed` (the conversion). No other repo (`nanosyned`, `x5ded`,
   `rxved`, `p2ked`, `emorphed`, `kwsed`) is opened for writing.
   `nanosyned` may be read as the reference implementation; never write,
   commit or stash in it.

2. **Branches.**
   - `vinsynlib`: branch `sysex-db-lib-adopt`, currently at `fa6ed96`
     and pushed. All library-side fixes land here. nanosyned's git
     dependency already pins this branch, so it must stay green.
   - `ensqsqed`: new branch `syxdb-library`, created from its current
     `sysex-db` branch (clean tree, local implementation intact). The
     local implementation stays in the parent branch's history for
     reference.
   - One atomic commit per step, message given per step. Never commit a
     red gate. Never commit outside the step's listed paths.

3. **No release.** Do not bump `__version__` in either repo, do not
   tag, do not publish. `vinsynlib`'s `CHANGELOG.md` may gain/extend an
   "Unreleased" section if the library surface changed; ensqsqed gets
   no changelog bump (it is unreleased itself).

4. **Dependency switch.** ensqsqed's `pyproject.toml` dependency becomes
   a git-branch dependency:
   `vinsynlib @ git+ssh://git@github.com/lentferj/vinsynlib.git@sysex-db-lib-adopt`
   (reachability verified 2026-11-30: `git ls-remote` shows the branch).
   Reinstall into `.venv` and keep it green for the whole run. A
   `pyproject.toml` comment records that this reverts to a version
   constraint when vinsynlib releases the sysex-db modules. ensqsqed
   uses plain venv + pip (Makefile `PYTHON ?= .venv/bin/python`), not
   uv — a direct URL in `dependencies` is the mechanism, no
   `[tool.uv.sources]`.

5. **Gates.** All must pass before any commit:
   - ensqsqed (repo root): `make lint` · `make typecheck` ·
     `.venv/bin/python -m pytest -q -p no:cacheprovider` ·
     `make audit-dead` (vulture). `make audit-deps` and
     `make audit-secrets` are run at final gates; an offline-only
     failure in `audit-deps` is recorded, not fought.
     Hardware-only tests stay excluded from every subagent and from
     `make check`; they are opt-in twice (`--hardware` and an env flag).
   - vinsynlib (repo root): `uv run ruff check src tests` ·
     `uv run ruff format --check src tests` · `uv run mypy src` ·
     `uv run pytest -q -p no:cacheprovider --override-ini addopts=`.
     At final gates also `uv run vulture src tests`.
   Baseline recorded at kickoff: ensqsqed 1006 passed, 12 skipped;
   vinsynlib 859 passed. The suite must never go below the recorded
   baseline, and no test may be deleted without an equal behavioural
   replacement (assertions may be re-spelled, never dropped).

6. **LLM prioritization.** Per task and subagent, dispatch with the
   first model in the chain below that fits the step's weight. On any
   model error, rate limit, quota exhaustion, empty response, or a
   response that fails the step's acceptance check, fall through to the
   next entry; wrap the whole chain once more before giving up a task.
   The orchestrator session itself keeps whatever model it is running
   on; only subagents are switched. The final report lists which model
   served each step.

   Chain, in order (verified against the live opencode catalog
   2026-11-30, all `active`, all zero-cost):

   a. `opencode/deepseek-v4.1-flash-free`
   b. `opencode/hy4-flash-free`
   c. `opencode-go/beam-free`
   d. `opencode-go/iceman-contributor-free`
   e. `opencode/iceman-free`
   f. `opencode/flint-40b-free`
   g. `opencode/mimo-v2.6-flash-free`
   h. `opencode/nemotron-3.5-lightning-free`
   i. `opencode/seaglass-alpha-free`
   j. `opencode/tidepool-alpha-free`
   k. `opencode/nemotron-3.5-super-vl-free`
   l. OpenRouter free tier, in order:
      `openrouter/baidu/ernie-5.5-flash-preview:free`,
      `openrouter/particle-ai/particle-1:free`,
      `openrouter/nvidia/nemotron-3.5-super-vl:free`,
      `openrouter/nvidia/nemotron-3.5-lightning:free`,
      `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`,
      `openrouter/recursive/flint-v1.0:free`,
      `openrouter/google/gemma-4-31b-it:free`,
      `openrouter/google/gemma-4-26b-a4b-it:free`,
      `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`,
      `openrouter/liquid/lfm-3-1.7b:free`
   m. `opencode-go/muse-spark-1.3-contributor`
   n. `opencode-go/deepseek-v4.1-flash` — the user's requested
      `opencode-go/deepseek-4.1-flash-1017` does not exist in the
      catalog; `opencode-go/deepseek-v4.1-flash` is named
      "DeepSeek V4.1 Flash 1017". Recorded here so the report can say
      so verbatim.

   Suitability tiers (first entry to try per step):
   - **A — design and hard code** (store/codec/migration/adapters,
     test rewrites, review): start at (a).
   - **B — mechanical rewires and small edits** (CLI flag plumbing,
     docs, fixture wiring): start at (b), fall back to (a).
   - **C — verification and triage** (read a diff, run gates, small
     fix): start at (c), fall back to (a).
   Never start a design step below (a) or (b); never start a doc/flag
   step at (c) just because it is faster.

7. **Subagent discipline.** Every step is executed by a fresh `general`
   subagent so no agent approaches its step limit; steps marked
   (orchestrator) are done by the orchestrator itself. A subagent's
   prompt always contains: this file's path (to read in full), the
   repo paths, the branch names, the step's spec verbatim, the gates of
   §5, the rule that the subagent may write and run tests but must NOT
   commit (the orchestrator verifies and commits), the hardware ban for
   subagents, and the family conventions: stdlib-only core (no new
   third-party deps; `textual` only inside `vinsynlib/ui/` and inside
   `ensqsqed/` UI modules), GPL-2.0-or-later + SPDX headers on new
   files (full header block in `.py`, short HTML comment in `.md`),
   Google-style docstrings in the house voice (reasons, not
   restatements), module `__all__`, no `print` in library code,
   mypy-clean signatures, tests named `test_<module>_<aspect>.py` in
   the repo's `tests/`, invented names only (never real Ensoniq ROM
   sound names), no AI attribution / `Co-Authored-By` in commits.

8. **Obstacle rule (the user's explicit instruction).** If conversion
   hits a gap, mismatch or bug in the library, do NOT cut corners and
   do NOT work around it locally in ensqsqed. Feed it back: implement
   the fix in vinsynlib on `sysex-db-lib-adopt` (with tests, one fix =
   one atomic commit, message `syxdb|ui/library|sysex|conformance:
   <what> (from ensqsqed adoption)`), push it, reinstall the dependency
   in ensqsqed's `.venv`, re-run both repos' gates, then continue. Only
   genuine ensqsqed-local facts (its bridge, its message layouts, its
   hardware semantics, its file picker) belong in ensqsqed code. Every
   fed-back fix is listed in the final report. A local subclass that
   re-implements a library behaviour is a violation, not a solution. A
   genuine UX delta forced by the library's seams is allowed only when
   the behaviour (not the mechanism) is preserved, and must be named in
   the run log.

9. **Reference implementations.** During the run, ensqsqed's own
   `sysex-db` branch carries the local implementation being replaced:
   store `sq/syxdb.py`, browser `ensqsqed/library.py`, container
   `sq/sqs.py`, tests `tests/test_syxdb*.py`, `tests/test_library_*.py`,
   `tests/test_cli_syxdb*.py`, `tests/test_sqs.py`,
   `tests/test_importer_sqs.py`. The completed reference conversion is
   `nanosyned` on branch `syxdb-library` (codec `nano/codec.py`,
   adapters `nanosyned/syxdblib.py`, thin store `nano/syxdb.py`, screen
   wiring `nanosyned/syxdbui.py`, its tests). The library side lives on
   vinsynlib `sysex-db-lib-adopt`: `src/vinsynlib/syxdb.py`,
   `src/vinsynlib/ui/library.py`, `src/vinsynlib/sysex.py`,
   `src/vinsynlib/conformance.py`, with their own tests.

10. **Hardware (full verification, user decision 2026-11-30).**
    Subagents never touch hardware. The orchestrator runs the full
    protocol from `ensqsqed:docs/SYXDB_PLAN.md` §Safety invariants,
    after the preview lands (Phase 4.3) and once more as the final
    regression before review (Phase 8.2). If the unit is absent or a
    read-only probe fails, record the skip verbatim and continue; never
    invent a result. Protocol:
    1. Full unit backup first via `sqcli backup --groups ALL
       --content all` into the configured `backup_root`
       (default `~/temp/sqr_backup`) — never `/tmp`, never overwrite an
       existing backup. Record the exact path.
    2. A focused `sqcli backup --groups INT --content sounds --out
       <run-dir>/int_pre_test.syx` for the restore.
    3. Read verification: `db-capture` of all 80 INT sounds into a
       throwaway `--db`, then `db-list` on it.
    4. Write verification with the gate (`--yes`): one
       `db-send --sound ID=DST` into a named INT slot, read-back
       verified; preview/edit-buffer load with read-back verify;
       `audition_notes` fired once. The first preview pass also records
       whether the unit rewrites any sound bytes on load
       (`docs/RESOLUTION_NOTES.md`), per the sibling's remap lesson.
    5. Restore anything written that should not persist by sending the
       affected slot(s) back from the pre-test backup, and verify by
       read-back. Note the restore in the run log.
    Every hardware run honours: one session drives the unit, the `w`
    gate checked before anything is sent, and a failed read-back is
    named, never claimed as success.

11. **Push policy (user decision).** vinsynlib's
    `sysex-db-lib-adopt` branch is pushed to origin **now and after
    every library commit during the run**, because ensqsqed's pip git
    dependency can only resolve branches that exist on GitHub.
    ensqsqed's `syxdb-library` branch stays unpushed; the human
    inspects it in the morning.

12. **Review.** There is no installed `/review` command in this
    environment. Emulate `review branch` per changed branch at the end:
    read every changed file in full (bugs, structure, behaviour
    changes, swallowed errors, off-by-one, seam re-fitting), write the
    findings list, then fix every accepted finding atomically with the
    same model chain. Library findings follow ground rule 8.

13. **End of run.** No merge to `master`/`main`, no version bump, no
    tag, no publish. The run reports: branch names, commit lists, gate
    results, the model-per-step table, every fed-back library fix, the
    hardware results (or the skip reason), the review findings and
    their dispositions, and the deferred work (x5ded and the remaining
    siblings). The human reviews in the morning.

---

## Phase 0 — setup (orchestrator)

**Step 0.1 — verify environment.** Confirm: ensqsqed tree is clean on
branch `sysex-db`, at the recorded tip; vinsynlib tree is clean on
`sysex-db-lib-adopt` at `fa6ed96`; `git ls-remote
git@github.com:lentferj/vinsynlib.git sysex-db-lib-adopt` shows the
branch; ssh to GitHub works; ensqsqed's `.venv/bin/python` runs and
reports `vinsynlib 0.4.4` before the switch. Record the pytest
baselines (ensqsqed 1006 passed / 12 skipped; vinsynlib 859 passed)
and stop only if a tree is dirty or a base commit moved.

**Step 0.2 — prompt commit and consumer branch.** (orchestrator)
Commit this file on vinsynlib `sysex-db-lib-adopt`:
`docs: the ensqsqed sysex-db adoption overnight run prompt`. Push the
branch. In ensqsqed: `git switch -c syxdb-library` (from `sysex-db`);
no commit yet.

**Step 0.3 — dependency switch (first ensqsqed commit).** (subagent B)
Edit ensqsqed `pyproject.toml`: replace `"vinsynlib>=0.4.4"` in
`dependencies` with `"vinsynlib @ git+ssh://git@github.com/lentferj/
vinsynlib.git@sysex-db-lib-adopt"` and add the comment: *vinsynlib's
sysex-db modules are unreleased; pinned to the adoption branch until
the library releases, then this reverts to a version constraint.*
Run `.venv/bin/python -m pip install -e .` and verify
`.venv/bin/python -c "import vinsynlib.syxdb, vinsynlib.ui.library,
vinsynlib.sysex; print(vinsynlib.syxdb.SCHEMA_VERSION)"` prints `1`
and the installed path is the git checkout, not the PyPI wheel. Run
the ensqsqed gates. Commit:
`deps: the unreleased vinsynlib sysex-db modules`.

## Phase 1 — library preparation for the ensqsqed shape

ensqsqed's local store is schema v1 but *not* the shared v1: it has no
`extra_digest` column, it carries an extra `tier` column, and its one
kind is `"sound"`. The library currently refuses that shape. The
migration is generic enough for x5ded's later shape (same missing
column), but only ensqsqed is converted in this run.

**Step 1.1 — library: the adopters' v1 shape migrates.** (subagent A)
In vinsynlib:
- Add a branch to `SyxLibrary._migrate` *before* the "current but no
  `extra_digest`" refusal: detect a recognised adopter v1 by
  `PRAGMA user_version == 1`, the absence of both `extra_digest` and
  `remap_digest`, and a `records` column set that is a superset of
  `{kind, record, name, name_key, sound_digest, full_digest, active}`.
  Migrate in one transaction: `ALTER TABLE records ADD COLUMN
  extra_digest TEXT NOT NULL DEFAULT ''`, create
  `records_kind_extra` (reuse `_CREATE_KIND_EXTRA`), keep every other
  column and row untouched (including ensqsqed's `tier`), and stamp
  `user_version = SCHEMA_VERSION`. A file at user_version 1 that is
  not a recognised shape stays refused; a newer file stays refused.
- Fixture `tests/fixtures/legacy_v1_ensqsqed.db`: a hand-built SQLite
  file matching `sq/syxdb.py`'s `_SCHEMA` on the `sysex-db` branch
  (columns, indexes, `user_version=1`, kind `sound`, a couple of
  invented rows with real SHA-256 digests and annotations).
- Tests `tests/test_syxdb_adopter_v1_migration.py`: rows read back
  with every annotation intact, `extra_digest == ""`, `tier` column
  tolerated, digests unchanged, a second open is idempotent, an
  unrecognised v1 shape still refused, a v2 file still refused.
Commit: `syxdb: the adopters' v1 store shape migrates (from ensqsqed
adoption)`. Push.

**Step 1.2 — digest stability over a real legacy v1 file.** (subagent A,
two repos; commit each separately)
- In ensqsqed, add `tools/dump_legacy_v1_fixture.py`: a deterministic
  generator that builds a small library through the *legacy*
  `sq.syxdb` insert path (fixed records, fixed timestamps, invented
  names) and writes `tests/fixtures/legacy_v1_library.db`. Run it,
  commit the script and fixture:
  `tools: the legacy v1 fixture dumper`.
- Copy that file to vinsynlib `tests/fixtures/legacy_v1_library.db`
  and add `tests/test_syxdb_legacy_v1_fixture.py`: open it through
  `SyxLibrary` with a fake `RecordCodec` whose kind is `"sound"` and
  whose sound mask is the ensqsqed name region
  (`m.NAME_OFFSET*8`, `m.NAME_BYTES*8`), then assert every stored
  `sound_digest`/`full_digest`/`extra_digest` is unchanged and
  recomputing with the codec reproduces each stored digest.
  Commit in vinsynlib: `syxdb: digest stability over a migrated v1
  store`. Push.

**Step 1.3 — the shared screen's seams for ensqsqed.** (subagent A,
investigation first; commit only if the library changes)
Check, against `vinsynlib.ui.library.LibraryScreen` and
`vinsynlib.conformance.check_library_screen`, that ensqsqed's needs
are expressible: the `f * t n / V v s I c D i l w E esc` bindings, the
`extra_column`/`row_note` display seams, the push-based
`import_source` returning `None` then `stage_import(rows)`, the
`CaptureSource`/`Sender`/`Previewer` protocols, the
`ui_state_settings` owner guard, and `PreviewResult`'s five outcomes.
The screen has no "store permanently" checkbox: ensqsqed's choice
must move into its `Sender` (the library's designed seam, as
nanosyned's `ask_mode` does), preserving the behaviour, not the
widget. If a generic seam is genuinely missing (e.g. the screen cannot
show the import's source label), add it to the library with tests and
feed it back per ground rule 8. If nothing is missing, record that
verbatim in the run log and make no commit.

## Phase 2 — the ensqsqed codec and store

Every step ends with the ensqsqed gates green. The legacy
`sq/syxdb.py` code stays in place (still imported by the parity tests)
until step 2.4.

**Step 2.1 — codec skeleton and name decode.** (subagent A)
Add `sq/codec.py`: `EnsCodec(vinsynlib.syxdb.RecordCodec)` with
`kinds = {"sound": KindSpec(name="sound", record_bytes=m.SOUND_BYTES,
help=...)}` and `name(record, kind)` delegating to
`sq.messages.sound_name(record).rstrip()` — the instrument's leading
centring stays, only the trailing padding goes, exactly as the legacy
store derived it. No mask yet (raise `NotImplementedError` from
`sound_mask` until step 2.2, or return an empty mask if the tests need
an object; an empty mask must not be committed as the final answer).
Tests `tests/test_codec_name.py`: known records decode to the same
names the legacy path produced, including a centred name and a
trailing-space name. Commit: `codec: the ensqsqed record codec
skeleton`.

**Step 2.2 — sound mask and golden digests.** (subagent A)
Implement `EnsCodec.sound_mask(kind)` as the name region only: one
`Mask((m.NAME_OFFSET * 8, m.NAME_BYTES * 8))`, derived from
`sq.messages` (never re-typed literals). Add
`tests/test_codec_digest_golden.py`: freeze the legacy
`sq.syxdb.sound_digest` / `full_digest` outputs as hex literals for a
handful of fixture records before the old code is deleted; these
literals stay after cutover. Add `tests/test_codec_sound_mask.py`:
library `sound_digest(record, "sound", codec)` reproduces every golden
literal; flipping a byte inside the name leaves it unchanged; flipping
a byte outside the name changes it; the mask's bits are exactly
`m.NAME_OFFSET*8 .. (m.NAME_OFFSET+m.NAME_BYTES)*8` and every one of
them is cleared (the exhaustive bit walk the local test already
makes). Commit: `codec: the sound mask over sq.messages`.

**Step 2.3 — tier parity.** (subagent A)
ensqsqed has exactly one tier (`"full"`); it has no FX tier and no
remap tier, so `extra_mask` and `fx_bytes` keep their `None` defaults
and must be tested as such. Add
`tests/test_codec_tier_parity.py`: for every fixture pair whose
legacy `sound_digest` agrees, `vinsynlib.syxdb.tier(a, b, codec)`
equals the legacy `_tier` verdict (`"full"`); a pair with different
sounds raises the library's own `ValueError` rather than inventing a
tier; `extra_digest(record, "sound", codec) == ""`. Commit:
`codec: tier parity with the legacy duplicate tiers`.

**Step 2.4 — the store is the library's.** (subagent A)
Replace the body of `sq/syxdb.py` with a thin module over
`vinsynlib.syxdb`:
- `APP_NAME = "ensqsqed"`, `DB_NAME`, `SCHEMA_VERSION` re-exported,
  `SOUND = "sound"`, `SOUND_BYTES` from `sq.messages`.
- `Bound = bind("ensqsqed", EnsCodec())`; `default_path()` delegates to
  `Bound.default_path()` (verify the filename is `sysex-library.db`
  beside the favourites store; obstacle rule if not).
- `SyxLibrary` is the library's store with the codec already bound and
  a legacy `insert_sound(record, **kw)` adapter that calls
  `insert_record(record, kind=SOUND, **kw)`; `find_matches(record)`
  passes `kind=SOUND`. Keep the legacy public names call sites use
  (`SyxRecord`, `SyxMatch`, `DuplicateGroup`, `sound_digest`,
  `masked_sound`, `full_digest`, `_ORDERS` if a private caller needs
  it) as thin delegations, not copies.
- Delete the legacy SQL, schema, migration, digest and tier machinery.
  `tests/test_syxdb*.py` and `tests/test_cli_syxdb*.py` stay green
  against the same behaviour. Commit: `syxdb: the store is the
  library's, the codec is ours`.

**Step 2.5 — store call sites use the library API directly.**
(subagent B)
Update `ensqsqed/cli.py` (and any non-browser caller left) to
`insert_record(..., kind="sound")`, `find_matches(..., kind="sound")`,
`list_records(kind=None)` if needed, and the library's annotation
methods; delete the adapters that existed only to avoid the rewrite.
The browser call sites are replaced in Phase 4, so a shim kept for
them is allowed until then. Keep every test green and `make
audit-dead` clean. Commit: `syxdb: call sites use the library API
directly`.

## Phase 3 — CLI policy and flags

**Step 3.1 — the db-* machinery is the library's.** (subagent B)
Switch ensqsqed's nine `db-*` commands to `vinsynlib.syxdb.add_cli`,
`policy_of`, `selection_of`, `apply_policy`, `ImportRun` for the shared
behaviour: `--db`, `--dry-run`, the dupe-policy flags and the
selection flags, the loud stderr warning per hit, keep-or-revert run
semantics. ensqsqed keeps only its device flows (`--slot`,
`--sound ID=DST`, `--store-permanently`, `--group`, `--order`,
`--inactive`, `--report/--discard` for dedupe) and its own command
wiring.
- Preserve the existing `--discard` spelling as an alias of the
  library's `--discard-full` on `db-import` and `db-capture`; the
  library's `--discard-sound` is offered too (behaviourally the same
  with no extra mask). Do not silently drop a flag a user's script may
  name.
- The CLI's per-hit policy (the library's `Ask`) is the existing loud
  stderr warning then insert, as nanosyned's CLI does; the default
  stays warn-and-insert, not an interactive prompt.
- `db-dedupe` keeps its report/confirm shape but uses the library's
  `duplicate_groups`/`discard(merge_into=...)`.
`tests/test_cli_syxdb*.py` green. Commit:
`cli: the db-* policy machinery is the library's`.

**Step 3.2 — CLI flag documentation and help text.** (subagent B)
Update `docs/SYXDB_PLAN.md`'s CLI section only where the flags really
changed (a short "as adopted" note, not a rewrite), plus the help
strings, so `--discard-full` and the `--discard` alias are both
documented. Run the CLI tests and a `--help` smoke test. Commit:
`cli: the adopted flag names are documented`.

## Phase 4 — browser conversion

**Step 4.1 — the device adapters.** (subagent A)
Add `ensqsqed/syxdblib.py` with the three adapters:
- `EnsCaptureSource`: the INT sweep (`0 .. SOUNDS_PER_GROUP-1`) by
  select-then-read (`backup_single_sound` when available, otherwise
  `select` + `read_current_sound`), the exchange claimed before the
  first request and released after the last, the busy gate honoured,
  a failed slot named in `failures` as `(slot, sentence)` and the rest
  still returned; each `CaptureItem` carries the favourites
  annotations (`favorites.get("INT", slot + 1)`) copied at capture
  time, with the no-annotation defaults for a slot with none.
  `label()` returns `"device"`.
- `EnsSender`: converts the frozen `SourceBank` into the app's
  existing hand-off (`app.library_send(...)` for a whole selection, or
  `app.library_open_single_import(...)` for an ambiguous one), so the
  existing gates, two confirmations, import worker, read-back verify
  and undo entry remain the only writer. The edit-buffer vs
  permanent-store choice moves from the local screen's checkbox into
  this adapter's own mode question (the library's designed
  `Sender` seam; nanosyned's `ask_mode` is the model). A locked gate
  and a bank the unit cannot take are `ValueError`s naming the reason,
  which the shared screen renders as the send result. The destination
  is the row's stored `source_slot` when every row has one that is
  valid and unique — exactly what the local whole-selection send
  built — falling back to the existing single-mapping screen
  (`app.library_open_single_import`) for an ambiguous selection.
- `EnsPreviewer`: main-thread gate check, exchange acquisition, edit
  buffer load, read-back and classification: byte-identical is
  `PREVIEW_VERIFIED`; any difference is `PREVIEW_MISMATCH` with the
  differing offsets named (ensqsqed has no known remap region yet;
  do not invent one); a failed exchange is `PREVIEW_FAILED`; a locked
  gate is `PREVIEW_REFUSED`. Audition only when the injected
  `autoplay()` says so, and report `played` honestly; the device's
  `audition_notes` owns the note-offs/CC 123.
Tests `tests/test_syxdblib_capture.py`, `test_syxdblib_send.py`,
`test_syxdblib_preview.py` with the existing fake-device doubles.
Commit: `syxdbui: the device adapters for the shared library screen`.

**Step 4.2 — the screen is the library's.** (subagent A)
Replace `ensqsqed/library.py`'s ~1,470-line `LibraryScreen` with a thin
module over `vinsynlib.ui.library.LibraryScreen` (a re-export or a
small subclass only if an instrument key is genuinely added; all
shared keys and actions must come from the library). Rewire
`EnsqsqedApp.action_library` to construct the shared screen with:
`library` (the bound store), `favorites`, `write_gate`, `capture_source`
(4.1), `send_handler` (4.1), `previewer` (4.1), `import_source` (the
existing file picker, push-based), `ui_state_path=self._config_path`,
`ui_state_settings=Settings("ensqsqed")` (the same owner as
`sq/config.py`, never the library's default), and the display seams
needed to keep the local columns/detail (the shared default already
has id/name/rating/fav/source/added; use `row_note`/`extra_column`
only where the local screen showed a fact the shared one does not).
- **ui-state key migration:** on load, if `library.autopreview` is
  absent, read the legacy `library_autopreview`; same for
  `library.autoplay`/`library_autoplay`; write the shared keys from
  then on. The legacy keys are read once and never written again.
- **Open the bound store:** the shared screen deliberately refuses
  `library=None` because it has no application name. `main` and
  `action_library` must open `sq.syxdb.SyxLibrary()` (or the injected
  path) through the bound codec, never pass `None` on.
- **Keep `config.toml` scalar-only:** `vinsynlib.config.Settings.update`
  refuses a file that holds tables or lists (a foreign-file guard).
  ensqsqed's `categories` is currently written as a list, so once it is
  present the library's toggles cannot persist. Encode multi-valued
  settings as scalars (e.g. a comma-separated string) in
  `sq/config.py`, with a one-time read migration from the legacy list
  form, and test both the migration and toggle persistence with a
  categories value present. This is an ensqsqed-local fact, not a
  library gap.
- Keep the app's `L` binding, `KeyHints` legend (within
  `MAX_LINES = 4`), `library_send`/`library_open_single_import`
  hand-offs and the demo device's `audition_notes` mirror.
- The safety invariants hold: the shared screen does DB work on the
  main thread, adapters do device I/O synchronously in the caller's
  thread, the `w` gate is checked before anything is sent, and no
  worker touches the library store.
Commit: `syxdbui: the browser is the library's LibraryScreen`.

**Step 4.3 — TUI tests drive the shared screen.** (subagent A)
Rewrite `tests/test_library_ui*.py` and `tests/test_library_preview.py`
to drive the shared screen through `EnsqsqedApp`/`Pilot` and the fake
device, keeping every behavioural assertion the local tests made:
annotation writes, search/view/sort, import policy walk and
keep-or-revert, capture annotations/failures, dedupe report then walk,
erase, send gating/confirmations/read-back, preview outcomes and
audition, auto-preview debounce/screen-stack guard, ui-state
persistence and the legacy-key migration, and the shared bindings.
Update `tests/test_app.py::TestStructuralRules`'s AST invariants for
the new module in the same change. `make audit-dead` clean. Commit:
`syxdbui: the TUI tests drive the shared screen`.

**Step 4.4 — conformance hook.** (subagent B)
Wire `vinsynlib.conformance.check_library_screen(EnsLibraryScreen)`
into ensqsqed's `tests/test_conformance.py` (and its devcheck/audit
chain if one exists), asserting the library bindings are present, no
family-key collisions, and `q`/`escape` close are allowed. Commit:
`devchecks: the shared library screen conformance`.

**Hardware pass 8.1 (orchestrator).** Run the protocol in ground rule
10 now that preview exists. Record the full backup path, the capture
counts, the send/verify result, the preview remap verdict, and the
restore verification. If the unit is absent, record the skip and
continue.

## Phase 5 — shared `.sqs` reading

**Step 5.1 — the container is the library's.** (subagent A)
`sq/sqs.py` drops its container-level parsing (FORM/RIFF walking,
embedded SysEx stream extraction, frame splitting, checksum verdicts,
the MidiQuest-native refusal) and delegates to
`vinsynlib.sysex.read_sqs`; the instrument-level message decoding and
its public `Bank` shape stay project-side. `is_sqs_path` delegates.
`tests/test_sqs.py` and `tests/test_importer_sqs.py` stay green against
the same fixtures — if the library's splitter disagrees with the
legacy one on any fixture byte, obstacle rule (fix the library, keep
the fixtures as library tests too). Commit:
`sqs: the container is the library's`.

## Phase 6 — documentation

**Step 6.1 — ensqsqed docs.** (subagent B)
Add a short `docs/SYXDB-ADOPTION.md` recording that the store, codec
facts, browser and `.sqs` reader are the vinsynlib library's, the git
pin and why, the ui-state key migration, and the send-choice UX delta
(mode question instead of the local checkbox). Link it from
`docs/SYXDB_PLAN.md`'s header as an "as adopted" note (do not rewrite
the plan's history). No version bump. Commit:
`docs: the library-backed sysex-db`.

**Step 6.2 — vinsynlib changelog/README.** (subagent B)
Extend the existing "Unreleased" section (do not touch released
sections) with the adopter-v1 migration and any seam added in Phase 1
or 4; update README only if a public module grew. Commit:
`docs: the adopter-v1 migration and the ensqsqed seams`.

## Phase 7 — final gates (orchestrator)

Run both repos' full gate suites (ground rule 5), plus `make audit`
where it can run offline and `uv run vulture src tests` in vinsynlib.
Record the counts. Fix anything red via subagents (same chain, one fix
per commit). Then run the complete pytest suites once more and record
the exact passed/skipped counts for the report.

**Hardware pass 8.2 (orchestrator).** Repeat the protocol as the final
regression before review: a fresh full backup (new timestamp, never
overwrite), the read capture, one gated send with read-back verify,
one preview with read-back verify, the restore, and the read-back
confirmation. Record the results.

## Phase 9 — review and fixes

**Step 9.1 — review (orchestrator + reviewers).** Run the
`review branch` protocol on both branches:
- vinsynlib: `git diff sysex-db-lib...HEAD` (plus `git status` for
  untracked files).
- ensqsqed: `git diff sysex-db...HEAD` (plus `git status`).
Read every changed file in full. Dispatch one reviewer subagent per
repo (start at model A) plus one cross-cutting reviewer (start at a
different family, e.g. `opencode-go/beam-free`) that specifically
checks: digest parity against the golden literals, migration
correctness against the real v1 fixtures, ui-state key migration,
send/preview gating and read-back honesty, the AST/worker invariants,
and any place a library seam was quietly re-fitted locally (a ground
rule 8 violation that must be re-fed back). Findings are recorded with
severity, file:line, rationale and a suggested fix. Deduplicate and
triage; a finding may be declined only with a written reason.

**Step 9.2…9.N — fix every finding.** (subagents, model A or B by
weight, one finding per task where separable)
Each fix is verified against the gates and committed in the repo it
belongs to (`fix: <finding>`), library fixes on
`sysex-db-lib-adopt` and pushed per ground rule 11, then the dependency
is reinstalled and both repos' gates re-run before the next finding.
If a fix introduces a new finding, fix that too. Re-run both full gate
suites after the last fix and one final read-only hardware check. If
the review found nothing, say so explicitly in the report.

**Step 9.last — report and run log.** Append the complete run log
(below), commit it on vinsynlib, push, and write the final report per
ground rule 13. The ensqsqed branch stays local.

---

## Run log

Append one line per step immediately; commit the log in vinsynlib with
the step's library commit or, for a consumer-only step, with a
`docs: run log` commit. A resumed run starts at the first un-completed
step.

| # | Date | Step | Model | Commit | Gates | Hardware | Status |
|---|------|------|-------|--------|-------|----------|--------|
| 0.1 | 2026-11-30 | environment + baselines | orchestrator | — | ensqsqed 1006p/12s; vinsynlib 859p | — | done |
| 0.2 | 2026-11-30 | prompt + branches | orchestrator | vinsynlib 0eb9c1c | pushed adopt branch | — | done |
| 0.3 | 2026-11-30 | dependency switch | opencode/hy4-flash-free | ensqsqed ce405d5 | 1006p/12s, lint+type green; vinsynlib 0.4.5 @ 0eb9c1c | — | done |
| 1.1 | 2026-11-30 | adopter v1 migration | opencode/deepseek-v4.1-flash-free | vinsynlib fea5e3a | 872p | — | done |
| 1.2 | 2026-11-30 | v1 digest stability | opencode/deepseek-v4.1-flash-free | ensqsqed 9f5541f; vinsynlib 475ee21 | 876p | — | done |
| 1.3 | 2026-11-30 | screen seam audit | opencode/deepseek-v4.1-flash-free | vinsynlib 5f7b67e | 878p | — | done; one gap fixed |
| 2.1 | 2026-11-30 | codec skeleton | opencode/deepseek-v4.1-flash-free | ensqsqed c9835d1 | 1015p/12s | — | done |
| 2.2 | 2026-11-30 | sound mask + golden | opencode/deepseek-v4.1-flash-free | ensqsqed c96d595 | 1047p/12s | — | done |
| 2.3 | 2026-12-01 | tier parity | opencode-go/beam-free (a,b exhausted) | ensqsqed 4504d2c | 1052p/12s | — | done |
| 2.4 | 2026-12-01 | thin store | opencode-go/beam-free | ensqsqed 6aed1f7 | 1052p/12s | — | done |
| 2.4a | 2026-12-01 | pin v1 fixture tool | opencode-go/beam-free | ensqsqed 9d0f2a0 | 1052p/12s | — | done |
| 2.5 | 2026-12-01 | store call sites | opencode-go/beam-free | ensqsqed 752b433 | 1052p/12s | — | done |
| 3.1 | 2026-12-01 | CLI policy | opencode-go/beam-free | ensqsqed a2171e7 | 1052p/12s | — | done |
| 3.2 | 2026-12-01 | CLI docs | opencode-go/beam-free | ensqsqed b79e559 | 1052p/12s | — | done |
| 4.1 | 2026-12-01 | adapters | opencode-go/beam-free | ensqsqed 122880a | 1087p/12s | — | done |
| 4.2 | 2026-12-01 | shared screen wiring | opencode-go/iceman-contributor-free (beam stopped mid-task) | ensqsqed 2905d8d | 1099p/12s | — | done |
| 4.3a | 2026-12-01 | base/preview TUI tests | opencode-go/beam-free | ensqsqed 4bcef09 | 1102p/12s | — | done |
| 4.3b | 2026-12-01 | capture/import TUI tests | opencode-go/beam-free | ensqsqed 878db53 | 1102p/12s | — | done |
| 4.3c | 2026-12-01 | dedupe/send TUI tests | opencode-go/beam-free | ensqsqed 3fce926 | 1104p/12s | — | done |
| 4.3d | 2026-12-01 | app screen swap | opencode-go/beam-free | ensqsqed 68145b7 | 1105p/12s | — | done |
| 4.4 | 2026-12-01 | conformance | opencode-go/beam-free | ensqsqed 0de20db | 1106p/12s | — | done |
| 8.1 | 2026-12-01 | hardware pass 1 | orchestrator | — | 80 captured, 1 stored send verified, preview verified/played, restore verified | unit ESI M4U eX 72:1/72:0, ch 11 | done |
| 5.1 | 2026-12-01 | sqs delegation | opencode-go/beam-free | ensqsqed af39672; vinsynlib bd5d3d6 | 1106p/12s; 879p | — | done |
| 6.1 | 2026-12-01 | ensqsqed docs | opencode-go/beam-free | ensqsqed a5fc404 | 1106p/12s | — | done |
| 6.2 | 2026-12-01 | vinsynlib docs | opencode-go/beam-free | vinsynlib d385b7a | 879p | — | done |
| 7 | 2026-12-01 | final gates | orchestrator | — | ensqsqed 1112p/12s; vinsynlib 889p; lint/type/mypy/vulture/secrets green | — | done |
| 8.2 | 2026-12-01 | hardware pass 2 | orchestrator | — | 80 captured, permanent send ok, preview verified/played, restore byte-identical | unit ESI M4U eX 72:1/72:0, ch 11 | done |
| 9.1 | 2026-12-01 | review | orchestrator + 3 reviewers | — | read both diffs in full | — | done; 11 findings triaged |
| 9.2+ | 2026-12-01 | review fixes | orchestrator (opencode-go/deepseek-v4.1-flash) | vinsynlib 60e1b7b 8a0b266 5df5336 9e8832d 5a5177a; ensqsqed 033ad18 55eebf2 0708793 13bec8c 6c31041 dc7cffe 793c910 b58a48b | ensqsqed 1114p/12s; vinsynlib 889p; both audit chains green | read-only `status` responded (unit present, nothing written) | done |
| 9.last | 2026-12-01 | report | orchestrator | vinsynlib run-log commit | both full suites green | read-only check ok | done |

### Notes / deviations / fed-back library fixes

(append as they happen)

- 1.3: the shared `SourceRow` gained `source_path` (the one provenance fact
  ensqsqed stored and the row type dropped); fed back as
  `ui/library: the source row carries the file path (from ensqsqed
  adoption)` at `5f7b67e`.
- 1.3 accepted mechanism deltas (library behaviour, not gaps): `escape`
  backs out of a search/filter/view before closing; `v` cycles three
  views (all / favourites / non-favourites) instead of two; dedupe is a
  two-press report-then-walk; the policy labels/order/default are the
  library's; a verified preview reports `played` through
  `PreviewResult` rather than appending "notes played" to the line.
- 1.3 consumer-side conversions (to do in Phase 4): the
  permanent-store choice moves into `EnsSender`'s mode question; the
  ui-state keys migrate once from `library_autopreview`/
  `library_autoplay`; `action_library` must open the bound default
  store rather than pass `None`; `categories` must be written as a
  scalar (the shared settings writer refuses list-holding files).
- 2.3: both `opencode/*-free` models returned "Free usage limit
  reached" (deepseek-v4.1-flash-free and hy4-flash-free); the chain fell
  through to `opencode-go/beam-free`, which served steps 2.3–2.5.
- 2.4: the old `favourites_only=False` bool was a trap — the shared
  `favourites` is tri-state and `False` means *non*-favourites. The
  wrapper maps the legacy default to `None`; step 2.5 removed the bool
  spelling entirely.
- 2.4a: after the cutover, `tools/dump_legacy_v1_fixture.py` would have
  written the shared shape; it now pins the legacy v1 DDL directly
  (nanosyned's pattern) and still reproduces the committed fixture
  byte for byte.
- 2.4: the shared `SyxRecord` has no `tier` field; the always-empty
  reserved column was removed from the project's rows, and the real
  tier is read through `DuplicateGroup.with_tiers`.
- 4.2: `opencode-go/beam-free` stopped mid-task after leaving coherent
  partial work; the chain's next free model
  (`opencode-go/iceman-contributor-free`) finished it. The work split:
  4.2 adds the factory (`build_library_screen`) and the config scalar
  migration without switching the app; 4.3a–d rewrite the TUI tests and
  switch the app, so every commit stayed green.
- 4.2: `config.toml` categories are now a scalar JSON string; a legacy
  TOML list is migrated on read (and before a save) so the shared
  settings writer's list guard cannot block the preview toggles.
- 4.3: the shared screen's `SyxLibrary.find_matches` is called
  positionally; the project's wrapper accepts `kind` as a
  positional-or-keyword argument.
- 4.3d: the old 1,470-line local screen is gone; `ensqsqed/library.py`
  is a re-export of `ensqsqed/syxdbui.py`, and the AST invariant now
  asserts the shared path has NO workers (the screen reads on the main
  thread and adapters do device I/O synchronously).
- 8.1 hardware pass (unit ESI M4U eX, send 72:1 / receive 72:0, base
  channel 11): full backup
  `/home/lentferj/temp/sqr_backup/everything_20261201-140247.syx`
  (68,627 bytes) plus CARDA/CARDB sound dumps and preset labels; focused
  INT backup `~/temp/ensq-syxdb-adopt-20261201/int_pre_test.syx`
  (16,320 bytes). Reads: `db-capture` inserted 80 sounds with 3
  duplicate warnings; `db-list` showed 80 rows with centred names.
  A non-permanent `db-send --sound 80=0` was NAKed by the unit (the
  prior run measured the same path as a read-back failure, not a store);
  the permanent `db-send --sound 80=0 --store-permanently` verified
  `INT slot 00: ok`, and a read-back capture showed "Movie Score" in
  slot 0. `EnsPreviewer` on hardware returned `verified`, `played=True`
  (audition fired), byte-exact 204/204 — the unit rewrites nothing on
  edit-buffer load. Restore: `sqcli restore` into RAM, then
  `store_sound_slots` for all 80 INT slots; `verified=True`, empty diff,
  and a fresh `read_internal_bank` compared byte-identical to the
  pre-test backup. Definition-of-done hardware gate: passed.
- 5.1: the `.sqs` delegation found a real gap: the library's `SqsFile.banks`
  concatenates a FORM's BODY chunks, but ensqsqed's single-sound banks are
  fixed-slot arrays that may start with an empty slot, so stream
  extraction shifts slots. Fed back as a new `SqsFile.bodies` field (raw
  BODY contents, one per chunk) with a library test
  (`bd5d3d6`). The ensqsqed adapter prefers `bodies` and keeps its own
  slot decoding. The previous agent had temporarily switched the venv to
  an editable vinsynlib checkout to stay green; the orchestrator
  reinstalled the git-branch dependency and verified `direct_url.json`
  pins `bd5d3d6`.
- 5.1: `test_malformed_no_form` now reads a FORM-less LIST as the
  library's valid empty listed container (`read_sqs == []`) instead of
  raising; the library's documented listed-dialect rule is the truth.
- 8.2 hardware pass (final regression, unit ESI M4U eX): fresh full
  backup `/home/lentferj/temp/sqr_backup/everything_20261201-152052.syx`
  (68,627 bytes) + CARDA/CARDB + labels; focused INT backup
  `~/temp/ensq-syxdb-adopt-20261201b/int_pre_test.syx`. `db-capture`
  inserted 80 with 3 warnings; permanent `db-send --sound 80=0` verified
  `INT slot 00: ok`; `EnsPreviewer` returned `verified`, `played=True`;
  permanent `store_sound_slots` restore verified, empty diff and a fresh
  bank read byte-identical. Definition-of-done gate: passed twice.

### Review findings and dispositions (step 9.2+)

Severities as triaged against the three reviews; every accepted finding
was fixed, none declined. Library fixes follow ground rule 8 and are on
`sysex-db-lib-adopt`; consumer fixes are on `ensqsqed:syxdb-library`.

- **1 (major) `SqsFile.bodies` mid-dataclass.** Moved the field after
  `dialect`/`dropped` and both constructors now pass every field by
  keyword, so an older positional build cannot silently shift the two
  trailing values into the body list. `vinsynlib 5df5336`.
- **2 (major) `--discard` outside the policy mutex.**
  `vinsynlib.syxdb.add_cli` gained `policy_aliases`; aliases join the
  same mutually exclusive group, mirror the canonical help, and are
  refused when there is no policy block to join. ensqsqed's `db-import`
  and `db-capture` pass `--discard` through it. Tests assert
  `--discard --no-dupe-check` (and the other pairs) exit 2, in both the
  library and the project. `vinsynlib 8a0b266`; `ensqsqed 033ad18`.
- **3 (major) native 32648 guard dropped.** Restored
  `body[:3] != b"\xf0\x0f\x06"` in `_decode_body`; a mixed native+valid
  `.sqs` now skips the native body in either file order instead of
  raising. `ensqsqed 55eebf2`.
- **4 (major) leaked tool-call artifact.** Deleted from
  `ensqsqed/docs/SYXDB-ADOPTION.md` (and the spurious trailing fence it
  had been appended to). `ensqsqed 0708793`.
- **5 (minor) adopter fence too loose.** `_ADOPTER_V1_REQUIRED_COLUMNS`
  is now the full shared column set minus `extra_digest`. Added a
  mid-migration rollback test (file byte-identical, `user_version`
  unchanged), an incomplete-shape refusal test, and a versionless
  adopter refusal test. `vinsynlib 60e1b7b`.
- **6 (minor) selection provenance dropped.** The library-selection send
  path now populates `tags`, `note`, `source_kind`, `source_label` and
  `source_path` on each `SourceRow`; the screen test asserts they ride
  the bank. `vinsynlib 5a5177a`.
- **7 (minor) no mixed-body assertion.** The mixed-body test now pins
  `SqsFile.bodies == [first, mixed, b""]`. `vinsynlib 9e8832d`.
- **8 (minor) stale capture failures.** `EnsCaptureSource.items()`
  resets `failures` before the device/busy refusals; a refused sweep
  reports an empty list, not the previous sweep's slots. `ensqsqed
  6c31041`.
- **9 (minor) config rewrite could drop data.** `_migrate_legacy_categories`
  is now a targeted, string/comment-aware replacement of only the
  top-level `categories` value; comments, unknown keys, tables and
  non-scalar neighbours survive byte for byte, and an unlocatable value
  is left alone rather than guessed. Tests cover preservation and a
  quoted `]` inside a category. `ensqsqed 793c910`.
- **10 (minor) search casing undocumented.** The shared search is
  case-insensitive where the legacy store was case-sensitive; named in
  `docs/SYXDB-ADOPTION.md` and here. `ensqsqed 13bec8c`.
- **11 (minor) sender docstring lied.** `EnsSender`'s docstring now says
  it checks the app's write gate before the mode question and refuses a
  locked gate, while the receiving screens still re-check. `ensqsqed
  dc7cffe`.

Post-review follow-up (second review pass): the categories migration's
top-level region was cut at the first line starting with `[`, so a
multi-line value whose continuation line opens a nested array hid a
top-level `categories` assignment after it and the migration silently
did nothing. The region now ends at a *real* table header, found by a
string/comment/array-aware scan (`_first_table_header`); tests cover
the nested-array value, and a genuine section still shadowing a nested
`categories`. `ensqsqed b58a48b`.

Post-fix verification: vinsynlib `889 passed` (ruff, format, mypy,
vulture clean); ensqsqed `1112 passed / 12 skipped` (lint, typecheck,
vulture, secrets green). Hardware was left read-only: the ESI M4U eX
(72:1 out / 72:0 in, channel 11) answered `sqcli status` with the
current sound `'  Movie Score' (204 bytes)`; nothing was sent or stored.

Deviation: the fixes were applied by the orchestrator itself (running
`opencode-go/deepseek-v4.1-flash`) rather than dispatched as fresh
subagents, because the resumed session's remaining budget was spent on
the fixes; the model-per-step table records the model that actually
served each commit.


Post-run re-check against the current library branch (2026-12-02):
ensqsqed's git pin was refreshed from `77dfa44` to the current
`sysex-db-lib-adopt` tip `a223959`, which carries the x5ded adoption and
its review fixes. Both suites were re-run against that tip: vinsynlib
`903 passed` (ruff, format, mypy, vulture clean); ensqsqed `1114 passed /
12 skipped` (lint, typecheck, vulture, secrets green). The new
codec-bearing adopter-v1 recompute was exercised against both real
legacy fixtures (`legacy_v1_library.db`, `legacy_v1_ensqsqed.db`): every
stored digest is unchanged, the recompute reproduces it, `extra_digest`
is empty, and the reserved `tier` column survives. The ESI M4U eX
answered `sqcli status`, and one `EnsPreviewer` pass on the installed
library returned `verified` / `played=True`; nothing was stored. The
consumer branch remains unpushed.
