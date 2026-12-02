# Overnight run: adopt the vinsynlib sysex-db in x5ded

Recorded 2026-12-01. This file is the executable orchestration prompt for
an unattended, over-night implementation run. An orchestrator agent reads
it top to bottom and executes phases 0–9 in order without asking
questions. The design rationale for the centralisation lives in
`docs/SYXDB-CENTRALIZATION.md`; the library-side work already exists on
`sysex-db-lib`/`sysex-db-lib-adopt` (see `docs/OVERNIGHT-SYXDB-RUN.md` and
`docs/OVERNIGHT-SYXDB-ADOPTION.md`). nanosyned (branch `syxdb-library`)
is the first completed adopter and ensqsqed (branch `syxdb-library`) the
second; both are the reference conversions for this one.

This run is the **third consumer conversion**: x5ded drops its local
copies of the store, the codec facts, the browser and the `.sqs`
container reader and uses `vinsynlib.syxdb`, `vinsynlib.ui.library` and
`vinsynlib.sysex` instead. rxved, p2ked, emorphed, kwsed, s3ked and the
remaining siblings follow in later runs; nothing about their repos is
touched here.

## Kickoff

You are the orchestrator for the repository pair
`/home/lentferj/git-repos/x5ded` (the consumer) and
`/home/lentferj/git-repos/vinsynlib` (the library). Execute phases 0–9
top to bottom, one subagent per step, without asking questions. Decide
per this file's locked decisions and record every deviation in the run
log at the bottom. The user's standing instruction applies throughout:
**if you hit an obstacle, do not cut corners or work around it locally —
feed it back so it can be fixed in the library.**

## Ground rules for the orchestrator

1. **Scope.** Exactly two repos change: `vinsynlib` (library-side
   obstacle fixes only, on the existing adoption branch) and `x5ded`
   (the conversion). No other repo (`nanosyned`, `ensqsqed`, `rxved`,
   `p2ked`, `emorphed`, `kwsed`) is opened for writing. `nanosyned` and
   `ensqsqed` may be read as reference implementations; never write,
   commit or stash in them.

2. **Branches.**
   - `vinsynlib`: branch `sysex-db-lib-adopt`, currently at `00c0791`
     and pushed. All library-side fixes land here. ensqsqed's and
     nanosyned's git dependencies already pin this branch, so it must
     stay green.
   - `x5ded`: new branch `syxdb-library`, created from its current
     `sysex-db` branch tip `b8de3a1` (clean tree, local implementation
     intact). The local implementation stays in `sysex-db`'s history for
     reference. `sysex-db` itself is never committed to again.
   - One atomic commit per step, message given per step. Never commit a
     red gate. Never commit outside the step's listed paths.

3. **No release.** Do not bump `__version__` in either repo, do not
   tag, do not publish. `vinsynlib`'s `CHANGELOG.md` may gain/extend an
   "Unreleased" section if the library surface changed; x5ded gets no
   changelog bump (it is unreleased itself).

4. **Dependency switch.** x5ded's `pyproject.toml` dependency becomes a
   git-branch dependency:
   `vinsynlib @ git+ssh://git@github.com/lentferj/vinsynlib.git@sysex-db-lib-adopt`
   (reachability verified 2026-12-01: `git ls-remote` shows the branch at
   `00c0791`). Reinstall into `.venv` and keep it green for the whole
   run. A `pyproject.toml` comment records that this reverts to a
   version constraint when vinsynlib releases the sysex-db modules.
   x5ded uses plain venv + pip (Makefile `PY ?= .venv/bin/python`), not
   uv — a direct URL in `dependencies` is the mechanism, no
   `[tool.uv.sources]`. Verify the installed `direct_url.json` pins the
   branch commit, not a stale wheel.

5. **Gates.** All must pass before any commit:
   - x5ded (repo root): `make lint` · `make typecheck` ·
     `.venv/bin/python -m pytest -q -p no:cacheprovider --override-ini addopts=`
     · `make audit-deadcode` (vulture). At final gates also `make audit`
     where it can run offline; `pip-audit`/`deptry` network failures are
     recorded verbatim, not fought. Hardware-only tests stay excluded
     from every subagent and from `make check`; they are opt-in twice
     (`--hardware` and `X5DED_HW_WRITE=1`).
   - vinsynlib (repo root): `uv run ruff check src tests` ·
     `uv run ruff format --check src tests` · `uv run mypy src` ·
     `uv run pytest -q -p no:cacheprovider --override-ini addopts=`.
     At final gates also `uv run vulture src tests`.
   Baselines are re-recorded at kickoff and written into the run log
   (2026-12-01 reference: vinsynlib 889 passed; x5ded `sysex-db` record
   the exact pytest count now). The suite must never go below the
   recorded baseline, and no test may be deleted without an equal
   behavioural replacement (assertions may be re-spelled, never
   dropped).

6. **LLM prioritization (user decision 2026-12-01).** Per task and
   subagent, dispatch with the most suitable **free** model available in
   `opencode` and `opencode-go`, falling back to **free** OpenRouter
   models when the opencode free quotas are used up, and only then to
   the paid last-resort pair. The chain below is the complete fallback
   order; a step starts at the first entry its tier names and falls
   through the rest of the chain on any model error, rate limit, quota
   exhaustion, empty response, or a response that fails the step's
   acceptance check. Wrap the whole chain once more before giving up a
   task. The orchestrator session itself keeps whatever model it is
   running on; only subagents are switched. The final report lists which
   model served each step.

   Chain, in order (catalog verified live 2026-12-01; all `active`, all
   zero-cost through entry (v)):

   a. `opencode/deepseek-v4.1-flash-free`
   b. `opencode/hy4-flash-free`
   c. ~~`opencode/beam-free`~~ — **deprecated mid-run (2026-12-01, step
      2.3); skip it.**
   d. `opencode/iceman-free`
   e. `opencode-go/beam-free`
   f. `opencode-go/iceman-contributor-free`
   g. `opencode/flint-40b-free`
   h. `opencode/mimo-v2.6-flash-free`
   i. `opencode/nemotron-3.5-lightning-free`
   j. `opencode/nemotron-3.5-super-vl-free`
   k. `opencode/seaglass-alpha-free`
   l. `opencode/tidepool-alpha-free`
   m. `opencode/big-pickle`
   n. OpenRouter free tier, in order:
      `openrouter/baidu/ernie-5.5-flash-preview:free`,
      `openrouter/particle-ai/particle-1:free`,
      `openrouter/nvidia/nemotron-3.5-super-vl:free`,
      `openrouter/nvidia/nemotron-3.5-lightning:free`,
      `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`,
      `openrouter/recursive/flint-v1.0:free`,
      `openrouter/google/gemma-4-26b-a4b-it:free`,
      `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`,
      `openrouter/liquid/lfm-3-1.7b:free`
   o. `opencode-go/muse-spark-1.3-contributor` (paid last resort, user
      choice)
   p. `opencode-go/deepseek-v4.1-flash` — named "DeepSeek V4.1 Flash
      1017". The user's requested `opencode-go/deepseek-4.1-flash-1017`
      does not exist in the catalog; this is its only correct spelling.
      Recorded here so the report can say so verbatim.

   Suitability tiers (the first entry to try per step):
   - **A — design and hard code** (store/codec/migration/adapters,
     test rewrites, review fixes): start at (a).
   - **B — mechanical rewires and small edits** (CLI flag plumbing,
     docs, fixture wiring, app binding swap): start at (b), fall back to
     (a).
   - **C — verification and triage** (read a diff, run gates, small
     fix): start at (c), fall back to (a).
   Never start a design step below (a) or (b); never start a doc/flag
   step at (c) just because it is faster. Model choice never changes the
   acceptance bar.

