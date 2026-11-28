# Centralizing the sysex-db: a plan

Recorded 2026-11-28, after a read of the three shipped implementations
(nanosyned, ensqsqed, x5ded, each on its `sysex-db` branch) and of the
four siblings still without one (rxved, p2ked, emorphed, kwsed).

The short version: nanosyned shipped a SQLite patch library, ensqsqed
and x5ded adopted it by copying it. The three copies agree on almost
everything — schema, dataclasses, duplicate tiers, merge rules, policy
table, CLI shape, browser keys — and disagree only where the hardware
differs. What the copies share is exactly the part that is *not the
manufacturer's*, which is this library's charter. The plan therefore
extracts a `vinsynlib.syxdb` in three steps: the store, the fingerprint
framework, and the browser screen. The wire format, the bit masks, the
containers and the device flows stay in the projects.

---

## 1. What the three implementations do

All three are the same feature wearing each instrument's clothes:

| | nanosyned | ensqsqed | x5ded |
|---|---|---|---|
| Instrument | Alesis QS-family | Ensoniq SQ-R Plus | Korg X5/X5D |
| Record | 350-byte program | 204-byte sound | 164-byte program, 136-byte combination |
| Kinds | `program` (effects/mixes/global reserved) | `sound` | `program`, `combination` |
| Store | `nano/syxdb.py`, SQLite `sysex-library.db` | `sq/syxdb.py`, same | `x5/syxdb.py`, same |
| Browser | `nanosyned/syxdbui.py` (~1,500 lines) | `ensqsqed/library.py` (~1,470) | `x5ded/library.py` (~1,590) |
| CLI | nine `db-*` commands | nine `db-*` commands | nine `db-*` commands |
| Schema version | 3 (routing-aware digests) | 1 | 1 |

### Where they are identical (copied, not shared)

- **Storage**: one SQLite file beside `favorites.db` (`sysex-library.db`),
  WAL, `_LockedConnection` (RLock, rows fetched inside the lock),
  `PRAGMA user_version` schema fence that refuses a newer schema,
  `transaction()` context manager, `:memory:` special case, `--db` and
  `--dry-run` (dry run creates no file) on every command.
- **Schema** (the `records` table): `id, kind, record, name, name_key,
  sound_digest, full_digest, source_kind, source_path, source_slot,
  source_label, imported_at, favourite, rating, tags, note, active` —
  plus nanosyned's `remap_digest` (v2) and ensqsqed's reserved `tier`
  column. Same index set.
- **Dataclasses**: frozen `SyxRecord` (all columns), `SyxMatch(row, tier,
  names_differ)`, `DuplicateGroup(digest, best, others)`.
- **Duplicate tiers**: `full` (sound + FX identical) and `fx-only` (sound
  identical, FX differs); nanosyned adds `remap` (never auto-discarded).
  Tier texts are verbatim identical.
- **Merge rule** on `discard(id, merge_into=)`: survivor takes
  `rating = max`, `favourite = or`, `tags`/`note` only where it has none
  (never concatenated), `imported_at = min`; doomed row hard-deleted.
  Survivor order: `(-rating, not favourite, imported_at, id)`.
