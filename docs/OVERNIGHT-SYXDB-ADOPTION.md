# Overnight run: adopt the vinsynlib sysex-db in nanosyned

Recorded 2026-11-29. This file is the executable orchestration prompt for
an unattended, over-night implementation run. It is written to be
re-runnable: an orchestrator agent reads it top to bottom and executes
phases 0–7 in order without asking questions. The design rationale for
the whole centralization lives in `docs/SYXDB-CENTRALIZATION.md`; the
library-side extraction is already done on branch `sysex-db-lib` (see
`docs/OVERNIGHT-SYXDB-RUN.md`, which that run followed). This run is the
**consumer conversion**: nanosyned drops its local copies of the store,
policy engine, browser and `.sqs` container reader and uses
`vinsynlib.syxdb`, `vinsynlib.ui.library` and `vinsynlib.sysex` instead.
ensqsqed, x5ded and the four siblings (rxved, p2ked, emorphed, kwsed)
follow in later runs; nothing about their repos is touched here.

## Ground rules for the orchestrator

1. **Scope.** Exactly two repos change: `vinsynlib` (obstacle fixes only,
   on the new adoption branch) and `nanosyned` (the conversion). No
   other repo (ensqsqed, x5ded, rxved, p2ked, emorphed, kwsed) is
   opened for writing. Nothing outside the two repos' listed paths is
   committed.
2. **Branches.**
   - `vinsynlib`: branch `sysex-db-lib-adopt`, created from
     `sysex-db-lib` (currently at `296c605`, pushed). All library-side
     fixes land here. The consumer's git dependency pins this branch,
     so every library commit is immediately visible to nanosyned.
   - `nanosyned`: branch `syxdb-library`, created from its current
     `sysex-db` branch (clean tree, local implementation intact). All
     conversion work lands here; the local implementation stays in the
     parent branch's history for reference.
   - One atomic commit per step, message given per step. Never commit a
     red gate (§5). Never commit outside the step's listed paths.
3. **No release.** Do not bump `__version__` in either repo, do not tag,
   do not publish. vinsynlib's `CHANGELOG.md` may gain/extend an
   "Unreleased" section if the library surface changed; nanosyned gets
   no changelog bump (it is unreleased itself).
4. **Dependency switch.** nanosyned's `pyproject.toml` dependency
   becomes a git-branch dependency:
   `vinsynlib @ git+ssh://git@github.com/lentferj/vinsynlib.git@sysex-db-lib-adopt`
   (reachability verified 2026-11-29: `git ls-remote` shows the branch).
   Reinstall into `.venv` and keep it green for the whole run. A
   `pyproject.toml` comment records that this reverts to a version
   constraint when vinsynlib releases the sysex-db modules. nanosyned
   uses plain venv + pip (Makefile `PY ?= .venv/bin/python`), not uv —
   a direct URL in `dependencies` is the mechanism, no `[tool.uv.sources]`.
5. **Gates.** All must pass before any commit:
   - nanosyned (repo root): `.venv/bin/python -m ruff check .` ·
     `.venv/bin/python -m ruff format --check .` ·
     `.venv/bin/python -m mypy` · `.venv/bin/python -m pytest -q -p
     no:cacheprovider`. Hardware-only tests stay excluded (they are
     already separated behind `make test-hardware`; never open MIDI
     ports in this run).
   - vinsynlib (repo root): `uv run ruff check src tests` ·
     `uv run ruff format --check src tests` · `uv run mypy src` ·
     `uv run pytest -q -p no:cacheprovider --override-ini addopts=`.
   Known pre-existing vinsynlib failure from the previous run, if it
   still appears: `tests/test_ux.py::test_the_librarys_own_version_is_
   reported_for_a_real_name` — ignore exactly that test, fix anything
   else. If a nanosyned audit target (`make audit`) fails only because
   the machine is offline, record it and move on; audits are not gates.