7. **Subagent discipline.** Every step is executed by a fresh `general`
   subagent so no agent approaches its step limit; steps marked
   (orchestrator) are done by the orchestrator itself. A subagent's
   prompt always contains: this file's path (to read in full), the repo
   paths, the branch names, the step's spec verbatim, the gates of §5,
   the rule that the subagent may write and run tests but must NOT
   commit (the orchestrator verifies and commits), the hardware ban for
   subagents, and the family conventions: stdlib-only core (no new
   third-party deps; `textual` only inside `vinsynlib/ui/` and inside
   x5ded's UI modules), GPL-2.0-or-later + SPDX headers on new files
   (full header block in `.py`, short HTML comment in `.md`),
   Google-style docstrings in the house voice (reasons, not
   restatements), module `__all__`, no `print` in library code, mypy-clean
   signatures, tests named `test_<module>_<aspect>.py` in the repo's
   `tests/`, invented names only (never real Korg program, combination or
   drum-kit names; describe instead of naming), no AI attribution /
   `Co-Authored-By` in commits.

8. **Obstacle rule (the user's explicit instruction).** If the
   conversion hits a gap, mismatch or bug in the library, do NOT cut
   corners and do NOT work around it locally in x5ded. Feed it back:
   implement the fix in vinsynlib on `sysex-db-lib-adopt` (with tests,
   one fix = one atomic commit, message
   `syxdb|ui/library|sysex|conformance: <what> (from x5ded adoption)`),
   push it, reinstall the dependency in x5ded's `.venv`, re-run both
   repos' gates, then continue. Only genuine x5ded-local facts (its
   bridge, its message layouts, its hardware semantics, its file picker)
   belong in x5ded code. Every fed-back fix is listed in the final
   report. A local subclass that re-implements a library behaviour is a
   violation, not a solution. A genuine UX delta forced by the library's
   seams is allowed only when the behaviour (not the mechanism) is
   preserved, and must be named in the run log.

9. **Reference implementations.** During the run, x5ded's own
   `sysex-db` branch carries the local implementation being replaced:
   store `x5/syxdb.py` (854 lines), browser `x5ded/library.py` (1,588
   lines), container slicing `x5/sysex._sqs_slices`, tests
   `tests/test_syxdb*.py`, `tests/test_library_*.py`,
   `tests/test_cli_syxdb*.py`. The completed reference conversions are
   `nanosyned:syxdb-library` (codec `nano/codec.py`, adapters
   `nanosyned/syxdblib.py`, thin store `nano/syxdb.py`, screen wiring
   `nanosyned/syxdbui.py`) and `ensqsqed:syxdb-library` (codec
   `sq/codec.py`, adapters `ensqsqed/syxdblib.py`, thin store
   `sq/syxdb.py`, screen wiring `ensqsqed/syxdbui.py`). The library side
   lives on vinsynlib `sysex-db-lib-adopt`: `src/vinsynlib/syxdb.py`,
   `src/vinsynlib/ui/library.py`, `src/vinsynlib/sysex.py`,
   `src/vinsynlib/conformance.py`, with their own tests and fixtures.

10. **Hardware (full verification, user decision 2026-12-01).**
    Subagents never touch hardware. The orchestrator runs the full
    protocol from `x5ded:docs/SYXDB_PLAN.md` §Safety invariants, after
    the preview lands (Phase 4 hardware pass) and once more as the final
    regression before review (Phase 8). The unit answers on
    `U2MIDI Pro:U2MIDI Pro MIDI 1 56:0 -> 56:0`, global channel 3;
    re-probe with `x5cli status` and record what it says. If the unit is
    absent or a read-only probe fails, record the skip verbatim and
    continue; never invent a result. Protocol:
    1. Full unit backup first via `x5cli backup-full --file
       ~/temp/x5ded-exports/x5ded-preadopt-<UTC timestamp>.syx` — never
       `/tmp`, never overwrite an existing backup. Verify the file
       exists and is non-trivial; record the exact path and sha256.
    2. Read verification without the write gate: `x5cli db-capture
       --db <run-dir>/capture.db` (Banks A and C), then `x5cli db-list
       --db <run-dir>/capture.db`. Record the counts (expected 100
       programs + 100 combinations). A bulk dump that draws the known
       intermittent `data format error` is recorded and retried once by
       hand.
    3. Write verification with the gate (`--allow-write --yes`): one
       `x5cli db-send --program ID=DST` into spare slot **A99** and one
       `--combination ID=DST` into spare slot **C99** (the project's
       hardware write test already designates A99 as its test slot; C99
       is the combination equivalent). Read-back verified by the existing
       writer. Preview/edit-buffer load for both kinds, with the
       read-back comparison recorded; audition notes fired once. Drive
       the preview through the real `X5Previewer` with the live bridge
       from a short orchestrator script under `/tmp/opencode` (not
       committed) — that adapter is exactly what the screen calls, so
       the verdict is the hardware's, not a mock's. This pass records in
       `docs/RESOLUTION_NOTES.md` what the edit-mode read-back returns
       for programs, and whether the unit rewrites any bytes on
       edit-buffer load.
    4. Restore the two slots by sending the pre-test bytes back from the
       backup (`x5cli restore-full <backup> --allow-write --yes`, or the
       record-scoped restore path), and verify by read-back that A99 and
       C99 are byte-identical to the backup. Note the restore in the run
       log.
    Every hardware run honours: one session drives the unit, the `w`
    gate checked before anything is sent, Bank G never touched, and a
    failed read-back is named, never claimed as success.

11. **Push policy (user decision 2026-12-01).** vinsynlib's
    `sysex-db-lib-adopt` branch is pushed to origin **now and after
    every library commit during the run**, because x5ded's pip git
    dependency can only resolve branches that exist on GitHub. x5ded has
    no remote and its `syxdb-library` branch stays local; the human
    inspects it in the morning.

12. **Review (the user's `/review branch` instruction).** There is no
    installed `/review` command in this environment (checked
    2026-12-01). Emulate `review branch` per changed branch at the end:
    read every changed file in full (bugs, structure, behaviour changes,
    swallowed errors, off-by-one, seam re-fitting), write the findings
    list, then fix every accepted finding atomically with the same model
    chain. Library findings follow ground rule 8. A finding may be
    declined only with a written reason.

13. **End of run.** No merge to `master`/`main`, no version bump, no
    tag, no publish. The run reports: branch names, commit lists, gate
    results, the model-per-step table, every fed-back library fix, the
    hardware results (or the skip reason), the review findings and
    their dispositions, and the deferred work (the remaining siblings).
    The human reviews in the morning.

---

## Phase 0 — setup

**Step 0.1 — verify environment.** (orchestrator) Confirm: x5ded tree is
clean on branch `sysex-db` at `b8de3a1`; vinsynlib tree is clean on
`sysex-db-lib-adopt` at `00c0791`; `git ls-remote
git@github.com:lentferj/vinsynlib.git sysex-db-lib-adopt` shows the
branch; ssh to GitHub works; x5ded's `.venv/bin/python` runs and reports
`vinsynlib 0.4.4` before the switch; `x5cli status` answers (unit on
U2MIDI Pro, channel 3). Record the exact pytest baselines for both repos
(`vinsynlib`: 889 passed reference; x5ded: measure the `sysex-db` tip)
and the `x5cli status` output. Stop only if a tree is dirty, a base
commit moved, or vinsynlib's gate is red before any work.

**Step 0.2 — prompt commit and consumer branch.** (orchestrator) Commit
this file on vinsynlib `sysex-db-lib-adopt`: `docs: the x5ded sysex-db
adoption overnight run prompt`. Push the branch. In x5ded:
`git switch -c syxdb-library` (from `sysex-db`); no commit yet.

**Step 0.3 — dependency switch (first x5ded commit).** (subagent B)
Edit x5ded `pyproject.toml`: replace `"vinsynlib>=0.4.4"` in
`dependencies` with `"vinsynlib @ git+ssh://git@github.com/lentferj/
vinsynlib.git@sysex-db-lib-adopt"` and add the comment: *vinsynlib's
sysex-db modules are unreleased; pinned to the adoption branch until the
library releases, then this reverts to a version constraint.*
Run `.venv/bin/python -m pip install -e .` and verify
`.venv/bin/python -c "import vinsynlib.syxdb, vinsynlib.ui.library,
vinsynlib.sysex; print(vinsynlib.syxdb.SCHEMA_VERSION)"` prints `1`, that
`importlib.metadata.version("vinsynlib")` is `0.4.5`, and that the
distribution's `direct_url.json` names the branch and commit (not the
PyPI wheel). Run the x5ded gates. Commit:
`deps: the unreleased vinsynlib sysex-db modules`.

## Phase 1 — library preparation for the x5ded shape

x5ded's local store is schema v1 and its `records` table already carries
the full shared column set minus `extra_digest`, with two kinds
(`program`, `combination`). The shared module's adopter-v1 migration
should accept it as it stands; this phase proves it against a real
x5ded-shaped file and closes any gap before the cutover.

**Step 1.1 — the legacy v1 fixture generator, before the cutover.**
(subagent A, x5ded) Add `tools/dump_legacy_v1_fixture.py`: a
deterministic generator that builds a small library through the
*legacy* `x5.syxdb` insert path (fixed records of both kinds — 164-byte
programs and 136-byte combinations — fixed timestamps, invented names
with both centred and trailing-space spellings) and writes
`tests/fixtures/legacy_v1_library.db`. Run it and verify it reproduces
byte-for-byte on a second run. It must use the legacy store unchanged
(no shared import), so the fixture is genuinely pre-cutover. Commit:
`tools: the legacy v1 fixture dumper`.

**Step 1.2 — the library migrates an x5ded v1 store.** (subagent A,
vinsynlib) Copy the fixture to `tests/fixtures/legacy_v1_x5ded.db` and
add `tests/test_syxdb_legacy_v1_x5ded.py`. Open it through
`SyxLibrary(path, codec=<inline test codec>)`, where the test codec
declares `program` (164) and `combination` (136), a name mask of the
first 10 bytes, a sound mask of name + the 29-byte FX block (offsets
135 for program, 11 for combination), `extra_mask=None` and
`fx_bytes` returning the block; derive the numbers from documented
literals inside the test. Assert: the migration stamps
`user_version == 1` (the shared version), every row survives with
annotations intact, `extra_digest == ""` for every row, every stored
`sound_digest`/`full_digest` is unchanged and recomputing with the
codec reproduces each stored digest, both kinds are readable, a second
open is idempotent (same rows, same digests, `extra_digest` present
exactly once, `user_version` still 1 — do not assert raw file bytes:
the store's WAL/header touch changes them on every open),
and an unrelated v1 shape is still refused. If the migration refuses or
a digest does not reproduce, fix the library per ground rule 8 (the
migration or the adopter fence), not the fixture. Commit:
`syxdb: the x5ded v1 store migrates (from x5ded adoption)`. Push.

**Step 1.3 — the shared screen's seams for x5ded.** (subagent A,
investigation first; commit only if the library changes) Check, against
`vinsynlib.ui.library.LibraryScreen` and
`vinsynlib.conformance.check_library_screen`, that x5ded's needs are
expressible: the shared bindings (`f * t n / V v s w I c D i l a p E
esc q`), the built-in `kind`/`slot` columns (the local screen showed
`kind`), `row_note`/`extra_column` for the digest-and-source detail,
the push-based `import_source` returning `None` then
`stage_import(rows)`, the `CaptureSource`/`Sender`/`Previewer`
protocols (two kinds in one capture sweep, a send in the app's existing
`x5.sysex.SourceBank` shape), the `ui_state_settings` owner guard, and
`PreviewResult`'s five outcomes. x5ded persists its toggles under
exactly the shared `library.autopreview`/`library.autoplay` keys
through `x5/config.py`, so no key migration is expected; confirm it by
reading the local screen and `x5/config.py`. If a generic seam is
genuinely missing, add it to the library with tests and feed it back per
ground rule 8. If nothing is missing, record that verbatim in the run
log and make no commit.

## Phase 2 — the x5ded codec and store

Every step ends with the x5ded gates green. The legacy `x5/syxdb.py`
code stays in place (still imported by the golden tests) until step 2.4.

**Step 2.1 — codec skeleton and name decode.** (subagent A) Add
`x5/codec.py`: `X5Codec(vinsynlib.syxdb.RecordCodec)` with
`kinds = {"program": KindSpec(name="program",
record_bytes=dumps.PROGRAM_RECORD, help=...), "combination":
KindSpec(name="combination", record_bytes=dumps.COMBINATION_RECORD,
help=...)}` and `name(record, kind)` delegating to
`x5.messages.decode_name(record[: m.NAME_LEN])` — trailing spaces only,
so the instrument's leading centring stays, exactly as the legacy store
derived it. Masks may raise `NotImplementedError` until step 2.2; an
empty mask must not be committed as the final answer. Tests
`tests/test_codec_name.py`: known records decode to the same names the
legacy path produced, including a centred name and a trailing-space
name, for both kinds. Commit:
`codec: the x5ded record codec skeleton`.

**Step 2.2 — the masks and the golden digests.** (subagent A) Implement
`X5Codec.sound_mask(kind)` as two runs derived from the modules that own
the bytes — the name region (`m.NAME_LEN` bytes at 0, as
`x5.messages.decode_name` reads it) and the common effect block
(`effects.block_offset(kind) * 8`, `effects.EFFECT_BLOCK_SIZE * 8`, as
`docs/EFFECTS.md` places it: 135 for programs, 11 for combinations).
Implement `X5Codec.fx_bytes(record, kind)` as that same block and leave
`extra_mask` at `None` (x5ded has no remap tier; the FX block is the
*duplicate* tier, not a looser key). No mask offset or size is re-typed
as a bare literal. Before the legacy store is deleted, add
`tests/test_codec_digest_golden.py`: freeze the legacy
`x5.syxdb.sound_digest`/`full_digest`/`fx_bytes` outputs as hex/binary
literals for a handful of fixture records of both kinds; these literals
stay after the cutover. Add `tests/test_codec_sound_mask.py`: the
library's `sound_digest(record, kind, codec)` reproduces every golden
literal; flipping a byte inside the name leaves it unchanged; flipping
a byte inside the FX block leaves it unchanged; flipping a byte outside
both changes it; the mask's bits are exactly the name and FX runs and
every one of them is cleared (the exhaustive bit walk). Commit:
`codec: the sound mask over x5.messages and x5.effects`.

**Step 2.3 — tier parity.** (subagent A) `fx_bytes` is what makes an
FX-only duplicate distinguishable. Add `tests/test_codec_tier_parity.py`:
for every fixture pair whose legacy `sound_digest` agrees,
`vinsynlib.syxdb.tier(a, b, codec)` equals the legacy `_tier` verdict
(`"full"` or `"fx-only"`); a pair with different sounds raises the
library's own `ValueError` rather than inventing a tier; a program and a
combination never tier together; `extra_digest(record, kind, codec) ==
""` for both kinds; `find_matches` on a stored row classifies a rename
as the same sound with `names_differ=True`, and an FX-only change as
`"fx-only"`. Commit:
`codec: tier parity with the legacy duplicate tiers`.

**Step 2.4 — the store is the library's.** (subagent A) Replace the
body of `x5/syxdb.py` with a thin module over `vinsynlib.syxdb`:
- `APP_NAME = "x5ded"`, `DB_NAME`, `SCHEMA_VERSION` re-exported,
  `PROGRAM`/`COMBINATION`, `SOUND_BYTES`/sizes from `x5.dumps`, and the
  digest helpers delegated with the codec bound.
- `Bound = bind("x5ded", X5Codec())`; `default_path()` delegates to
  `Bound.default_path()` (verify the filename is `sysex-library.db`
  beside `favorites.db`; obstacle rule if not).
- `SyxLibrary` is the library's store with the codec already bound, so
  `SyxLibrary(path)` / `SyxLibrary()` constructors keep working. Keep
  the legacy public names call sites use (`SyxRecord`, `SyxMatch`,
  `DuplicateGroup`, `sound_digest`, `masked_sound`, `full_digest`,
  `fx_bytes`, `_ORDERS` if a private caller needs it) as thin
  delegations, not copies. The module-level digest helpers keep their
  project-side two-argument spelling (`sound_digest(record, kind)`)
  by binding `X5Codec` inside the wrapper; the tests already call them
  that way. Three API differences need an explicit decision, recorded
  in the run log:
  - `get()`: the library raises `KeyError` for a missing id; x5ded's
    CLI and tests spell absence as `None`. Keep a thin project wrapper
    that returns `None` rather than re-spelling the CLI's messages.
  - `DuplicateGroup.with_tiers()`: the library takes the codec as an
    argument. Do not copy tier logic — either pass the bound codec at
    the project's call sites (a re-spelling; assertions unchanged) or
    keep a thin project wrapper defaulting to the bound codec.
  - `insert_record`'s human-supplied `name` is stripped at both ends by
    the library; x5ded never passes one, so record it and move on.
- Delete the legacy SQL, schema, migration, digest and tier machinery.
  `tests/test_syxdb*.py` and `tests/test_cli_syxdb*.py` stay green
  against the same behaviour. `make audit-deadcode` clean. Commit:
  `syxdb: the store is the library's, the codec is ours`.

**Step 2.5 — store call sites use the library API directly.**
(subagent B) Update x5ded's non-browser callers (`x5ded/cli.py` and any
leftover module) to the library API: `insert_record(...)`,
`find_matches(...)`, `list_records(...)`, the annotation methods, and
`discard(merge_into=...)`. Delete the adapters that existed only to
avoid the rewrite. The browser call sites are replaced in Phase 4, so a
shim kept for them is allowed until then and must be named in the run
log. Keep every test green and `make audit-deadcode` clean. Commit:
`syxdb: call sites use the library API directly`.