- **Policy table** for import/capture: `bypass` (`--no-dupe-check`),
  `discard-full`, `discard-sound`, default per-hit warn (CLI: loud
  stderr line; TUI: per-hit confirm with `q`/`esc` → keep-or-revert the
  run's inserted rows).
- **Names never mutated**; render-time `#n` suffix (`display_names`)
  only among the rows shown, 1-based rank by id.
- **Capture flow**: read the device's favourites/annotations once before
  the sweep, copy (never link) them onto inserted rows; per-slot
  failures named and skipped; `source_kind="device"`.
- **Send flow**: selection → synthetic source bank → the app's existing
  import executor (backup → write → read-back verify). No second
  writer; nothing in the store is touched by a send. The hand-off
  carries per-row library annotations: nanosyned's `SourceBank` marks
  itself `library_selection` and its `SourceProgram`s carry
  `favourite`/`rating`, so the downstream mapping screen can offer the
  library's `F`/`V` filters on a library selection while a file import
  shows the same screen filter-free (§48).
- **Preview**: edit-buffer load → read-back compare → (optionally)
  audition notes, with note-offs + CC 123 in a `finally`; auto-preview
  debounced on row highlight, skipped while busy/behind a modal/locked
  gate; toggles persisted as ui-state keys. Preview sits behind the
  write gate, and a read-back that differs only in ROM-remap bits is
  reported as a remap, not a mismatch (nanosyned §49: the file-import
  preview now shares this exact path — the old one loaded the wrong
  edit buffer and bypassed the gate).
- **Worker discipline**: `@work(thread=True)` does MIDI and nothing
  else; the store is touched on the main thread only; token
  invalidation on unmount (AST-pinned by tests in all three).

### Where the hardware differs (and the copies must differ)

- **Sound-identity masks**: what makes a record "the same sound" is a
  wire-format fact. nanosyned masks the 10 name digits (bits 8–77) +
  4×9 FX bits + routing bits (derived from `nano.params`), plus a
  second `remap_digest` over ROM/sample-reference bits (`nano.rommap`)
  so a file matches its remapped stored form. ensqsqed masks the 14
  name bytes (177–190) and has no FX tier at all. x5ded masks the
  10-byte name and the 29-byte common FX block (at offset 135/11 by
  kind).
- **Record shapes and containers**: sizes, name encodings, `.ubk`
  (QPB) for nanosyned, `.sqs`/`.lib`/`.mid` for ensqsqed,
  `.syx`/`.sqs` for x5ded.
- **Device flows**: capture is per-slot request/response (nanosyned),
  select-then-read with no dump request (ensqsqed), or whole-bank bulk
  dumps with a priming request (x5ded). Send ranges from plain slot
  dumps to mode-change + parameter write + save-button presses with
  bounded retry. Preview read-back is byte-exact on all three units
  (hardware-verified), but the addressing differs completely.
- **Extra device facts**: silent slot 127 (nanosyned), read-only
  General MIDI bank G (x5ded), edit-buffer-vs-stored semantics on
  non-permanent sends (ensqsqed).

### Divergences that are *not* hardware (small, but real)

- `SCHEMA_VERSION` (3 vs 1 vs 1) and column superset.
- Insert method name: `insert_program` / `insert_sound` /
  `insert_record(record, kind=...)` — x5 is multi-kind, the others
  single-kind.
- `list_records` signatures drifted (nano has `favourites` tri-state,
  sq added a positional `search()` alias, x5 requires `kind`).
- nanosyned tiers via FX *bits*, x5 via FX *bytes*; sq has no FX.
- `_COLUMS`/`_Result` private names differ.

None of this is disagreement about semantics — it is three runs of the
same spec drifting at the edges. That drift is the argument for
centralizing now, before a fourth copy exists.

## 2. What the library already provides

`vinsynlib` already owns every substrate the copies sit on:

- `favorites.py` — the store pattern itself (`_LockedConnection`, WAL,
  `user_version`, soft-delete, upsert-preserves-metadata,
  `bind(app_name, db_name=...)`, `data_dir()`), plus `rating_cell`.
- `midi.py` — transport (`open_input`/`MultiIn`/`ThrottledOut`,
  `open_remembered_or_swept`, identity request/reply, `DeviceError` /
  `DeviceRefused` / `DeviceNotFound`). No capture-with-timeout loop
  yet; that stays project-side.
- `backup.py` — the versioned JSON envelope for device dumps.
- `ui/` — `ConfirmScreen`/`PromptScreen`/`ChoiceScreen`/
  `RatingFilterScreen`/`PickerScreen`, `BusyGate`, `AppProtocol`,
  `KeyHints`; all three browsers already import them.
- `cli.py`/`spec.py`/`terms.py` — the CLI contract ("library" is
  already an allowed container word).
- `catalog.py`/`livenames.py` — printed-vs-live names, keyed
  `BANK:NNN`.

What the library does **not** have: any patch-content storage
(favorites annotate slots, never store bytes), fingerprints/dedupe, a
browser screen, or capture loops. That is exactly the gap the three
copies each filled by hand.

## 3. The plan

Three steps, each its own release, each landing with tests and no
consumers (the family discipline recorded in TODO §2.6.2), then one
adoption per release. rxved is the recorded "first consumer" precedent;
here nanosyned should convert first — it is the reference
implementation and its `remap_digest`/routing extensions are the
hardest cases, so building the abstraction against it keeps the API
honest.

### Step 1 — `vinsynlib.syxdb`: the store (the big one)

Extract the store as a codec-parameterized class. The library owns the
semantics; the project owns the record.

```python
# vinsynlib/syxdb.py (proposed)

class RecordCodec:
    """What a project's record layout means. The manufacturer's part."""
    kinds: dict[str, KindSpec]          # name -> size, name decode
    def name(self, record: bytes, kind: str) -> str: ...
    def sound_mask(self, kind: str) -> Mask: ...     # ranges of "the same sound" bits
    def extra_mask(self, kind: str) -> Mask: ...     # volatile/remap bits, optional
    def fx_bytes(self, record: bytes, kind: str) -> bytes | None: ...  # tiering, optional

class SyxLibrary:
    def __init__(self, path=None, *, app_name: str, codec: RecordCodec): ...
    # the merged API all three copies already agree on:
    insert_record(...) / get / find_matches / list_records / search /
    count / duplicate_groups / discard(merge_into=...) / set_* annotators /
    display_names / transaction / close
```

- **Schema**: the union the three already use — keep the `records`
  table exactly, with `remap_digest` present in all (empty where the
  codec declares no extra mask) and the `tier` column retired in favor
  of computed tiers (ensqsqed reserved it for exactly this).
  `user_version` starts at the shared version with one-time migrations
  from each project's local numbering — the three user bases are tiny
  and the schema columns are a superset, so migration is
  `ALTER`/backfill, not rewrite.
- **Digests**: the library provides the mechanism (mask ranges →
  canonical bytes → SHA-256 hex, the tier comparison, the `remap`
  second-lookup key); the codec provides the ranges. nanosyned's masks
  are *derived from its params tables* today — the codec is where that
  derivation stays, project-side.
- **API unification**: one `insert_record(record, kind=...)`,
  one `list_records` signature (nano's tri-state `favourites` wins),
  one `find_matches(record, kind=None)` (kind optional for
  single-kind codecs). Adopters rename at conversion.
- **Same file name** (`sysex-library.db`), same `data_dir` convention,
  `vinsynlib.syxdb.bind(app_name, codec)` mirroring `favorites.bind`.

Explicitly **not** in the store: anything about bytes' meanings, MIDI,
or policies. The store must stay importable by a project that never
touches a device.

### Step 2 — policy engine + capture/send scaffolding

The duplicated *behavior* around the store:

- `DuplicatePolicy` (`bypass | discard-full | discard-sound | per-hit`)
  and the `apply_policy(matches) -> Insert | Skip | Ask` engine — the
  `_db_skip`/`_run_inserts` logic all three re-implemented, including
  the keep-or-revert-run semantics (`inserted_ids`).
- The capture-worker pattern as a small base/helper: read annotations
  once, sweep slots/banks with per-item failure naming, hand
  `(slot, record)` pairs to a main-thread inserter, token
  invalidation. The *device reads themselves stay project-side*; the
  helper takes a callable, not a bridge.
- Tier texts, `_DUPE_TEXT`, the CLI warning format.
- Optionally: the `db-*` argparse group factory (`--db`, `--dry-run`,
  policy flags, selection filters) as `vinsynlib.syxdb.add_cli(parser)`
  so the nine-command shape stops being retyped.

### Step 3 — `vinsynlib.ui.library`: the browser

`LibraryScreen` is the largest copy (~1,500 lines × 3) and the most
mechanically similar: same columns, same keys (`f * t n / V v s I c D
i l a p w E esc q`), same chain discipline. Extract it with the seams
all three already inject:

- constructor: `library, favorites, write_gate, ui_state_path, device,
  exchange, busy_gate, is_busy` + a small **device adapter protocol**
  (the one place the instruments differ): `capture_slots()`,
  `send(source_bank)`, `preview(record, kind) -> PreviewResult`. The
  adapter is the project's; the screen calls it. `PreviewResult` must
  distinguish verified / remap-only / mismatch / refused (nanosyned's
  read-back classifies ROM-remap bits rather than failing), and the
  send hand-off must let source rows carry library annotations
  (`favourite`/`rating` + a `library_selection` flag) so downstream
  screens can offer the same `F`/`V` filtering the library has.
- ui-state keys unified (`library.autopreview` / `library.autoplay`;
  nanosyned's `syxdb_autopreview` migrates at adoption).
- The per-hit `ConfirmScreen` (with `q`/esc stop) and `_coerce_library`
  duck-typing move into the module.

### Step 4 (independent, wanted by the siblings) — shared `.sqs` reader

p2ked TODO 36 and kwsed TODO 22 ask for the same thing verbatim: decode
MidiQuest `.sqs` once, shared, instead of five times. kwsed already has
a working decoder (`kws/soundquest.py`); ensqsqed has another
(`sq/sqs.py`); nanosyned a third. Extract the container parsing
(embedded SysEx stream extraction — no Korg/Ensoniq knowledge) as
`vinsynlib.syxdb.sqs` (or `vinsynlib.sysex.sqs`) first; the per-instrument
message codecs stay project-side.

## 4. What stays project-side (the line)

Per the charter in README/unify2: the wire format, the bank table, the
meaning of a byte.

- **Bridges** (`NanoBridge`, `SQBridge`, `X5Bridge`, …): opcodes,
  addressing, handshakes, timeouts, the write fence, audition.
- **Record layouts and masks**: sizes, name encodings, FX block
  offsets, routing/ROM-remap bit derivations — expressed *through* the
  `RecordCodec`.
- **Containers**: `.ubk`, `.lib`, `.bin`, `.mid` group semantics; the
  SoundDiver library format.
- **Import planners and executors**: bank plans, append/init templates,
  backup → write → read-back-verify, undo.
- **Demo devices** (per UX-SPEC, the demo device stays per-project).

## 5. The four siblings — special needs the API must leave room for

Checked against each repo's current state and TODOs:

- **rxved (Roland XV-2020)** — *the read-mostly consumer.* TODO 8 asks
  for exactly the file-browsing half of this feature (`.syx` DT1
  streams nearly free; Roland `.xvl` container unknown). Constraints:
  no write capability required (the librarian's send/preview paths must
  be optional per adapter, not assumed); preset "capture" plays the
  instrument (gated like a write); user-bank reads are silent but
  presets are name-only via select-and-read; favourites must survive
  for banks whose SRX card is not fitted (catalog keys already handle
  this). Also: its bespoke `xv/backup.py` JSON should migrate to
  `vinsynlib.backup` first.
- **p2ked (E-MU Proteus 2000)** — *name-first, capture-limited.* Silent
  Generic Name Requests for anything fitted (ROM names cacheable
  forever); preset *data* dumps documented but not implemented, so its
  librarian starts as a names/library index, growing to records when
  preset dumps land. Nine-plus thousand slots across 74 banks: import
  volume argues for the store's bulk/transaction API. Wants shared
  `.sqs` (TODO 36). Any send path must coexist with the whole-setup
  write fence, not bypass it.
- **emorphed (E-mu Morpheus)** — *three kinds, strict types.* Presets /
  hyperpresets / midimaps with different sizes (566/484/730 14-bit
  words) in one store — the multi-kind `kind` column x5ded proved,
  generalized. Its `emu/dumps.py` (checksummed `.syx` stream splitter)
  is the best seed for a shared `.syx` frame reader. Best capture
  story of the four (full data by index, silent); writes are honestly
  not offered — the adapter protocol must make "browse/import/dedupe
  only" a first-class configuration. `mypy --strict` clean is required.
  One message returns all names per kind (cheap initial fills).
- **kwsed (Korg Wavestation SR)** — *the stress test.* Banks hold two
  kinds at once with reply-decided kinds; a shared wave-sequence pool
  makes patches a dependency graph (a patch import drags companions —
  the shared import runner needs a hook for drag-alongs, which
  kwsed's `import_companions.py` already models). Card content digests
  (SHA-256 + first-slot fingerprints) map onto the store's digest
  columns. Slow 10-second dumps, per-HCard-bank favourite namespaces,
  two name-padding conventions. kwsed is closest to "already a
  librarian"; its adoption will likely be *interoperation* (its bank
  store feeding the shared store) rather than replacement — plan for
  an adapter, not a cutover.

The common shape these impose on the design: a **capability-declaring
adapter** (write/preview/capture optional and declared, never assumed),
**kind-aware records** (multi-kind stores from day one), and **capture
as a project callback** (the library owns the insert/policy side, the
project owns the read).

## 6. Rollout order

1. `vinsynlib.syxdb` store + digests + policy engine, tests only —
   release as 0.5.0 (the copy-paste it replaces makes this the biggest
   interface addition since 0.3.0; a 0.5 number was burned once by the
   0.4.3 yank, and minor bumps are the family's habit for extractions).
2. Convert nanosyned (hardest codec: routing + remap). Its DB migrates
   in place; `SCHEMA_VERSION` handoff tested against a real v3 file.
3. Convert ensqsqed and x5ded (one release each, per the one-consumer
   rule). Their local `syxdb.py` files shrink to codec + bridge.
4. `vinsynlib.ui.library.LibraryScreen` extraction; convert the three.
5. Shared `.sqs` reader (with kwsed's decoder as the source of truth);
   close p2ked TODO 36 / kwsed TODO 22.
6. Adopt in the siblings: rxved (import-only adapter, closes TODO 8),
   emorphed (three kinds), p2ked (name index first), kwsed
   (interop adapter last).
7. Extend `conformance`/`devchecks` along the way: `db-` command shape,
   library key bindings, ui-state key names — the same treatment
   favourites and the legend got.