6. **LLM prioritization.** Per task and subagent, dispatch with the
   first model in the chain below whose capability fits the step's
   weight (design/extraction steps start no lower than (b) or (c);
   mechanical rewires and doc edits may start higher in the list). On
   any model error, rate limit, quota exhaustion or empty/failed
   response, fall through to the next entry; wrap the whole chain once
   more before giving up a task. Chain, in order (verified against the
   live opencode catalog 2026-11-29, all `active`, all zero-cost):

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
   m. openrouter free tier, in order:
       `openrouter/baidu/ernie-5.5-flash-preview:free`,
       `openrouter/particle-ai/particle-1:free`,
       `openrouter/nvidia/nemotron-3.5-super-vl:free`,
       `openrouter/nvidia/nemotron-3.5-lightning:free`,
       `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`,
       `openrouter/recursive/flint-v1.0:free`,
       `openrouter/google/gemma-4-26b-a4b-it:free`,
       `openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`,
       `openrouter/liquid/lfm-3-1.7b:free`
   n. `opencode-go/muse-spark-1.3-contributor`
   o. `opencode-go/deepseek-v4.1-flash` — the user's requested
      `opencode-go/deepseek-4.1-flash-1017` does not exist in the
      catalog; this is the nearest active id. Recorded here so the
      report can say so verbatim.

   The orchestrator session itself keeps whatever model it is running
   on; only subagents are switched. The final report lists which model
   served each step.
7. **Subagent discipline.** Every step is executed by a fresh `general`
   subagent so no agent approaches its step limit; steps marked
   (orchestrator) are done by the orchestrator itself. A subagent's
   prompt always contains: this file's path (to read in full), the
   repo paths, the branch names, the step's spec verbatim, the gates of
   §5, the rule that the subagent may write and run tests but must NOT
   commit (the orchestrator verifies and commits), and the family
   conventions: stdlib-only core (no new third-party deps; `textual`
   only inside `vinsynlib/ui/`), GPL-2.0-or-later + SPDX headers on new
   files, Google-style docstrings in the house voice (reasons, not
   restatements), module `__all__`, no `print` in library code,
   mypy-clean signatures, tests named `test_<module>_<aspect>.py` in
   the repo's `tests/`.