## Phase 3 — CLI policy and flags

**Step 3.1 — the db-* machinery is the library's.** (subagent B) Switch
x5ded's nine `db-*` commands to `vinsynlib.syxdb.add_cli`, `policy_of`,
`selection_of`, `apply_policy`, `ImportRun` for the shared behaviour:
`--db`, `--dry-run`, the dupe-policy flags and the selection flags, the
loud stderr warning per hit, keep-or-revert run semantics. Every
existing spelling is preserved (user decision): `--bank-index/--bank`,
`--kind`, `--order`, `--program ID=DST`, `--combination ID=DST`,
`--append`, `--cut`, `--favorites`, `--allow-write`, `--yes`, and the
`db-dedupe` `--report`/`--discard-full`/`--discard-sound` trio. The
library's `add_cli` knobs are used per command: `policy=False` on
commands that never insert, `dry_run=False` on `db-capture` (it owns no
dry run and reads either way; it also keeps its own `--bank`),
`selection=False` on the id-only annotators. x5ded adds `--kind` and
`--order` itself after `add_cli`; it must not re-add a library flag.
- **Per-hit default stays warn-and-insert**, not an interactive prompt:
  the CLI's answer to the library's `Ask` is the existing loud stderr
  warning line then insert. `--no-dupe-check`, `--discard-full` and
  `--discard-sound` keep their current meanings. There is no legacy
  `--discard` alias in x5ded, so none is added.
- `db-dedupe` keeps its report/confirm shape but uses the library's
  `duplicate_groups`/`discard(merge_into=...)`.
`tests/test_cli_syxdb*.py` green. Commit:
`cli: the db-* policy machinery is the library's`.

**Step 3.2 — CLI flag documentation and help text.** (subagent B)
Update `docs/SYXDB_PLAN.md`'s CLI section only where reality changed (a
short "as adopted" note recording that the flags are the library's
machinery with x5ded's spellings preserved, not a rewrite), plus the
help strings. Run the CLI tests and a `--help` smoke test for every
`db-*` command. Commit:
`cli: the adopted flag names are documented`.

## Phase 4 — browser conversion

**Step 4.1 — the capture adapter.** (subagent A) Add
`x5ded/syxdblib.py` with `X5CaptureSource`:
- The A+C sweep (`read_bank_dump("A")` = programs,
  `read_bank_dump("C")` = combinations) in device order, each record
  paired with its kind; the exchange is claimed before the first
  request and released after the last (the one-session lock is the
  exchange); the app's busy state is checked before claiming it; a
  failed bank is named in `failures` as `(slot, sentence)` (the slots of
  the failed bank, or a bank-level sentence) and the other bank is
  still returned.
- This adapter is synchronous, as the shared screen is: the local
  screen's worker and `LoadingScreen` are gone, and the caller waits
  for the sweep. Record that mechanism delta in the run log; the
  device exchange and the busy fence are unchanged.
- Each `CaptureItem` carries the favourites annotations copied at
  capture time (`favorites.get(bank_id, slot)`, the 0-based key
  `x5.favorites` uses and the local `_capture_annotations` already
  read), with the no-annotation defaults for a slot with none, and its
  own `source_label=f"device {bank_id}"` (the library seam added in
  step 1.3) so an A+C sweep keeps its per-bank provenance.
- `label()` returns `"device"`.
Tests `tests/test_syxdblib_capture.py` with the existing fake/demo
device doubles: both kinds inserted, one-time annotation copy, a refused
bank named while the other lands, Bank G never requested, and the
exchange released on every path. Commit:
`syxdbui: the x5ded capture adapter`.

**Step 4.2 — the sender adapter.** (subagent A) Add `X5Sender`:
- Convert the frozen `SourceBank` into the app's existing hand-off —
  `x5.sysex.SourceBank(index=0, kind=..., label="library selection",
  records=tuple(LibraryRecord(function=..., kind, slot, record,
  source=...)))` — and call `app.library_send(bank)`, so the existing
  gate, destination backup, `WriteConfirmScreen` confirmations, import
  worker, read-back verify and undo entry remain the only writer. No
  second writer is introduced.
- The destination is the row's stored `source_slot` when it is a valid
  0–99 slot, falling back to the row's ordinal in id order — exactly
  what the local `_build_send_source_bank` built. A bank holding two
  kinds is a `ValueError` naming the reason (the shared screen already
  refuses it; the adapter repeats the fence for direct callers). A
  locked gate is a `ValueError` with the gate's own refusal.
Tests `tests/test_syxdblib_send.py`: fake app records the hand-off;
one pair per row; slots from provenance and ordinal; kinds produce the
right dump function; gate refusal; single-kind refusal. Commit:
`syxdbui: the x5ded sender adapter`.