8. **Obstacle rule (the user's explicit instruction).** If conversion
   hits a gap, mismatch or bug in the library, do NOT cut corners and
   do NOT work around it locally in nanosyned. Feed it back: implement
   the fix in vinsynlib on `sysex-db-lib-adopt` (with tests, one fix =
   one atomic commit, message `syxdb|ui/library|sysex: <what> (from
   nanosyned adoption)`), reinstall the dependency in nanosyned's
   `.venv`, re-run both repos' gates, then continue. Only genuine
   nanosyned-local facts (its bridge, its params tables, its hardware
   semantics) belong in nanosyned code. Every fed-back fix is listed in
   the final report.
9. **Reference implementations.** During the run, nanosyned's own
   `sysex-db` branch carries the local implementation being replaced:
   store `nano/syxdb.py` (SCHEMA_VERSION 3, `remap_digest`, `tier`
   via FX *bits*), browser `nanosyned/syxdbui.py` (~1,500 lines),
   container reader `nano/sqs.py`, tests `tests/test_syxdb*.py`,
   `tests/test_syxdbui*.py`, `tests/test_cli_syxdb*.py`,
   `tests/test_sqs.py`. The library side being adopted lives on
   vinsynlib `sysex-db-lib(-adopt)`: `src/vinsynlib/syxdb.py`,
   `src/vinsynlib/ui/library.py`, `src/vinsynlib/sysex.py` with their
   own tests. ensqsqed (`sq/syxdb.py`, `ensqsqed/library.py`) and x5ded
   (`x5/syxdb.py`, `x5ded/library.py`) may be read for comparison but
   never written.
10. **End of run.** Push policy (user decision, asked 2026-11-29 after
    the pip discovery): vinsynlib's `sysex-db-lib-adopt` branch is
    pushed to origin **now and after every library commit during the
    run**, because nanosyned's pip git dependency can only resolve
    branches that exist on GitHub. nanosyned's `syxdb-library` branch
    stays unpushed; the human inspects it in the morning. The run
    reports: branch names, commit lists, gate results, the model-per-
    step table, every fed-back library fix, the review findings and
    their dispositions, and the deferred work (ensqsqed, x5ded, and the
    four siblings). The human reviews in the morning.

---

## Phase 0 — setup (orchestrator)

**Step 0.1 — verify environment.** Confirm: nanosyned tree is clean on
branch `sysex-db`; vinsynlib tree is clean on `sysex-db-lib` at
`296c605`; `git ls-remote git@github.com:lentferj/vinsynlib.git
sysex-db-lib-adopt` fails only because the branch does not exist yet;
ssh to GitHub works (verified 2026-11-29). Record anything unexpected
and stop only if the tree is dirty or the base commit moved.

**Step 0.2 — vinsynlib branch + prompt commit.** In vinsynlib:
`git checkout -b sysex-db-lib-adopt` (from `sysex-db-lib`). Commit this
file and (if not already present from the earlier run, it is) nothing
else: `docs: the nanosyned sysex-db adoption overnight run prompt`.

**Step 0.3 — nanosyned branch.** In nanosyned:
`git checkout -b syxdb-library` (from `sysex-db`). No commit yet.

**Step 0.4 — dependency switch (first nanosyned commit).** Edit
nanosyned `pyproject.toml`: replace `"vinsynlib>=0.4.4"` in
`dependencies` with `"vinsynlib @ git+ssh://git@github.com/lentferj/
vinsynlib.git@sysex-db-lib-adopt"` and add the comment: *vinsynlib's
sysex-db modules are unreleased; pinned to the adoption branch until
the library releases, then this reverts to a version constraint.*
Run `.venv/bin/pip install -e .` and verify:
`.venv/bin/python -c "import vinsynlib.syxdb, vinsynlib.ui.library,
vinsynlib.sysex"`. Run the nanosyned gates. Commit:
`deps: the unreleased vinsynlib sysex-db modules`.

## Phase 1 — the NanoCodec (nanosyned-side; library untouched unless parity fails)

The conversion's keystone: a `RecordCodec` subclass that reproduces
nanosyned's digests bit-for-bit, so existing `sysex-library.db` rows
keep matching. Every step ends with the nanosyned gates green; the
legacy `nano/syxdb.py` code stays in place (still imported by the
parity tests) until phase 2 deletes it.

**Step 1.1 — codec skeleton and name decode.** In nanosyned, add
`nano/codec.py`: `NanoCodec(vinsynlib.syxdb.RecordCodec)` with
`kinds = {"program": KindSpec(name="program", record_bytes=350, help=...
)}` and `name(record, kind)` delegating to the name decoding nanosyned
already owns (`nano.params` / the store's current name derivation —
rstrip only, the instrument's own padding stays). Tests
`tests/test_codec_name.py`: known records decode to the same names the
legacy path produced. Commit: `codec: the nano record codec skeleton`.

**Step 1.2 — golden digests.** Before touching the mask derivation,
freeze the legacy behavior: a test
`tests/test_codec_digest_golden.py` with fixture records
(`tests/fixtures/`, reuse existing syxdb fixtures or synthesize at
test time with a fixed seed) asserting the legacy `nano.syxdb`
`sound_digest`, `full_digest`, `remap_digest` outputs against recorded
hex literals. These literals become the parity target for steps 1.3–1.4
and stay after cutover as regression protection. Commit:
`codec: golden digest fixtures from the legacy store`.

**Step 1.3 — sound mask.** Implement `NanoCodec.sound_mask(kind)`:
the union of name-digit bits (bits 8–77), FX bits and routing bits,
derived from `nano.params` exactly the way `nano.syxdb` derives them
today. The derivation stays project-side (the library provides the
mechanism, the codec the ranges). Tests: `masked_sound` + library
`sound_digest` reproduce the golden `sound_digest` hex for every
fixture. If they do not — that is an obstacle: fix in the library per
ground rule 8 (e.g. bit-ordering or masking arithmetic), never fudge
the codec to a wrong-but-passing mask. Commit:
`codec: the sound mask over nano.params`.

**Step 1.4 — extra mask (remap).** Implement
`NanoCodec.extra_mask(kind)` over `nano.rommap` (the ROM/sample-reference
bits). Tests: library `_extra_digest` reproduces the golden
`remap_digest` hex for every fixture, and a record that differs from a
stored one only in remap bits produces the `"remap"` match tier.
Commit: `codec: the remap extra mask over nano.rommap`.

**Step 1.5 — tier parity.** Tests: for every fixture pair,
`vinsynlib.syxdb.tier(a, b, codec)` equals the legacy tier text class
(`"full"` / `"fx-only"` / remap fallback) nanosyned's
`duplicate_groups` computed. nanosyned tiers via FX *bits* (inside the
sound mask), the library supports both bit-masked and
`fx_bytes`-provided tiering — use whichever reproduces the legacy
behavior exactly and record which in a comment. Commit:
`codec: tier parity with the legacy duplicate tiers`.

## Phase 2 — store cutover (library first, then nanosyned)

**Step 2.1 — library: the v3 migration (obstacle landed up front).**
nanosyned's shipped DBs are schema 3 with a `remap_digest` column;
the library's `_migrate` currently refuses older-than-shared versions
("backfill migrations arrive with the adopters"). In vinsynlib,
implement the first real migration: a `user_version` at nanosyned's
v3 numbering (read the exact value from `nano/syxdb.py`,
`SCHEMA_VERSION = 3`) whose `records` table carries `remap_digest`
is migrated to the shared schema — `ALTER TABLE records RENAME COLUMN
remap_digest TO extra_digest`, rebuild the
`records_kind_extra` index under its shared name, set the shared
`user_version`, all inside one transaction. Handle both an
unmigrated-but-v3-shaped file and any intermediate numbering nanosyned
shipped. Fixture: a hand-built v3 SQLite file in vinsynlib
`tests/fixtures/` (columns and a couple of rows mirroring
`nano/syxdb.py`'s `_SCHEMA`). Tests: migrated rows read back as
`SyxRecord`s with `extra_digest` carried over; digests unchanged;
non-sysex v3 files (foreign `user_version`) still refused. Commit:
`syxdb: the nanosyned v3 remap_digest migration (from adoption)`.

**Step 2.2 — library: digest-stability check against a real v3 file.**
In nanosyned (not committed): generate a real store via the legacy
code into `tests/fixtures/legacy_v3_library.db` (a handful of fixture
records through the legacy insert path), copy the file into
`tests/fixtures/`, and add a vinsynlib test opening it through
`SyxLibrary` with a fake codec asserting: every row's stored
`sound_digest`/`extra_digest`/`full_digest` is unchanged, and
recomputing via the codec reproduces them. This guards the
rename-only claim of step 2.1. Commit the fixture + test in vinsynlib:
`syxdb: digest stability over a migrated v3 store`. (The generator
script may live under nanosyned `tools/` as a committed utility if it
is deterministic: `tools/dump_legacy_v3_fixture.py` — commit it in
nanosyned: `tools: the legacy v3 fixture dumper`.)

**Step 2.3 — nanosyned: bind and thin store.** Replace the body of
`nano/syxdb.py` with a thin module over the library: `bind()` /
`default_path()` become one-liners over
`vinsynlib.syxdb.bind("nanosyned", NanoCodec())` (the favorites
`APP_NAME = "nanosyned"`; the DB name `sysex-library.db` is what the
library's `default_path` already produces — verify, obstacle rule
applies if the name or directory convention differs), and the public
names nanosyned call sites use (`SyxLibrary` construction,
`insert_program`, `find_matches`, `duplicate_groups`, `discard`,
annotators, `display_names`, `SCHEMA_VERSION`, `DB_NAME`, the
dataclasses) are re-exported/adapted with project-side signatures:
`insert_program(record, **kw)` →
`store.insert_record(record, kind="program", **kw)`. The legacy SQL,
digest and tier machinery is deleted. All store tests
(`tests/test_syxdb*.py`) and CLI tests green. Commit:
`syxdb: the store is the library's, the codec is ours`.

**Step 2.4 — nanosyned: API unification at call sites.** Where step
2.3 kept a shim only to avoid a mass rewrite, now do the honest
conversion: call sites in `nanosyned/cli.py`, `nanosyned/syxdbui.py`,
and anywhere else use the library names directly
(`insert_record(kind="program")`, tri-state `favourites=` list
filtering). Delete the shims; vulture-clean (`make audit-deadcode`).
Commit: `syxdb: call sites use the library API directly`.

## Phase 3 — policy and CLI conversion

**Step 3.1 — flag group and policy from the library.** nanosyned's
nine `db-*` CLI commands switch to
`vinsynlib.syxdb.add_cli` / `policy_of` / `selection_of` /
`apply_policy` / `ImportRun` for the shared behavior (the `--db`,
`--dry-run`, dupe-policy and selection flags, the loud stderr warning
per hit, keep-or-revert run semantics). nanosyned keeps only its
device flows (capture sweep, send hand-off, import executor) and its
own command wiring. `tests/test_cli_syxdb*.py` green, adapted to the
library's flag names where they were unified (the library's names came
from the family's own, so drift should be nil — any real drift is an
obstacle: fix in the library). Commit:
`cli: the db-* policy machinery is the library's`.

## Phase 4 — browser conversion

**Step 4.1 — the adapters.** New `nanosyned/syxdblib.py` (or inside
`nanosyned/syxdbui.py`'s eventual replacement — one module, house
naming): `NanoCaptureSource` (wraps the per-slot request/response
sweep; silent slot 127 fact stays project-side), `NanoSender`
(backup → write → read-back verify executor, including the
`library_selection` / `favourite` / `rating` annotations on the
hand-off that downstream mapping screens filter on),
`NanoPreviewer` (edit-buffer load → read-back compare → audition with
note-offs + CC 123 in `finally`; classifies verified / remap-only /
mismatch / refused). Implement them against
`vinsynlib.ui.library`'s `CaptureSource` / `Sender` / `Previewer`
protocols and `PreviewResult`. Tests with the existing fake-device
test doubles. Commit: `syxdbui: the device adapters for the shared
library screen`.

**Step 4.2 — screen swap.** `nanosyned/syxdbui.py`'s ~1,500-line
`LibraryScreen` is replaced by `vinsynlib.ui.library.LibraryScreen`
constructed with the adapters of 4.1 and nanosyned's favorites /
write gate / ui-state / busy machinery (the constructor seams the
library already injects). nanosyned keeps its own key-hint additions
and app wiring. ui-state keys: the library uses `library.autopreview`
/ `library.autoplay`; nanosyned's persisted `syxdb_autopreview` /
`syxdb_autoplay` must still be honored — one-time migration at load
(read the old key if the new one is absent, write the new key). If the
library screen refuses an ui-state seam nanosyned needs, obstacle
rule: extend the library. `tests/test_syxdbui*.py` green (rewritten to
drive the shared screen through `BrowserApp`/Pilot, keeping every
behavioral assertion the local tests made, including the remap
preview classification and §48 send annotations). Commit:
`syxdbui: the browser is the library's LibraryScreen`.

**Step 4.3 — conformance hooks.** Wire vinsynlib's
`check_library_screen` devcheck into nanosyned's existing check/audit
chain (the library bindings `f * t n / V v s I c D i l w E esc` present,
no family-key collisions). Commit:
`devchecks: the shared library screen conformance`.

## Phase 5 — shared `.sqs` reading

**Step 5.1.** `nano/sqs.py` drops its container-level parsing
(FORM/RIFF walking, embedded SysEx stream extraction, frame splitting,
checksum verdicts, the MidiQuest-native refusal) and delegates to
`vinsynlib.sysex.read_sqs`; the instrument-level message decoding
stays project-side. `tests/test_sqs.py` green against the same
fixtures — if the library's splitter disagrees with the legacy one on
any fixture byte, obstacle rule (fix the library, keep the fixtures as
library tests too). Commit: `sqs: the container is the library's`.

## Phase 6 — final gates (orchestrator)

Both repos, full gate suite (§5) plus nanosyned
`make audit-deadcode` (vulture) and, if network allows,
`make audit-deps`. vinsynlib additionally `uv run vulture src tests`.
Fix anything red via subagents (same chain, one fix per commit).
Then run the *complete* pytest suites of both repos one last time and
record the counts for the report.

## Phase 7 — review and fixes

1. Run the code-review protocol on **both** branches — in nanosyned
   `git diff sysex-db...HEAD` (plus `git status` for untracked files)
   and in vinsynlib `git diff sysex-db-lib...HEAD` — reading every
   changed file in full: bugs (logic, off-by-one, edge cases, swallowed
   errors), structure, behavior changes, and specifically: digest
   parity, migration correctness against a real v3 file, the ui-state
   key migration, the send-hand-off annotations, and any place a
   library seam was quietly re-fitted locally (that is a violation of
   ground rule 8 and must be re-fed back). Use the `/review branch`
   flow the orchestrator was given; the orchestrator writes the
   findings list itself if no dedicated reviewer agent is available.
2. Every finding becomes a fix task for a subagent (same LLM chain),
   one finding per task where separable, each verified against the
   gates and committed (`fix: <finding>`) in the repo it belongs to
   before the next. Library findings follow ground rule 8. Push the
   vinsynlib branch after each library commit (ground rule 10).
3. Re-run both full gate suites after the last fix. If the review
   found nothing, say so explicitly in the report.
4. Final report per ground rule 10: branch names, commit
   lists, gate results, model-per-step table, fed-back library fixes,
   review findings and dispositions, deferred work (ensqsqed, x5ded,
   rxved, p2ked, emorphed, kwsed — each waiting on this branch, since
   the git dependency they will use already points at the shared
   library).