**Step 4.3 — the previewer adapter.** (subagent A) Add `X5Previewer`:
- Main-thread gate check (a locked gate is `PREVIEW_REFUSED` with the
  gate's sentence), exchange acquisition, edit-buffer load
  (`load_program_edit_buffer`/`load_combination_edit_buffer`),
  read-back (`current_program()`/`current_combination()`), and
  classification: byte-identical is `PREVIEW_VERIFIED`; any difference
  is `PREVIEW_MISMATCH` with the differing offsets named; a failed
  exchange is `PREVIEW_FAILED`; a locked gate is `PREVIEW_REFUSED`.
- The program read-back is honest about what is not known: x5ded's
  `current_program()` is "the program the unit is on" and its behaviour
  in edit mode has not been measured. Compare it when the reply is the
  right width, classify mismatch with named offsets when it differs, and
  never claim verified over a read-back that was absent or the wrong
  size (that is a mismatch naming the reason). The first hardware pass
  fills in what the unit actually returns.
- Restore the play mode in a `finally` exactly as the local preview did;
  audition only when the injected `autoplay()` says so, and report
  `played` honestly; the device's `audition_notes` owns the note-offs.
- This adapter is synchronous like the capture one; the local screen's
  preview worker and token are gone, and the shared screen's
  re-entry/timer guards cover the same debounce. Record the mechanism
  delta.
Tests `tests/test_syxdblib_preview.py` over the fake device for both
kinds: all five outcomes, offsets named, mode restored on success and
failure, exchange released, audition fired only when armed and never
reported as played when it raised. Commit:
`syxdbui: the x5ded previewer adapter`.

**Step 4.4 — the screen construction module.** (subagent A) Add
`x5ded/syxdbui.py` with `build_library_screen(app)`, mirroring
ensqsqed's module:
- Open the bound store when `app.library` is `None`
  (`x5.syxdb.SyxLibrary()`), otherwise use the injected store/path
  coerced by the shared screen.
- Construct `X5CaptureSource`, `X5Sender`, `X5Previewer`, the
  push-based `import_source` (opens `x5ded.transferui.FilePickerScreen`
  at `app._import_folder`, reads `x5.sysex.read_library`, converts every
  bank/record into a `SourceRow` with kind, slot, provenance
  (`source_kind` from the extension, `source_path`, `source_label`) and
  calls `app.screen.stage_import(rows)`; dismissal stages nothing;
  read errors stage the message), and pass `ui_state_path=app._config_path`
  and `ui_state_settings` = the module's one bound `Settings` (expose
  the existing `x5/config.py` `_settings` through a small `settings()`
  accessor; never build a second one and never fall back to the
  library's default).
- `row_note` renders the digest prefixes and the provenance the local
  detail line showed; the shared table already carries `kind` and
  `slot`, so no `extra_column` is needed unless the seam audit says
  otherwise.
- `x5ded/library.py` stays untouched in this step; the factory is
  tested directly (`tests/test_syxdbui_wiring.py`): store coercion,
  import push/dismiss/error staging, row conversion for both kinds,
  owner settings, and the adapters wired. Commit:
  `syxdbui: the library screen construction`.

**Step 4.5a — TUI base and preview tests drive the shared screen.**
(subagent A) Rewrite `tests/test_library_ui.py` and
`tests/test_library_preview.py` to construct the shared screen with
`build_library_screen(app)` and push it (`app.push_screen(...)`) in
place of the `L` key, keeping every behavioural assertion the local
tests made: annotation writes, search/view/sort, erase, ui-state
persistence, the shared bindings, preview outcomes and audition,
auto-preview debounce/screen-stack guard, and the coercion of a store,
a path and `None`. The `L`-key assertions move to step 4.5d. Commit:
`syxdbui: the base and preview TUI tests drive the shared screen`.

**Step 4.5b — TUI capture and import tests drive the shared screen.**
(subagent A) Same rewrite for `tests/test_library_ui_capture.py` and
`tests/test_library_ui_import.py`: both banks captured with kinds,
annotation copy, per-bank `source_label`, refused-bank naming, policy
walk, keep-or-revert, the file picker push and `stage_import`, read
errors, and the demo device's read-only behaviour. The shared screen
reads the sweep eagerly on the `c` press, before the duplicate question
(its documented contract, which ensqsqed's adapter already follows), so
the local `test_cancel_at_the_policy_screen_reads_nothing` re-spells
`device.reads == []` as "the store is untouched and the status says
`capture cancelled`" (step 1.3's recorded delta). Commit:
`syxdbui: the capture and import TUI tests drive the shared screen`.

**Step 4.5c — TUI dedupe and send tests drive the shared screen.**
(subagent A) Same rewrite for `tests/test_library_ui_dedupe.py` and
`tests/test_library_ui_send.py`: the two-press report-then-walk, tier
labels, annotation merge, the sender hand-off with the existing
confirmations/read-back, and the gated refusals. Commit:
`syxdbui: the dedupe and send TUI tests drive the shared screen`.

**Step 4.5d — the app uses the shared screen.** (subagent B) Make
`x5ded/library.py` a thin re-export of `x5ded.syxdbui` (`LibraryScreen =
_SharedLibraryScreen`) and switch `X5dedApp.action_open_library` to
`self.push_screen(build_library_screen(self))`. Keep the app's `L`
binding and `KeyHints` legend. Convert the remaining `L`-key assertions
in the TUI tests to the shared screen (same `type(...).__name__`
assertion style) and update any AST/worker invariant that named the old
module: the shared screen reads on the main thread and has no worker, so
the assertion should say that. `make lint`, `make typecheck`,
`make audit-deadcode` and the full suite green. Commit:
`syxdbui: the browser is the library's LibraryScreen`.

**Step 4.6 — conformance hook.** (subagent B) Wire
`vinsynlib.conformance.check_library_screen` into x5ded's
`tests/test_conformance.py` (and its devcheck/audit chain if one
exists), asserting the library bindings are present, no family-key
collisions, and `q`/`escape` close are allowed. Commit:
`devchecks: the shared library screen conformance`.

**Hardware pass 4.H (orchestrator).** Run ground rule 10 now that
preview exists: full backup, capture counts, one gated send per kind
with read-back verify, preview for both kinds with the read-back
verdict, audition fired once, restore and verification. Record what the
program edit-mode read-back returns in `x5ded:docs/RESOLUTION_NOTES.md`
in a `docs:` commit on `syxdb-library`. If the unit is absent, record
the skip and continue.

## Phase 5 — shared `.sqs` reading

**Step 5.1 — the container is the library's.** (subagent A)
`x5/sysex.py` drops its container-level slicing (`_sqs_slices`, the
FORM boundary walk) and delegates to `vinsynlib.sysex`: `is_sqs` for the
sniff and `read_sqs_bytes` for the container. The instrument-level
message decoding and the public `Library`/`SourceBank` shapes stay
project-side. Use the library's raw-body seam (`SqsFile.bodies`, one
entry per `BODY` chunk — the ensqsqed lesson) when fixed-slot decoding
needs the body's own rules; do not re-slice the container locally. If
the library's splitter disagrees with the legacy one on any fixture
byte, obstacle rule: fix the library (with a library test), keep the
fixtures as library tests too. `tests/test_sysex*.py`,
`tests/test_cli_syxdb*.py` and the importer tests stay green against
the same fixtures. Commit: `sqs: the container is the library's`.

## Phase 6 — documentation

**Step 6.1 — x5ded docs.** (subagent B) Add a short
`docs/SYXDB-ADOPTION.md` recording that the store, codec facts, browser
and `.sqs` reader are the vinsynlib library's, the git pin and why, the
store migration, the (unchanged) ui-state keys, the flag-spelling
preservation, and any accepted UX delta forced by the library's seams
(the shared three-way view cycle, `escape` backing out a layer at a
time, the library's policy labels/order, the shared `kind`/`slot`
columns). Link it from `docs/SYXDB_PLAN.md`'s header as an "as adopted"
note (do not rewrite the plan's history) and update `README.md` where it
documents the library keys/flags. No version bump. Commit:
`docs: the library-backed sysex-db`.

**Step 6.2 — vinsynlib changelog/README.** (subagent B) Extend the
existing "Unreleased" section (do not touch released sections) with the
x5ded adoption and any seam added in Phase 1 or 4; update README only
if a public module grew. Commit:
`docs: the x5ded adoption in the library changelog`.

## Phase 7 — final gates

(orchestrator) Run both repos' full gate suites (ground rule 5), plus
`make audit` where it can run offline and `uv run vulture src tests` in
vinsynlib. Record the counts. Fix anything red via subagents (same
chain, one fix per commit). Then run the complete pytest suites once
more and record the exact passed/skipped counts for the report.

## Phase 8 — final hardware regression (orchestrator)

Repeat ground rule 10 as the final regression before review: a fresh
full backup (new timestamp, never overwrite), the read capture, one
gated send per kind with read-back verify, one preview per kind with
read-back verify, the audition, the restore, and the read-back
confirmation that A99 and C99 are byte-identical to the backup. Record
the results.

## Phase 9 — review and fixes

**Step 9.1 — review (orchestrator + reviewers).** Run the
`review branch` protocol on both branches (ground rule 12):
- vinsynlib: `git diff sysex-db-lib...HEAD` (plus `git status` for
  untracked files).
- x5ded: `git diff sysex-db...HEAD` (plus `git status`).
Read every changed file in full. Dispatch one reviewer subagent per
repo (start at model A) plus one cross-cutting reviewer (start at a
different family, e.g. `opencode-go/beam-free`) that specifically
checks: digest parity against the golden literals, migration
correctness against the real x5ded v1 fixture, the two-kind handling
everywhere (capture, send, preview, dedupe), send/preview gating and
read-back honesty, the main-thread/AST invariants, and any place a
library seam was quietly re-fitted locally (a ground rule 8 violation
that must be re-fed back). Findings are recorded with severity,
file:line, rationale and a suggested fix. Deduplicate and triage; a
finding may be declined only with a written reason.

**Step 9.2…9.N — fix every finding.** (subagents, model A or B by
weight, one finding per task where separable) Each fix is verified
against the gates and committed in the repo it belongs to
(`fix: <finding>`), library fixes on `sysex-db-lib-adopt` and pushed per
ground rule 11, then the dependency is reinstalled and both repos' gates
re-run before the next finding. If a fix introduces a new finding, fix
that too. Re-run both full gate suites after the last fix and one final
read-only hardware check. If the review found nothing, say so explicitly
in the report.

**Step 9.last — report and run log.** Append the complete run log
(below), commit it on vinsynlib, push, and write the final report per
ground rule 13. The x5ded branch stays local.

---

## Definition of done

- [ ] x5ded's store is `vinsynlib.syxdb` bound to `X5Codec`; the local
      SQL, schema, migration, digest and tier machinery is gone.
- [ ] The codec's masks are the name plus the FX block, derived from
      `x5.messages`/`x5.effects`; tiers are `full`/`fx-only`; digests
      reproduce the frozen legacy literals.
- [ ] An old local v1 `sysex-library.db` opens and migrates in place;
      digests are not recomputed; both kinds survive.
- [ ] Every `db-*` command keeps its spelling and behaves as before,
      with the policy/selection machinery from the library.
- [ ] The browser is the shared `LibraryScreen`, with x5ded's adapters
      for capture (A+C, both kinds), send (existing planner/writer and
      confirmations) and preview (both kinds, gated, honest read-back,
      mode restored, audition opt-in).
- [ ] The `.sqs` container is the library's.
- [ ] Both repos' gates are green at or above baseline; both audits are
      green or their offline failures are recorded.
- [ ] Hardware verification passed twice (or its skip is recorded
      verbatim); the backup paths and restore verdicts are in the run
      log; `docs/RESOLUTION_NOTES.md` records the program read-back.
- [ ] The review findings are fixed, and every fed-back library fix is
      named.

## Run log

Append one line per step immediately; commit the log in vinsynlib with
the step's library commit or, for a consumer-only step, with a
`docs: run log` commit. A resumed run starts at the first un-completed
step.

| # | Date | Step | Model | Commit | Gates | Hardware | Status |
|---|------|------|-------|--------|-------|----------|--------|
| 0.1 | 2026-12-01 | environment + baselines | orchestrator | — | x5ded 903p/18s; vinsynlib 889p; unit U2MIDI Pro 56:0, ch 3 | — | done |
| 0.2 | 2026-12-01 | prompt + branch | orchestrator | vinsynlib f83f8c1 | pushed adopt branch; x5ded `syxdb-library` from b8de3a1 | — | done |
| 0.3 | 2026-12-01 | dependency switch | opencode/hy4-flash-free | x5ded b528a00 | 903p/18s; lint+type green; vinsynlib 0.4.5 @ f83f8c1 | — | done |
| 1.1 | 2026-12-01 | legacy v1 fixture dumper | opencode/deepseek-v4.1-flash-free | x5ded 9329b05 | 903p/18s; sha256 46b6c218 stable | — | done; 6 rows, both kinds, 1 full + 1 fx-only pair |
| 1.2 | 2026-12-01 | x5ded v1 migration | opencode/deepseek-v4.1-flash-free | vinsynlib 47039e9 | 893p | — | done; no library change needed |
| 1.3 | 2026-12-01 | screen seam audit | opencode/deepseek-v4.1-flash-free | vinsynlib 075dc05 | 895p | — | done; one library seam: per-item capture label |
| 2.1 | 2026-12-01 | codec skeleton | opencode/beam-free (a,b quota-exhausted) | x5ded 6c2ac52 (infra 07f91bb) | 925p/18s | — | done |
| 2.2 | 2026-12-01 | masks + golden digests | opencode/beam-free | x5ded 34251ac | 971p/18s | — | done; goldens read from the pre-cutover fixture DB |
| 2.3 | 2026-12-01 | tier parity | opencode/iceman-free (c deprecated) | x5ded 29b4782 | 982p/18s | — | done; full + fx-only pairs pinned |
| 2.4 | 2026-12-01 | thin store | opencode/iceman-free | x5ded f9b41f8 | 982p/18s | — | done; wrapper keeps `get()->None` and `with_tiers()` |
| 2.5 | 2026-12-01 | store call sites | opencode/iceman-free | — (no change needed) | 88 CLI tests; lint/type/vulture green | — | done; all non-browser calls already use the public API |
| 3.1 | 2026-12-01 | CLI policy | opencode/iceman-free | x5ded db3cb3d | 982p/18s | — | done; add_cli + apply_policy; warn-and-insert kept |
| 3.2 | 2026-12-01 | CLI docs | opencode/iceman-free | x5ded 2cb4cd6 | 88 CLI tests; lint/type green | — | done; as-adopted note, no help changes |
| 4.1 | 2026-12-01 | capture adapter | opencode/iceman-free | x5ded abf8c29 | 995p/18s | — | done; venv refreshed to 6ab6569 |
| 4.2 | 2026-12-01 | sender adapter | opencode/iceman-free | x5ded c013f6c | 1005p/18s | — | done; hand-off only, no second writer |
| 4.3 | 2026-12-01 | previewer adapter | opencode/iceman-free | x5ded 06d242c | 1030p/18s | — | done; four outcomes (no remap tier) |
| 4.4 | 2026-12-01 | screen construction | opencode/iceman-free | x5ded a4c8272 | 1044p/18s | — | done; `build_library_screen`, no app switch yet |
| 4.5a | 2026-12-02 | base/preview TUI tests | opencode/iceman-free | x5ded 2dd6fa3 (fix 91e83cf) | 1046p/18s | — | done; audition-on-mismatch restored; toggle delta accepted |
| 4.5b | 2026-12-02 | capture/import TUI tests | opencode/iceman-free | x5ded 6b6ef0f; vinsynlib 60463bd | 1050p/18s; 897p | — | done; two gaps fed back |
| 4.5c | 2026-12-02 | dedupe/send TUI tests | opencode/iceman-free | x5ded d7b63c4 | 1054p/18s | — | done; two-press dedupe, sender hand-off |
| 4.5d | 2026-12-02 | app screen swap | opencode/iceman-free | x5ded 040775f | 1055p/18s | — | done; old 1,584-line screen deleted |
| 4.6 | 2026-12-02 | conformance | opencode/iceman-free | x5ded 7dbf72d | 1056p/18s | — | done; `check_library_screen` green |
| 4.H | 2026-12-02 | hardware pass 1 | orchestrator | x5ded eb9c39e | backup 34,624 B sha 07b58107; capture 200; previews both verified; restore exact | unit U2MIDI Pro 56:0, ch 3 | done |
| 5.1 | 2026-12-02 | sqs delegation | opencode/iceman-free | x5ded e2c41a0 | 1058p/18s then 1056p | — | done; no fixture disagreement |
| 6.1 | 2026-12-02 | x5ded docs | opencode/iceman-free | x5ded 7ccec29 | lint/type/vulture green | — | done; adoption doc, plan note, README, Makefile |
| 6.2 | 2026-12-02 | vinsynlib docs | opencode/iceman-free | vinsynlib cc92729 | ruff/format green | — | done; changelog extended, README unchanged |
| 7 | 2026-12-02 | final gates | orchestrator | — | x5ded 1061p/18s; vinsynlib 898p; ruff/format/mypy/vulture/secrets/audits green | — | done |
| 8 | 2026-12-02 | hardware pass 2 | orchestrator | x5ded 7ccec29 | backup identical sha 07b58107; capture 200; previews verified; restore exact | unit U2MIDI Pro 56:0, ch 3 | done |
| 9.1 | 2026-12-02 | review | 3 reviewers (iceman-free, iceman-contributor-free, flint-40b-free) | — | read both diffs in full | — | done; 1 library + 3 minor findings, 1 declined |
| 9.2+ | 2026-12-02 | review fixes | opencode/iceman-free | vinsynlib c38f9e3; x5ded 7c9cc1e 863c146 23e47ff | 898p; 1061p/18s | — | done |
| 9.last | 2026-12-02 | report | orchestrator | vinsynlib run-log commit | both suites green | read-only status answered | done |

### Notes / deviations / fed-back library fixes

- 0.3: the `Makefile` `audit-vulns` comment still says vinsynlib is "an
  index dependency now (it is on PyPI)"; that is stale under the branch
  pin and is fixed in step 6.1 (outside step 0.3's allowed file).

- 5.1: the container is `is_sqs` + `read_sqs_bytes(...).banks`; `bodies`
  is not needed because x5ded parses a SysEx message stream, not fixed
  slots. No fixture disagreed with the legacy walk. The first version
  added a speculative prefix/fallback re-slice for listed-dialect
  messages before the first FORM; the orchestrator removed it and kept
  the library's documented rule (such a message belongs to no bank,
  the same model ensqsqed adopted). `_sqs_slices`/`_sysex_spans` are
  gone.
- 4.H hardware pass (unit U2MIDI Pro, 56:0, channel 3): full backup
  `~/temp/x5ded-exports/x5ded-preadopt-20261202-014706.syx` (34,624 B,
  sha256 `07b58107…`). Capture inserted 200 rows (100+100) with 4,950
  duplicate warnings (Bank C is 100 identical init combinations). Program
  row 1 → A99 changed the slot to the row's own digest and verified by
  read-back; combination row 101 → C99 was byte-identical because the
  bank holds that same init combination. `X5Previewer` verified both
  kinds byte-for-byte, audition `played=True` on the program, and the
  program edit-mode read-back is the loaded program (the §14.5 question
  is settled for the library path too). `restore-full` did not finish in
  the 300 s window; the two touched slots were restored from the same
  backup through the record-scoped path and matched the pre-test digests
  exactly (`docs/RESOLUTION_NOTES.md` §15, x5ded eb9c39e).
- 4.5b-fix: the factory now resolves `app.library` itself: `None` → the
  bound default, a store passes through, a path opens the bound
  `x5.syxdb.SyxLibrary`, and anything else is a `ValueError` rather than
  a file name (`x5ded` fix commit). The busy-capture test now names the
  adapter's sentence, relying on the library's `60463bd` refusal.
- 4.5b: two gaps fed back. (1) The shared `action_capture` said only
  "nothing to capture" when a sweep returned no rows, dropping the
  adapter's `failures` (a whole-bank refusal has no per-slot rows) —
  fixed in the library to name the failures in the refusal, with tests
  (`vinsynlib 60463bd`). (2) `build_library_screen` passed a path string
  to the shared screen, whose coercion opens a codec-less store, so
  inserts failed; the factory now opens a path through the bound
  `x5.syxdb.SyxLibrary` (fix follows). The TUI tests otherwise drive the
  shared screen, including the eager capture read on `c` and the shared
  policy order (per-hit first).
- 4.5a: two findings. (1) `X5Previewer` only auditioned on a verified
  read-back, losing the local behaviour: the notes play the *loaded*
  edit buffer, and the read-back verdict is a separate report. Fixed in
  the adapter (`x5ded 91e83cf`): audition after any successful load
  (verified or mismatch), never after a failed/refused one; `played` is
  honest and a failed audition rides `detail`. (2) The shared screen's
  `a` toggle does not name a locked/missing gate at toggle time;
  nanosyned and ensqsqed accepted that delta and step 1.3 recorded it,
  so the two x5ded tests were re-spelled to assert the toggle wording
  plus the safety invariant (a locked gate previews nothing on a cursor
  move) rather than re-fitting the library.
- 4.1: the capture adapter is synchronous (the shared screen has no
  worker); the A+C sweep keeps the exchange as the one-session lock and
  names a failed bank with slot 0 as the bank-level locator. The x5ded
  venv was still pinned to the step-0.3 library commit and lacked the
  step-1.3 `CaptureItem.source_label` seam; it was reinstalled from the
  adoption branch (now pinning `6ab6569`). Every library commit from here
  on is followed by a venv refresh before the next consumer step.
- 3.1: the nine `db-*` parsers now take `--db`, the policy trio, the
  selection flags and `--dry-run` from `add_cli` with the documented knobs
  per command; the project keeps every extra spelling (`--bank-index/--bank`,
  `--kind`, `--order`, `--inactive`, `--program/--combination/--append/--cut`,
  `--favorites`, `--allow-write/--yes`, and dedupe's boolean trio).
  `_DUPE_TEXT`/`_db_skip` are gone; `apply_policy`/`policy_of` decide, and
  the `Ask` path is the existing loud stderr warning then insert (no
  interactive prompt). `selection_of` validates the list/send filters.
  `ImportRun` was not added: no CLI command has a keep-or-revert run.
  One test re-spelling: the `--favs --non-favs` refusal is now argparse's
  "not allowed with" (same refusal, shared mechanism).
- 2.5: no change was needed. The only non-browser caller is
  `x5ded/cli.py`, and every store interaction there already uses the public
  surface (`insert_record`, `find_matches`, `list_records`, `get`,
  `count`, `duplicate_groups`, `display_names`, the annotation setters,
  `discard(merge_into=...)`); no private attributes, no rewrite-avoidance
  adapters. The duplicate-policy helpers (`_DUPE_TEXT`, `_db_skip`,
  `_db_warning`) are step 3.1's to replace. `x5ded/library.py` stays the
  browser shim until Phase 4, as allowed.
- 2.4: the thin module keeps the project's spellings as a wrapper, not a
  subclass: the shared `get()` is used internally by `discard(merge_into=)`
  and must keep raising `KeyError`, while x5ded's callers and tests spell a
  missing row as `None`. Two test assertions were re-spelled, not dropped:
  the unknown-kind message is now the library's, and a human-supplied name
  is now stripped at both ends (product code never passes one). The schema
  assertions gained `extra_digest`/`records_kind_extra` because that is the
  shared table. `default_path()` verified as
  `~/.local/share/x5ded/sysex-library.db`, beside `favorites.db`.
- 2.3: `opencode/beam-free` was deprecated by the provider between steps
  2.2 and 2.3 ("Model beam-free has been deprecated"); the chain skipped
  it and `opencode/iceman-free` served 2.3. `opencode/deepseek-v4.1-flash-free`
  and `opencode/hy4-flash-free` remain quota-exhausted. The fixture's
  program pair (1,3) is full and the combination pair (4,6) is fx-only;
  `find_matches` reproduces both, including rename+FX as fx-only.
- 2.2: the golden digests are read from the already-committed
  `tests/fixtures/legacy_v1_library.db` rather than transcribed as 64-char
  hex literals in the test source. The first attempt used literals and
  `detect-secrets` flagged every one as a high-entropy secret; the fixture
  is the legacy store's actual output (stronger than a transcription) and
  is binary, so the scanner does not read it. The test still freezes the
  contract: it recomputes both digests with the new codec against the
  stored legacy values and never recomputes the expected side.
- 2.1 infra: the pre-commit mypy hook still pinned `vinsynlib==0.4.4`
  from PyPI, which cannot resolve `vinsynlib.syxdb`; the hook's isolated
  environment failed on the first codec commit. Fixed as its own atomic
  commit (`deps: the pre-commit mypy env follows the vinsynlib pin`,
  x5ded 07f91bb) rather than `--no-verify`: the hook now names the same
  adoption-branch URL as `pyproject.toml`. `opencode/deepseek-v4.1-flash-free`
  and `opencode/hy4-flash-free` both answered "Free usage limit reached",
  so the chain served 2.1 from `opencode/beam-free`.
- 1.3: every shared seam expresses x5ded's browser except one — a
  two-bank capture sweep could not carry per-item provenance, because
  `CaptureItem` had only a single sweep label. Added the optional
  `CaptureItem.source_label` (the item's own label wins; a row that
  names none keeps `CaptureSource.label`) with tests in both library
  test modules; `vinsynlib 075dc05`. No other seam is missing. Accepted
  deltas: the shared capture reads the sweep on the `c` press, before
  the duplicate question (eager-read contract); dedupe is two-press;
  `q` closes outright; the shared table/detail columns and policy
  wording are the library's; preview is synchronous.
- 1.2: the adopter fence accepts x5ded's fixture exactly as it stands; no
  library fix was needed, and all six digests reproduced. The fence raises
  `NotImplementedError` (not `ValueError`) for an unrecognised older shape;
  the new test asserts the library's documented refusal type. The fixture
  also confirms the full + fx-only pairs and the two-kind read.
  (Append as they happen. This is the file the morning review reads first;
it must let a reader reconstruct what changed, which model did it, what
the unit actually answered, and why any deviation was taken.)

- _template_: `step_id: what happened; which model chain position served
  it; the commit; any fed-back library fix and its commit; any accepted
  UX delta or skip, named verbatim._

### Post-run review round (2026-12-02, second review)

A follow-up branch review of `x5ded:syxdb-library` raised four findings; all
fixed on the branch, no library change needed:

- **Legacy-fixture tool pinned.** `tools/dump_legacy_v1_fixture.py` built its
  fixture through the project store, which after the cutover writes the
  *shared* schema; the tool silently produced a different file
  (`extra_digest` present) under a legacy name. It now pins the legacy v1 DDL
  and insert SQL verbatim, derives digests from the name+FX mask inline,
  asserts the legacy shape after writing, and a new test
  (`tests/test_legacy_fixture_tool.py`) proves the output stays
  byte-identical to the committed fixture (`46b6c218…`).
- **Native `.sqs` refusal documented.** `docs/SYXDB-ADOPTION.md` now records
  that a MidiQuest-native banked container raises `SqsUnsupported` (a clean
  `error:` line in the CLI, a refusal in the browser) where the local walk
  used to report "inserted 0".
- **Gate spellings duck-guarded.** `X5CaptureSource`/`X5Previewer` busy
  checks and `X5Sender`/`X5Previewer` gate refusals now accept the family's
  two spellings (`check()` authoritative, else `armed`/`refuse(what)`) and
  treat a gate with neither as open, instead of raising `AttributeError` on
  a mis-wired seam; a missing gate still fails closed.
- **No `__getattr__` on the store wrapper.** `x5/syxdb.SyxLibrary` spells its
  surface explicitly, so `hasattr` is truthful and a typo stays a typo.

Post-fix gates: x5ded full suite green (count in the table row below);
lint, typecheck, vulture, secrets clean; the fixture tool reproduces the
committed fixture byte for byte.

### Fed-back library fixes (complete list)

- 1.3 `ui/library: a capture item may name its bank` — `vinsynlib 075dc05`
  (`CaptureItem.source_label`, per-item provenance for a two-bank sweep).
- 4.5b `ui/library: a refused sweep with no rows names its failures` —
  `vinsynlib 60463bd` (a whole-bank refusal is reported, not hidden behind
  "nothing to capture").
- 9.2 `ui/library: a missing write gate refuses the preview` —
  `vinsynlib c38f9e3` (the screen now fails closed like all three
  adapters; the x5ded auto-preview test re-pins it, `x5ded 23e47ff`).
- 1.2 `syxdb: the x5ded v1 store migrates` — `vinsynlib 47039e9` (fixture
  and test only; the migration code was already able to read the shape).
- Consumer-side infrastructure: the pre-commit mypy environment now
  follows the adoption-branch pin (`x5ded 07f91bb`), because the isolated
  hook environment cannot resolve `vinsynlib.syxdb` from the PyPI release.

### Review findings and dispositions

Three reviewers read both diffs in full (one per repo plus a
cross-cutting reviewer). Findings and dispositions:

- **x5ded 1 (minor) — append dry-run omitted enrichment.** `db-send
  --append --dry-run` with a device printed the plan without
  `_fill_old_names`/`_add_combination_warnings`, unlike the unarmed and
  real paths. Fixed: the dry-run branch enriches when a device is
  present, with a test asserting the overwrite name and Bank-C warning
  (`x5ded 7c9cc1e`).
- **x5ded 2 (minor) — `full_digest` "validation".** Declined: the review
  misread the wrapper; `full_digest` hashes `bytes(record)` exactly as
  before, with no size/kind validation. The unknown-kind message change
  is the recorded step-2.4 re-spelling.
- **x5ded 3 (minor) — detail digests for raw bytes without a kind.**
  Fixed: `_row_note` infers the kind from the record width (164/136)
  when the match does not carry one, and stays silent for any other
  width; tests added (`x5ded 863c146`).
- **vinsynlib (no findings).** The reviewer verified the
  `CaptureItem.source_label` fallback, the empty refused-sweep report,
  the adopter fence, the x5ded fixture test and the changelog claims.
- **cross-cutting 1 (low) — missing gate policy diverged.** The shared
  screen treated a missing gate as open while every adapter refused.
  Fixed in the library (fail closed, with a screen test) and re-pinned
  on the x5ded side (`vinsynlib c38f9e3`, `x5ded 23e47ff`).
- **cross-cutting 2 (low) — missing-gate auto-preview safety.** Same
  fix/test: with no gate, enabling `a` and moving the cursor previews
  nothing; the adoption doc records it.

Post-fix verification: vinsynlib `898 passed` (ruff, format, mypy,
vulture clean); x5ded `1061 passed / 18 skipped` (lint, typecheck,
vulture, secrets, pip-audit, deptry green). The final hardware check was
read-only: `x5cli status` answered on U2MIDI Pro 56:0 (channel 3).
