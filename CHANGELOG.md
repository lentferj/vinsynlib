<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
<!-- SPDX-FileCopyrightText: Copyright (C) 2026  vinsynlib contributors -->

# Changelog

Notable changes to vinsynlib. Dates are ISO. Versions follow
[semantic versioning](https://semver.org/), with the caveat that 0.x means
the interfaces may still move — and this library is depended on by ten
siblings, so a 0.x bump is not a licence to move one carelessly.

**Read this before upgrading.** Two of the changes in 0.3.0 make a check
*stricter*, which means a project that was passing can fail on the version
that fixed it. That is the point of both, but it is worth knowing before
CI goes red rather than after. Each such entry is marked **stricter**.

The reasoning behind almost every entry lives in `TODO.md`, which records
the 2026-10-09 code review the 0.3.0 work came from.

## [0.8.1] — 2027-01-01

Two opt-in additions to the shared `DedupeScreen`; nothing is stricter and
a screen built without them looks and behaves exactly as in 0.8.0.

- **Dedupe: batch hide in the similar view (`B`, `batch_hide`).** Asks
  which side (first/second, defaulting to the current side), then a score
  threshold from 0 to 100 (defaulting to the highlighted pair's score;
  `89`, `89.5` and `89 %` are accepted, anything else is refused and asked
  again), then confirms with the record and pair counts. It hides the
  chosen side of every *shown* pair at or above the threshold, so a `/`
  search narrows the batch, in one store transaction when the store has
  one. A row whose hide fails is counted and the rest still land;
  already-hidden rows count as no change. Pairs run from the lower id to
  the higher, so hiding side 2 never hides the lowest id of a connected
  cluster and hiding side 1 never hides the highest. Refused outside the
  similar view, while a scan runs and with no pairs shown; hidden rows are
  restored from the library's hidden view. Lower-case `b` still keeps the
  best row.
- **Dedupe: `extra_column=(label, fn)` (new seam).** The same per-record
  column `LibraryScreen` takes: one column after the id in the exact view,
  and one after each id in the similar view, filled with `fn(record)`,
  rendered as the consumer's own markup exactly as the library screen
  renders it; an exception from `fn` renders an empty cell.
  `LibraryScreen(dedupe_screen=True)` forwards its own `extra_column`.

## [0.8.0] — 2026-12-26

Release B extends the shared library screen and adds opt-in duplicate
review and folder/archive import. No consumer is changed by this
release; adoption follows one project at a time. Nothing is stricter
for consumers that do not opt in, except the library-screen conformance
declaration noted below.

- **LibraryScreen public extension API (new seams).** `visible_records()`
  is the refill override point and `current_rows()` is the frozen
  display-order snapshot; `cursor_record()`, `selected_record()`,
  `refresh_title()`, `update_detail()`, `display_name()`,
  `preview_refusal()`, `preview_source()`, `play_after_load()`,
  `show_preview_result()` and `stage_import()` are public. The
  corresponding private names remain compatibility paths **through
  0.9**. `TABLE_ID`, `TITLE_ID`, `DETAIL_ID` and `view_cycle` are the
  public widget/state names.
- **Hidden rows and the hidden view.** Hidden records are a separate
  view; default listing, search/rating filters and `stage_import()`
  /capture skip them, including dry runs, while an explicit BYPASS
  import can still target a hidden duplicate. The hidden view keeps the
  current search, rating filter and order, and the status reports
  `(N already hidden)` where relevant.
- **Opt-in library keys.** `T`/`cycle_kind`, `d`/`detail`,
  `?`/`help`, `B`/`backup_library` and `C`/`clear_library` appear only
  when the matching constructor options are supplied. `H` toggles
  hide/restore and `home`/`end` move the cursor; they are part of the
  declared library-screen key set. `C` clear is a 3-step confirmation
  and refuses without a configured backup dir or configured clear
  sidecars; verify-before-clear and sidecar handling are explicit.
- **PreviewHost and callback preview (new seam).** `preview_request`
  takes a `PreviewHost` and owns the preview lifecycle; a callback wins
  over a synchronous `previewer` for both manual and auto preview.
  `auto_previewer` defaults to the manual previewer; `auto_preview`
  controls permission (not a persisted toggle). Adapters must finish by
  calling `show_preview_result()`, and the preview source is frozen
  while a request is outstanding. `PREVIEW_UNVERIFIED` is the
  readback-unavailable verdict.
- **Mutation guards (new seams).** `erase_guard` and `discard_guard`
  refuse one mutation by returning a reason string (or `None` to
  allow); they carry no device or sidecar assumption.
- **Opt-in DedupeScreen (`ui/dedupe.py`).** `dedupe_screen=True`
  replaces the legacy two-press `D` report/walk with the shared
  `DedupeScreen` modal; no scan runs at construction. Exact groups are
  store-backed; similar-pair review is explicit and review-only (no
  merge/discard from a similar pair). Similarity runs in a worker via a
  caller-supplied `similar_provider` over immutable row snapshots and
  reports progress through explicit callbacks; untierable groups are
  named and skipped, never invented. Esc/q/backspace clear the regex,
  then return from similar to exact, then close.
- **Folder/archive import (`ui/folderimport.py`, opt-in).** 
  `FolderImport(parse=..., extensions=...)` configures the shared
  folder/archive/file flow; `allow_folder_import=True` and
  `folder_import=` opt in. The parser/group run in a worker with no
  store/widget/settings access; parsing stops cooperatively after the
  current file, including the final file. `commit_units` and
  `after_unit`/`on_complete` run on the main thread; backup/clear use
  `run_busy(thread=False)`. The chooser offers only the three automatic
  folder policies (safe default: skip same sound); per-hit remains in
  legacy row imports. `on_picked` owns remembered-folder state.
  Sidecars, field tables, help/detail prose and device adapters remain
  project-side.
- **Conformance is stricter.** `check_library_screen` now requires
  `H`/`toggle_hide`, `home`/`cursor_home` and `end`/`cursor_end`
  declarations (**stricter**). `T`/`cycle_kind`, `d`/`detail`, `?`/`help`
  and `B`/`backup_library` are required only when the matching constructor
  options are supplied; `C`/`clear_library` only when both
  `clear_sidecars` and `backup_dir` are supplied; `a`/
  `toggle_auto_preview` is optional when `auto_preview=False`. Empty
  tuples count as provided values, not absence.

## [0.7.1] — 2026-12-25

Fixes found while adopting 0.7.0 in kwsed; nothing is stricter.

- **Picker: priority suffix order is honoured.** `FilePickerScreen` and its
  listing ranked every priority suffix equally and sorted by name; a caller's
  ordered tuple (`.syx` before `.mid`) is now the sort order. tg500ed's tuple
  is ordered too, so its listing may change when it moves to this release.
- **Picker: an unreadable start folder opens at home.** A start folder that
  exists but cannot be listed no longer gives an empty table that `home`
  returns to; the picker opens, and `home` returns to, the home directory.
- **Similarity: docstring.** `limit` is per call and `progress`'s total is the
  number of bucketed rows; no behaviour change.

## [0.7.0] — 2026-12-24

Release A of the shared feature set agreed for tg500ed, kwsed, emorphed and
rxved; moves of code those projects copied; no consumer is changed; nothing is
stricter.

- **Archive and folder staging (`staging.py`).** `stage_import_source` and
  `materialize_source` expand a plain file, a directory or an archive (zip,
  tar, gzip, xz, nested, RAR reported as unsupported) into a private staging
  directory with durable provenance, never taking a member's path on trust; the
  temp directory name is the caller's through `temp_prefix`.

- **The ingest driver (`ingest.py`).** `parse_staged` turns staged files into
  `ParsedUnit` batches with no store access (safe in a worker thread) and
  `commit_units` commits them under a duplicate policy, with a hidden-sound
  check, per-unit rollback and progress/cancel hooks; `import_path` runs both
  halves for a CLI, `combine` merges a batch and a summary, and `IngestStore`
  is the protocol the driver needs from a library.

- **Hidden sounds, reindex and a safe clear (`syxdb.py`).** `HiddenSounds` is
  the in-memory index of soft-hidden rows, with `hide`, `restore`,
  `list_hidden`, `hidden_sounds` and `list_records(..., hidden_only=...)` on
  the store; a record codec's `digest_scheme` / `digest_scheme_key` lets the
  store detect a digest change and `reindex` recomputes every row's three
  digests, while `clear_records` deletes all rows; `backup_to` and
  `clear_library` (with `Sidecar`, `ClearReport` and `LibraryClearError`) take
  a verified SQLite snapshot before a destructive clear. Library writers are
  excluded through the clear; callers must separately exclude sidecar writes.

- **Near-duplicate ranking (`similarity.py`).** `find_similar` ranks pairs of
  records within each bucket and `compare` explains a pair, over fields and
  weights a project declares in a `SimilaritySpec` of `Field` values.

- **A "please wait" popup (`ui/busy.py`).** `BusyScreen` is the modal wait
  screen and `run_busy` drives it around work that must block the UI.

- **Status-line colouring (`ui/status.py`).** `status_class` maps a message to
  the status CSS class (refused, attention or plain) so callers do not repeat
  the word lists.

- **A capped legend (`ui/hints.py`).** `Legend` is the key-hint widget and
  `enforce_cap` trims a legend to at most `cap` whole hints (a hint count, not
  a line budget), raising `LegendCapExceeded` only when `strict=True`.

- **File and folder picking (`ui/picker.py`).** `FilePickerScreen` is the
  modal picker with filter-as-you-type, an optional folder answer and a
  remembered start directory.

- **A help window (`ui/help.py`).** `HelpModal` shows the help text that
  `format_help` / `render_help` build from a caller's sections.

- **Record detail and comparison (`ui/detail.py`).** `RecordDetailScreen`
  shows one record's detail lines, or two records side by side from
  `compare_lines`.

- **Import progress (`ui/ingest.py`).** `IngestProgressScreen` is the modal
  progress window for a staged import, with a clean stop.

### Behaviour notes for adopters

- staging reports a symlinked directory ("symlinked directory not followed",
  tg500ed skipped it silently) and reports a broken symlink ("broken symlink")
  only when its name passes the extension filter;
- staging keeps tg500ed's depth rule -- an archive past "maximum archive
  depth" is reported and kept as a plain file (kwsed's copy dropped it);
- `reindex` rewrites the digests only (tg500ed's re-derived names);
- the busy popup and the progress window never call `dismiss` on a screen that
  is not on top (Textual pops the top screen; both copies could close another
  modal);
- similarity differences read from the lower id to the higher, the A → B the
  compare view prints (tg500ed could print one backwards);
- the picker answers a folder with `ctrl+d` only when `allow_directories` is
  set, and its `remembered_folder` after a folder answer is the folder's
  parent;
- emorphed gains archive import by moving to `staging.py`.

## [0.6.1] — 2026-12-13

Two additive seams, so a browser can report what an import or capture
decided row by row without copying the walk.

- **A drop names the row it dropped (`syxdb.py`).** `Skip` gains an
  optional `row` field for the incoming record a policy dropped --
  loosely typed, because the record's type belongs to the browser
  walking, and `None` when `apply_policy` decided without one, so
  existing constructions are unchanged. The live walk and the dry run
  fill it, including a discard at the per-hit prompt.

- **A finished run is reportable (`ui/library.py`).**
  `LibraryScreen.report_import_run()` is called once per import or
  capture, after the closing sentence, with the run's ledger, verb,
  inserted count, stop flag and provenance tail. The default is a
  no-op; an override that raises is reported on the status line rather
  than taking the browser down.

## [0.6.0] — 2026-12-11

nanosyned, ensqsqed and x5ded each shipped a copy of the same SQLite patch
library. The copies agreed on everything that is not the instrument -- the
schema, the duplicate tiers, the merge rule, the policy table, the browser
keys -- and drifted at the edges. The agreement now lives here in one place:
the store, the duplicate policy engine, the browser screen and the `.sqs`
container reader. The wire format, the bit masks, the containers and the
device flows stay project-side, where the manufacturer put them.

- **One patch store, with the manufacturer's part injected (`syxdb.py`).**
  `SyxLibrary` is the SQLite store the three siblings copied: WAL, a
  `user_version` fence, one lock-holding connection, and the same `records`
  table and indexes. A `RecordCodec` supplies what differs -- record size,
  the name, the sound mask, optional FX bytes, an extra (ROM-remap) mask --
  so the library owns the questions and the project owns the answers.
  `sound_digest`, `full_digest` and the extra digest ask three different
  questions; the `full` / `fx-only` / `remap` tiers are computed against
  another row instead of stored in a column nobody needed. Duplicates are
  grouped in the siblings' survivor order and merged by their rule (max
  rating, favourite OR-ed, tags and note only where the survivor has none,
  earliest import). `DuplicatePolicy`, `apply_policy` and `ImportRun` carry
  the four policies -- bypass, discard-full, discard-sound, per-hit -- and
  the keep-or-revert run out of three copies; `add_cli` supplies the `db-*`
  flag group in the family's order.

- **The CLI selection layer speaks the store's regex (`syxdb.py`).**
  `SelectionFilter`'s search is now the same case-insensitive
  `re.search` against the name alone that `list_records` runs, `--search`
  takes metavar `RE`, and a pattern that does not compile is refused at
  construction by `selection_of` with the store's one-line ValueError --
  not quietly treated as a substring or a late failure. `add_cli` gains a
  `dry_run=False` keyword for commands that have no dry run to offer, so
  an accepted-and-ignored flag never ships; a `policy=False` knob now
  completes the set, so the duplicate trio is also the caller's to
  decline -- a read-only listing takes `--db` and the selection flags
  with no policy it would never consult, and a send that owns a
  `--dry-run` of its own takes the group without a collision at parser
  build. (From the nanosyned adoption.)

- **Record-aware mask hooks (`syxdb.py`).** A codec's masks can be facts
  about a record, not merely a kind -- nanosyned's output-routing and
  remap bits sit where each sound block's keyboard/drum mode bit puts
  them. The digest paths now ask `sound_mask_for(record, kind)` and
  `extra_mask_for(record, kind)`, which default to the kind-only
  `sound_mask(kind)` / `extra_mask(kind)`: static codecs are untouched,
  and a record-dependent codec overrides the `_for` spellings instead of
  guessing what its records have not told it. (From the nanosyned
  adoption.)

- **The first real migration: nanosyned's v3 store (`syxdb.py`).** A file
  at nanosyned's own schema numbering is no longer refused on sight: one
  whose `records` table carries `remap_digest`, the column only that
  store ever wrote, is renamed into the shared schema in a single
  transaction — `remap_digest` becomes `extra_digest`, the extra index is
  rebuilt under its shared name, the shared `user_version` is stamped —
  and a step that fails rolls all of it back, leaving the file byte for
  byte as it was read. The same fence now also reopens a file this build
  wrote, which it used to refuse against itself. Nanosyned's intermediate
  numbering (1 and 2) stays refused: those files' digest columns were
  computed before routing left the sound mask, and only the instrument
  codec can recompute them. (From the nanosyned adoption.)

- **The adopters' v1 store migrates (`syxdb.py`).** ensqsqed's (and
  later x5ded's) local store numbered itself 1 with the shared record
  columns but no `extra_digest`; `SyxLibrary._migrate` now recognises
  that shape by its columns, adds the empty `extra_digest` and its index
  in one transaction, keeps every other column (including ensqsqed's
  reserved `tier`) and never recomputes a digest. A v1 file of an
  unrecognised shape is still refused. Proven against real legacy
  fixtures from ensqsqed and x5ded — the x5ded file a two-kind store
  with annotations and FX-tier pairs, reopened through the shared codec
  with its digests reproduced and no migration code changed. (From the
  ensqsqed and x5ded adoptions.)

- **A row's bytes can be rewritten in place (`syxdb.py`).**
  `SyxLibrary.set_record` replaces a row's record and recomputes the name,
  `name_key` and all three digests exactly as `insert_record` would have
  stored them, in one transaction: a digest is a lookup key, and one left
  over from the old bytes would hide a rewritten row from every lookup
  that asks the new ones. Kind, provenance and annotations stay — a
  rewrite changes what a row *holds*, not what it *is* — and refusing a
  rewrite (wrong width, wrong kind, missing id) leaves the row byte for
  byte as it was. The looser lookup key is now public as `extra_digest`
  for the same reason `sound_digest` is: a caller rewriting records
  recomputes through the same paths the store does, not a private
  spelling of them. `list_records`' `search=` is a case-insensitive
  regular expression, as all three siblings' stores spelled a search
  (ensqsqed compiled its pattern without the flag; nanosyned and x5ded,
  the majority and the adopter this run is converting, match
  case-insensitively), with an inline `(?-i:...)` to want the case back
  and an invalid pattern refused as a `ValueError` that names the
  compiler's own reason rather than quietly filtering nothing. (From the
  nanosyned adoption.)

- **`SyxLibrary.discard` keeps its merge promise (`syxdb.py`).**
  With `merge_into=` given, a missing doomed id was a `KeyError` while a
  missing survivor was the documented `ValueError` — the docstring says
  both ids must exist and differ, and a refused merge deletes nothing, so
  either id missing is now the same `ValueError` naming the id. A plain
  `discard` of a missing id stays a `KeyError`: there the caller asked to
  delete one specific row. Nanosyned kept a pre-check shim only for this.
  (From the nanosyned adoption.)

- **The browser screen, with the device left outside (`ui/library.py`).**
  `LibraryScreen` is the flow all three wrote: the shared columns, the
  `f * t n / V v s I c D i l w E esc` keys, import and dedupe chains, send,
  preview, and the refusal while a chain is live. It talks to the project
  through three Protocols -- `CaptureSource`, `Sender`, `Previewer` -- and
  each capability is declared, never assumed: a read-mostly instrument can
  offer capture and no write key. A send hands a frozen `SourceBank` to the
  project's own executor, with the library's `favourite` and `rating`
  annotations and a `library_selection` flag so the next screen can offer
  the same filters; no write happens here, to the device or to the store.
  `PreviewResult` is data, so a read-back that differs only in remap bits
  is a remap, not a mismatch.

- **The `.sqs` container reader (`sysex.py`).** The IFF walk and the
  `F0`...`F7` split that three siblings wrote separately stop at the frame
  boundary: an embedded stream comes back as frames with a whole /
  truncated / empty verdict, a native MidiQuest body is refused rather
  than guessed at, and no manufacturer ID, checksum table or instrument
  knowledge lives here. The frames go back to the caller, because what a
  message means is the project's question.

- **The `.sqs` reader speaks both dialects (`sysex.py`).** The family
  writes two containers: the banked one (FORM ... BANK, sizes trusted, a
  dangling frame returned with a verdict) and nanosyned's listed one (a
  LIST of plain FORM chunks, sizes that drift and are therefore never
  walked, a dangling header dropped for a resync at the next header). The
  dialect is detected from the FORM records themselves and each is read by
  its own writer's rules, named on `SqsFile.dialect`; `SqsFile.banks` gives
  one payload per FORM with empty banks kept, `SqsFile.dropped` counts the
  listed dialect's abandoned headers, `is_sqs` is the cheap four-byte sniff
  (true even for native-body files), and a container with no frames reads
  as empty in both dialects -- `SqsUnsupported` stays only the
  MidiQuest-native refusal. The banked dialect now also exposes its raw
  bodies: `SqsFile.bodies` gives one raw `BODY` per chunk (in addition
  to the per-FORM `banks`), so a consumer whose message layout is a
  fixed-slot array can decode by the body's own rules; the listed
  dialect reports none. No manufacturer knowledge came with any of it:
  the frames still go back to the caller. (From the nanosyned and
  ensqsqed adoptions.)

- **The capture seam carries annotations, failures and refusals
  (`ui/library.py`).** `CaptureSource.items()` now returns frozen
  `CaptureItem`s whose `favourite`/`rating`/`tags`/`note` the screen
  copies verbatim into `insert_record`; an optional duck-typed
  `failures()` member (or plain `failures` attribute) names the slots a
  sweep could not read in the capture report; a send handler's refusal is
  rendered as the send result instead of escaping `action_send`; and a
  failed audition after a verified load names its reason from
  `PreviewResult.detail`. Adopters note: a capture adapter still
  returning the old `(slot, name, record, kind)` 4-tuples breaks under
  the new protocol — attribute access on a tuple raises
  `AttributeError` — so a tuple-based `CaptureSource` must convert to
  `CaptureItem` at adoption time. (From the nanosyned adoption.)

- **A capture item may name its bank, and an empty refused sweep names
  its failures (`ui/library.py`).** `CaptureItem.source_label` lets a
  single sweep that spans more than one bank keep each row's provenance:
  the screen stores the item's own label and falls back to
  `CaptureSource.label()` only when the item names none, so a one-bank
  source needs no per-item label. A sweep that returns no rows now
  refuses with the adapter's `failures` named —
  `nothing to capture; N failed slot(s): ...` — instead of hiding a
  whole-bank failure behind a bare `nothing to capture`. (From the
  x5ded adoption.)

- **The library screen's source row carries the import path
  (`ui/library.py`).** `SourceRow.source_path` rides the file/container
  import into `insert_record`, so a consumer's stored provenance is
  complete; the screenshot/table seams are unchanged. (From the ensqsqed
  adoption.)

- **The browser refuses a search that does not compile (`ui/library.py`).**
  `action_search` compiles the needle with the store's exact spelling
  before committing it — an invalid pattern is a refused status line
  carrying the store's one-line message, the previous search stays in
  force and the table is not refilled, where before the store's
  `ValueError` escaped the refill rebuild inside the dismiss callback and
  took the screen down. (From the nanosyned adoption.)

- **The browser gains a per-row display seam (`ui/library.py`).** Facts
  the store's columns do not carry — nanosyned's output-routing column
  and its digest prefixes — are the consumer's to derive from the record
  bytes: an optional `row_note(record)` renders its own markup segment at
  the end of the detail line and, in a duplicate prompt, appends beside
  the tier (a two-argument `row_note(record, match)` also receives the
  match, so a pair fact such as "output routing differs" has an outlet);
  an optional `extra_column=("out", cell)` is one trailing table column
  the consumer names and fills. Unwired, the screen renders exactly as
  before. (From the nanosyned adoption.)

- **The browser's ui-state and import seams open up (`ui/library.py`).**
  An optional `ui_state_settings=` hands the screen the consumer's own
  `Settings`, so the two preview toggles persist in the application's
  ui-state file under its name instead of earning a second file stamped
  with the library's — the owner guard stays the truth either way; and
  `import_source` may return `None` to signal a modal of its own (a file
  picker, a bank choice), delivering the outcome later through the new
  public `stage_import(rows)` / `stage_import(error=…)` / `stage_import()`
  (cancel), so the screen says it is waiting instead of the wrong
  "nothing to import". The synchronous shape is unchanged. (From the
  nanosyned adoption.)

- **The binding checks read the merge Textual runs (`conformance.py`).**
  `_bindings_of` walked a class's own `BINDINGS` attribute, but a screen
  is run on `DOMNode._merge_bindings`, which merges `BINDINGS` across the
  whole MRO — subclass wins per key, `_inherit_bindings = False` cuts the
  inherited keys off below it. A consumer screen that added a key the
  documented way therefore reported every inherited key as unbound and
  every library action as bound to nothing. `_bindings_of` now does
  DOMNode's walk (without importing Textual: a class that never declared
  the flag inherits `True`, and the checks keep working on plain fakes),
  so `check_bindings` and `check_library_screen` read what the app's own
  Pilot tests drive. It also reads both spellings `BindingType` allows:
  a consumer declaring `BINDINGS` as `("key", "action"[, "label"])`
  tuples was silently skipped as unbound, though Textual unpacks the
  tuple into a `Binding` and runs it all the same. (From the nanosyned
  adoption.)

- **The codec checks speak to record-dependent codecs (`devchecks.py`).**
  `check_codec` and `codec_masks_disjoint` asked the kind-only
  `sound_mask(kind)` / `extra_mask(kind)`, which a codec whose masks move
  with the record honestly refuses — so the honest codec could not be
  checked at all. Both now ask the record-aware `sound_mask_for` /
  `extra_mask_for` for one all-zero record of the kind's declared width,
  the same representative `fx_bytes` is probed with: a spot check, not
  the whole story a project's golden digests give, and a codec that will
  not answer even for a record skips the mask invariants rather than
  being guessed at. (From the nanosyned adoption.)

- **Mixed banked bodies are scanned, not refused (`sysex.py`).** The
  SoundQuest-era writer embeds complete `F0`…`F7` frames inside a `BODY` that
  is otherwise MidiQuest-native, so the pure-stream/native split came back
  with a silently empty bank while legacy read the frames out of the same
  bytes. A banked body that is neither a pure stream nor frame-free native
  data is now scanned with `split_frames`' verdict discipline and its
  complete frames become that FORM's bank payload; the native bytes around
  them are not payload and are counted in the new `SqsFile.mixed_bodies`.
  A body with no complete frame is still native, still refused the kwsed
  way, and the dropped-leading-`F0` repair keeps its first-byte guard.
  (From the nanosyned adoption.)

- **The fence keeps its no-write promise for a remap-shaped file at an
  unknown version (`syxdb.py`).** A file carrying nanosyned's
  `remap_digest` but stamped `user_version` 0 slipped past every
  recognition branch into the fresh-file path, where the schema script
  wrote what it managed onto the foreign table in autocommit and then
  died on the `extra_digest` column that was not there. The shape
  marker is the reader and the version number picks the migration, so
  a table the migration does not know is now refused before anything
  is written. (From the review.)

- **A consumer subclass has a public surface on the browser
  (`ui/library.py`).** The device-key subclass a consumer ships reached
  five privates — the rows, the status line, the store, the busy
  refusal and the place-keeping refill — and a library refactor of any
  of them would have silently broken its one key. They now have
  documented public spellings delegating one way to the unchanged
  privates: `library` (the coerced store, readonly), `current_rows()`
  (the view's rows as a snapshot tuple, because the live list is the
  cursor arithmetic's own), `say(text, *, refused=False)`,
  `refuse_if_busy()` (the refusal sentence, or `None` when free), and
  `refill_keeping_place()`. (From the review.)

- **A malformed `failures` channel is refused, not a crash
  (`ui/library.py`).** A capture source whose `failures` sequence held
  something other than `(slot, sentence)` pairs — a bare int, a triple —
  raised `TypeError` past the capture handler and took the `c` press
  down with it. The coercion now re-raises as a `ValueError` naming the
  channel, so the screen renders the broken seam like every other
  unreadable source, with nothing inserted. (From the review.)

- **A wrongly-spelled `row_note` renders its breakage, not a crash
  (`ui/library.py`).** A zero-argument seam — or one that raises
  `TypeError` of its own inside a well-spelled callback — was called
  unguarded, and the error escaped the detail refill and the duplicate
  prompt and took the screen down with it. The seam call is now
  wrapped: the error renders as the note itself, naming the seam,
  because the two spellings of "broken" cannot be told apart at the
  call and a note is a segment, never a crash. (From the review.)

- **The dedupe walk's closing line tells the truth (`ui/library.py`).**
  A group was counted as cleaned even when the store had refused every
  one of its discards, and a group whose tiers failed to compute —
  digest drift after a migration, say — was presented anyway, its rows
  confirmable for discarding on no tier information at all. A group now
  counts as cleaned only when at least one discard landed; a confirmed
  group whose every discard was refused is named as refused in the
  closing line rather than counted, and an untierable group is refused
  whole, never presented — the cause named on the status line at the
  refusal and beside the count in the closing line — while the walk
  carries on with the next group. (From the review.)

- **A bare `None` at a per-hit prompt makes no decision
  (`ui/library.py`).** An external dismissal of the duplicate question
  fell into the discard branch, so the incoming row was dropped with
  nobody having said so — while the stop dialog treats the same `None`
  as resume. The per-hit prompt now settles `None` the same honest way:
  the walk resumes at the same hit and asks again, so a `None` can
  neither store nor drop the row and only a real answer decides its
  fate. The three answers — insert, discard, no-decision — are stated
  on the prompt helper's contract. (From the review.)

- **An SQLite-level refusal during the import walk ends the run
  honestly (`ui/library.py`).** The import walk caught only the
  codec-level refusal families, so an `sqlite3.OperationalError` from
  the store's own insert or lookup — a full disk, a failed WAL write, a
  locked database — escaped the walk and tore the application down,
  breaking the walk's own promise that a refusing store ends with a
  refused status. Both sites now catch `sqlite3.Error` beside the codec
  families: the run finishes the same way, naming the row and the
  storage error, with the rows already inserted kept in place and no
  keep-or-revert question offered (the store said no; the ledger is
  stated, not renegotiated). (From the review.)

- **The mixed-body scan keeps the empty frame, like both paths around it
  (`sysex.py`).** A mixed banked body excluded an `F0 F7` from its bank
  payload because the empty-frame verdict is not an empty `error`, while
  the same bytes starting with `F0` kept it whole (the pure-stream path
  hands the body over verbatim) and the listed dialect's scan kept it in
  its banks. An empty frame is structurally complete, merely zero-length
  -- evidence the writer wrote -- so the mixed scan now excludes only the
  unterminated verdict, the same filter the listed path spans by, and a
  body whose only frames are empty ones is scanned (its bank is those
  frames) rather than refused as MidiQuest-native. The refusal still
  means what it meant: no frame at all in the body. (From the review.)

## [0.4.5] — 2026-11-28

A correctness follow-up to the 0.4.4 legend cap, for two corners the
first cut got wrong, and a correction to what 0.4.4 claimed.

- **The cap cuts between hints, not characters (`ui/hints.py`).** 0.4.4
  sliced the wrapped line at a character offset and backed off to the
  last separator in the slice. A separator that occurs *inside* a hint —
  a custom separator that is a substring of the text, or a block that
  contains one — could be mistaken for a boundary and the hint cut
  mid-label, and a single hint wider than the line was shown half-done.
  The 0.4.4 claim that "no partial hint is ever shown" was wrong for
  both. The cut now re-packs the remaining blocks with room reserved
  for the pointer, so a hint is shown whole or not at all; one too wide
  for the pointer line is dropped whole behind it.
- **`MORE` is documented as needing to fit the width.** A pointer wider
  than the line is cut rather than wrapped, and no hint is cut to make
  room for it.
- The unused module-level `MAX_LINES` and `MORE` aliases are gone;
  `KeyHints` was always the source of truth.

## [0.4.4] — 2026-11-12

A fix release for the shared legend. Uncapped, it wrapped to half the
screen on a narrow terminal, and the first render could stand until a
resize redrew it.

- **The legend is capped at two lines (`ui/hints.py`).** `KeyHints` now
  truncates at `MAX_LINES` — 2, a class attribute an app can override —
  and the last line ends with an explicit pointer (`MORE`, `… ? for all
  keys`) to the full list. A legend that already fits is rendered
  unchanged. The cut lands on hint boundaries, so no partial hint is
  ever shown, and no key is dropped silently: the pointer tells the user
  where the rest live.

## [0.4.3] — 2026-11-01

A fix release for the shared choice modal. The same code was briefly
published as `0.5.0`; that number was too large for a patch, and `0.5.0`
has been yanked. This is the release to use.

- **`ChoiceScreen` has one navigation owner (`ui/modals.py`).** The
  screen and its focused `DataTable` both handled `up`/`down`, so the
  visible cursor and the private `_current` could disagree: the `[x]`
  marker stayed on one row while the highlighted row moved, and `enter`
  returned the marker's index rather than the row the user was looking
  at. The screen's `on_key` handling is gone; the table owns the keys,
  and `DataTable.RowHighlighted` now updates `_current` and the marker.
  `on_mount` focuses the table. The regression test presses `down`, `up`,
  and `enter` and asserts the cursor, marker cells, and returned index
  agree. This is the shared screen x5ded worked around locally.

## [0.4.2] — 2026-10-13

Additive, and the two halves land together because each is half of the
same answer to "which build is this, and can I read it?" — the frame a
tool fills with its own words, and the line that names the build under
them. Reasoning in `docs/unify2.md` §3.2.

- **One frame for the family's nine copies (`ui/report.py`).**
  `ReportScreen(ModalScreen[None])`, a `(title, body)` signature,
  escape and q to close, a `DEFAULT_CSS` that is the geometry the family
  already wrote. The words are the tool's own and are passed in; the
  library supplies the box. The divergences are all subclasses, not
  parameters — an extra `enter` (rxved), a `footer` argument and ids
  (s3ked), a narrower box with a hidden `q` (eosed) — because Textual
  already resolves the three things those subclasses need: it merges
  `BINDINGS` per key with the most derived class winning, it merges
  `DEFAULT_CSS` down the MRO, and a `compose` override replaces the
  inside wholesale. A parameter for each one would be a bag of switches
  the library would spend the rest of its life interpreting. Both
  subclasses are tests (`tests/test_report.py:103`, `:120`), so a frame
  that stops being able to express them fails loudly.

- **The body scrolls (`ui/report.py`).** The one thing in the frame that
  is not cosmetic: a `Static` with `overflow-y: auto` does not scroll in
  Textual, which is what all eight family copies put on their body, so a
  long help was clipped to its first screenful in every one of them.
  The body lives in a `VerticalScroll` now, and `test_report.py` fails if
  it ever stops being one.

- **The two `ReportScreen`s are named (`ui/report.py:47-52`).** The frame
  is not `vinsynlib.ui.modals.ReportScreen`, the library's own result
  modal — a `(title, lines)` screen a tool *composes*, with `enter`
  closing it and no box. They share the name because both answer to it
  and share nothing else; the docstring draws the boundary, because
  otherwise two same-named public classes in one package is a trap for
  the next reader.

- **Which build is running (`build.py`).** `build_of(distribution,
  origin=None)` answers per distribution, in one place: a repo-loaded
  `Build(version, commit, tag)`, `version_of`, and nothing else that
  shells out. Stdlib only — no git, no subprocess, no network, and no
  invented value: a value that cannot be proved stays `None`. The lookup
  tries the installed version, then PEP 610's `direct_url.json`, then a
  path inside the checkout (`_commit_for`, `:104`) — loose ref,
  packed-ref, and the tagged-object unwrap that answers a linked
  worktree, whose HEAD sits in the worktree and whose refs are one
  `commondir` away (`_refs_dir`, `:202`). The `file:` URL is converted
  the platform's way (`_path_of_file_url`), because a URI's path is not a
  filesystem path: a drive letter arrives with a slash in front of it,
  and only one of the three platforms reads that slash as harmless.

- **The answer is tiered, because the truth is (`build.py`).** A checkout
  can prove a commit, so it says one, and the tag that points at it when
  there is one. A release cannot — a wheel is built from an sdist with
  no `.git` in it — so it says its version, which is the identity the
  family tags, and `0.4.2` resolves to exactly one commit here. A build
  that proves neither says so, in words that read as an answer rather
  than a truncation. Three tiers, all in `tests/test_build.py`.

- **One version implementation (`cli.py`).** `_version_of` delegates to
  `build.version_of` rather than forking it. Same answer, one
  implementation, so a help screen naming a build cannot drift from the
  command line about which version is installed. The name stays where
  the command line's callers expect it.

- **One consumer: p2ked**, on its own branch `report-from-library`, which
  is not part of this release. Its `_help` now names both components —
  this tool and the library under it — built from `build_of`, so a
  support question starting with "which version?" does not need a trip
  through a git CLI. The other eight copies stay exactly where they
  are; retiring them is the follow-up the family now has (emorphed
  `app.py:118`, ensqsqed `app.py:114`, kwsed `app.py:132`, nanosyned
  `app.py:113`, x5ded `app.py:110`, rxved `screens.py:233`, s3ked
  `app.py:493`, eosed `app.py:317`).

## [0.4.1] — 2026-10-12

Additive, and the default door is untouched: `undo()` and `undo_all()`
keep their signatures, their sentences and their tests. What is added is a
second door, for the tool whose undo work runs somewhere other than the
thread that decided it -- which is the one the family's hardest case
needed. Reasoning in `TODO.md` §2.6.

- **A plan/execute seam (`undo.py`).** `UndoLog.plan(count)` says *which*
  entries -- newest-first, `min(count, len)` clamped, gate-checked -- and
  takes them off the log as it does; `settle(results)` reports a batch that
  ran elsewhere, one sentence from the facts (applied, failures, refusal,
  empty). Two doors, because the family has two failure modes and neither
  is a bug to fix into the other: `undo()`/`undo_all()` keep
  pop-only-after-success, right whenever undo means re-sending a value,
  while `plan()`/`settle()` consume on take, right whenever a write the
  unit refused must not be replayed by the next press. A tool whose
  failure mode is a retry pushes back what failed; one whose is not does
  nothing.
- **Per-entry failure (`undo.py`).** `apply_hook` may now answer `False`
  for "this entry failed": the batch carries on past it, the entry stays
  on the log, and the number reported is the number that actually
  applied. Raising still stops the batch and names the exception on
  `last_error` -- a raise is the hook saying it could not try, a `False`
  is it saying the unit refused, and a project gets to ask either.
  **A hook returning a falsy value is now read as a failure where before
  it was ignored**; a hook returning `None`, the documented contract, is
  unaffected. `UndoLog` shipped in 0.4.0 with no consumers, so nothing in
  the family changes behaviour today -- but a hook that was returning
  `False` for "fine" should return `None`.
- **Inspectability (`undo.py`).** `__iter__` (oldest first, so a history
  screen can render the log without replaying it), `clear()`, and
  `last_refusal`, so a tool can tell "the gate said no" from "the log was
  empty" without consulting a gate it already owns.
- **First consumer: p2ked**, on its own branch. Its undo spans two media
  -- MIDI writes on a worker thread, and SQLite favourites writes with no
  wire at all -- fails per entry, and consumes entries as it plans. One
  log now holds all four kinds of change, the plan comes from the library,
  and the app keeps its own words. The other three (rxved, eosed, s3ked)
  are not converted yet: `TODO.md` §2.6.2 puts rxved first and s3ked
  behind a note from a real instrument.

## [0.4.0] — 2026-10-11

Library only, no consumers yet. Each item landed with tests and no
importers, per the per-extraction checklist.

- **Wave 1 (0.4.0).** Launch reporter: `midi.say_probing`,
  `say_fallback` and `say_connected` (the family's one-line notices;
  `open_remembered_or_swept` installs `say_fallback` by default when
  neither hook is passed). `PromptScreen` modal text prompt
  (`ModalScreen[str | None]`; `escape` cancels). `ConfirmScreen`
  yes/no modal (`ModalScreen[bool]`; `y` confirms, `n`/`escape`
  cancel; `danger` flag for destructive actions). `favorites.rating_cell`
  rating glyph (filled stars plus empty dots, blank for zero,
  five-dot scale). `render.py` headless `table` and `progress`
  helpers (no Textual).
- **Transport (`midi.py`, §3.8).** `ThrottledOut` gaps only
  0xF0-leading sends (ordinary MIDI passes through; `SYSEX_GAP` is a
  floor, not a measured figure); `MultiIn` polls 1+ ports behind a
  MidiIn-compatible facade; `open_input` enables SysEx and opens
  leak-free; `open_output` opens leak-free. eosed/s3ked `write_gap`
  and the `_close_and_delete` helper are folded in.
- **Identity (`midi.py`, §3.9).** `identity_request(device=0x7F)`,
  frozen `IdentityReply`/`DeviceIdentity`, and
  `parse_identity_reply` — which rejects an echoed Request (the
  Thru-loop trap) and parses foreign-manufacturer Replies with no
  manufacturer filter. Family-code predicates stay project-side.
- **Undo log (`undo.py`, §3.5).** The R1–R6 log from `TODO.md` §2:
  inspectable records, no threads/locks, apply/gate/status hooks, and
  the pop-only-after-revert invariant. `HistoryScreen` is deferred.
- **Backup envelope (`backup.py`, §3.14).** `FORMAT=1` JSON envelope
  (`save` never overwrites, `load` refuses wrong version/kind,
  `list_backups` surfaces corrupt files as data with `error`). Kinds
  and names are caller-supplied; nothing here talks to MIDI.
- **App contract (`ui/protocol.py`, §6.4) + `BrowserApp`
  (`ui/browser.py`, §3.11) + worker (`ui/work.py`, §3.10).**
  Screens type their caller as `AppProtocol`, never `BrowserApp`.
  Load-bearing rule: progress never overwrites a refusal. `BusyGate`
  refuses on the main thread before the worker and clears in `finally`;
  `close_when_idle` never closes mid-exchange.
- **Modals (`ui/modals.py`, §3.12).** `ReportScreen`, `ChoiceScreen`
  (Enter `priority=True` — DataTable eats it otherwise),
  `SearchScreen`, `RatingFilter` + `RatingFilterScreen`
  (escape returns unchanged, x-then-enter clears), `CategoryScreen`
  (`{code: (label, count)}` param, not `CATEGORY_NAMES`), and a
  two-table `PickerScreen` whose row keys use the catalog grammar.
- **Catalog (`catalog.py` + `livenames.py`, §3.6).** Key is
  `bank_id[:kind]:number` on the DISPLAY number (`kind` defaults
  `""`); wire-keyed rows convert at the edge. No categories — those
  are Roland's. The live-name sidecar persists between runs.
- **Config (`config.py`, §3.7 + §3.15).** `config_dir(tool)` and
  `default_config_path(tool)` are available for a new tool to opt in
  to a per-tool directory; shipped tools keep the relative default
  until they adopt it. `MIGRATION_NOTE` and `config_help` for anyone
  with an existing `config.toml`. ui-state as a key-namespaced view
  (`UNSET` vs `None`, bool-before-int, `None` removes the key).

### Review fixes — 2026-10-11 (DS41F)

Fixes from the code review of the above, `docs`-free and library-only.

- **`parse_identity_reply` no longer requires a checksum.** The
  Universal Identity Reply has no checksum byte, so the previous
  `sum(inner) % 128 != 0` test rejected every real device's reply. The
  Thru-loop guard is the sub-ID check (reply `06 02` vs request
  `06 01`), which is unchanged. Tests now build spec-shaped frames and
  include literal-reply regressions.
- **`catalog.load` refuses a non-dict `banks`** with a named
  `ValueError` instead of an incidental `AttributeError`.
- **One key grammar.** `PickerScreen` builds and parses row keys with
  `catalog.make_key`/`split_key` (`bank_id[:kind]:number`) instead of
  its own `rsplit` scheme; a bank can carry an optional kind, so a bank
  holding two kinds round-trips. The picker returns
  `(bank_id, number, kind)`.
- **A refusal message survives progress.** `BrowserApp.notify_progress`
  records progress in `last_progress` and no longer overwrites a
  refused `last_status`; the flag and `#status.refused` class stay set.
- **`BusyGate` has an in-progress state.** `__enter__`/`__exit__` track
  it so `close_when_idle` can see a running exchange and will not close
  the bridge mid-exchange even though the refusal was consumed.
- **Undo failure is signalled.** A failed revert is reported distinctly
  from an empty log (message + `last_error`); a hookless log raises on
  undo rather than silently discarding records. R4 invariants are
  unchanged.
- **Nits:** `open_output`'s docstring corrected (MidiOut does not gate
  SysEx); the unreachable `0x7D`/`0x7F` branch removed;
  `_close_and_delete` is no longer exported. W1 (mid-import
  `dataclasses` cost in `midi.py`): every consumer already imports
  `dataclasses` (3-13 sites each), so the real-world marginal cost
  is zero; no change.

## [0.3.1] — 2026-10-10

A patch release, the same day as 0.3.0, because the first consumer to adopt
the new check found a diagnostic worth fixing before the other nine did.

- **`release_parts_drift` distinguishes an unreadable path from a missing
  function.** Adopting the check means working out where a project's
  `entry.py` sits relative to its test directory, and that gets done wrong at
  least once. Reporting a file that is not there as "has no _release_parts to
  check" sends the reader looking through the wrong file instead of at the
  path. Found by eosed, the first adopter, whose `entry.py` is one level up
  from `tests/` rather than two.

## [0.3.0] — 2026-10-10

Interfaces still moving, on the 0.x line. Nothing here is a deliberate
break for its own sake; the two that are breaks are listed under
**Breaking** with what to do about them.

### Breaking

- **`Favorites.add()` refuses a rating outside 0-5.** It now raises
  `ValueError`, where it used to store whatever it was given. The column
  carries no `CHECK` constraint, so the range was only ever as good as the
  code that wrote it — and `set_rating` was checking it while `add`, the
  method under it, was not. A caller passing an out-of-range rating to
  either one now gets the same refusal.

  Verified against all ten consumers before shipping: every observed call
  used 2-5, and the out-of-range ones were already wrapped in
  `pytest.raises`, so nothing in the family changes behaviour. A caller
  outside it that was relying on a stored `99` has been broken all along.

- **`spec.Subcommand.extra` is gone.** It was populated by nothing and read
  by nothing; it stayed behind a generated dataclass field. Removing it
  changes the constructor's arity, so a project constructing `Subcommand`
  positionally past `group` would notice.

### Changed

- **`devchecks.config_saves_without_path` catches a `save_ports` with no
  path** — the one writer most likely to be called, and the one whose
  `path` is the *third* argument rather than the second. It decides
  "names a path" from a per-method arity table now instead of one number,
  because the arity is not uniform across the writers. **Stricter:** a
  project whose test calls `config.save_ports("A", "B")` was writing
  `config.toml` into its checkout and passing; it is now reported. The
  guard runs in nine projects' suites, and the change was verified against
  all of them first — it flags nothing new anywhere in the family.

- **`favorites.tags()` and `favorites.with_tag()` read the columns they
  use.** Both were calling `all(order="bank")`, which is `SELECT *` over
  every active row; `tags()` needs one column and `with_tag()` needs the
  identity and the tags. `with_tag` now filters a row *before* building a
  `Favorite` for it, so a bank carrying no match builds no objects. Same
  results, less work — over 800 rows `tags()` went from 2.9 ms to 2.0 ms,
  which is not dramatic but is free.

- **`spec.flag_names(tier="editor")` is the editor tier, not one flag.** It
  returned `("allow-write",)`, so an editor tool asking the spec for its
  flags was handed the editor-*only* flag and none of the thirteen shared
  ones. It is now the superset the name promises — fourteen flags against
  the browser tier's thirteen — and an unknown tier raises rather than
  quietly returning the browser set.

- **`conformance.check_terms` reports a word that shadows a family word.**
  `Terminology.word()` looks in `own` *before* `FAMILY`, so a tool's own
  spelling of "favourite" silently replaced the family's everywhere
  `word()` is called — and the check never looked at `own`. **Stricter:** a
  project that shadows a family word now fails its own conformance test.

### Added

- **`_LockedConnection.transaction()`**, a context manager holding the lock
  for a block of statements and committing once, rolling back if the block
  raises. It is what `refresh_names` uses now; it exists for the caller
  that needs to write more than a handful of rows at once. It deliberately
  does *not* reduce commits in `refresh_names`, which never had more than
  one — sqlite3 was already holding the statements in a single implicit
  transaction, and an earlier claim that it did was wrong.

- **`_WRITER_ARITY`** in `devchecks`, the table the config-save check reads.
  A project whose own writer over the settings store is not in it falls back
  to arity 1, the shape they share.

- **`devchecks.own_namespaces` removed.** It was `frozenset(packages)` with
  no caller anywhere in the family -- no import in any of the ten siblings
  under any spelling, nothing in their git history, and its body never
  measured in this project's own coverage run. It had been out of
  `devchecks.__all__` since 0.2.0, so nothing could break by losing it.
  Nothing replaces it: `foreign_imports` takes `own` as any `Iterable[str]`
  and the family passes hand-written tuples, which is the direct form.

- **Twelve tests**, 170 to 182. The two gaps that mattered:
  `keys.legend_from_bindings` was unreached by the suite entirely and is
  the API that keeps a tool's legend and its `BINDINGS` from drifting into
  two lists; and `conformance.check_terms` had no test at all. Coverage
  94% to 96%, with `keys.py` at 100%.

- **`devchecks.release_parts_drift()` and `release_parts_invariants()`**,
  the check that every project's copy of the version gate still matches the
  library's. Each project carries its own copy on purpose — a gate must not
  import the library it is checking — and nothing was checking that the
  copies stayed identical. A drift lands in *one* tool, so the symptom was
  "one browser is broken with this library and the other nine work", which
  is a support ticket rather than a red build. The check normalises away the
  two spellings that are not drift, compares the rest against the
  **installed** library, and reports a diff rather than a verdict. The
  invariants are held against one file at a time rather than as a
  comparison, so the guard cannot be disarmed by editing the library's own
  copy and propagating the edit — and vinsynlib's suite runs them against
  its own copy for the same reason.

  No consumer calls this yet. Adopting it is one small change each, and
  `TODO.md` §3 records the order and the shape.

### Fixed

- **`midi.list_ports` no longer carries a branch that cannot run.**
  `except MidiUnavailable: raise` sat inside a `try` whose only source of
  `MidiUnavailable` was outside it — `_rtmidi()` runs before the `try` —
  and coverage confirmed it never fired. The docstring now says why there
  is no such branch, so the next reader does not have to work it out, and
  the `ImportError` arm of `_rtmidi` — the path a headless box or a
  container actually takes — has a test.

- **`favorites.data_dir`'s docstring argued against its own code.** Three
  paragraphs explain why Windows data goes under `%LOCALAPPDATA%` and not
  the roaming `%APPDATA%`, then the code falls back to roaming when
  `LOCALAPPDATA` is absent. The fallback is right — the profile that would
  corrupt a roaming database is the profile that sets `LOCALAPPDATA`, so an
  account without it is not on a roaming one — and the docstring now says
  that instead of the opposite.

- **`favorites`' `set_rating`/`set_tags`/`set_note` now say what they
  do.** They route through `add`, so annotating a slot nobody has
  favourited makes it one. That is a decision another project tests
  (`kwsed`'s `test_setting_on_something_not_favourited_creates_it`), not a
  side effect, and it is now written down in both places rather than left
  for someone to discover.

## [0.2.0] — 2026-10-09

First version on PyPI. Published from the `publish` workflow by trusted
publishing, with `v0.2.0` tagged and a GitHub Release.

- **`settings` refuses to touch a file that is not its own.** Nine tools
  default to the same relative `config.toml`, so two meet in one
  directory; the second now reads nothing from and writes nothing to a
  file whose header names another tool, refuses a file holding tables or
  lists, and writes through a temporary plus `os.replace` instead of
  truncating in place.
- **`midi` turns a missing backend into `MidiUnavailable`**, the one thing
  a caller has to catch, and deletes whichever client was built before the
  error leaves — rtmidi leaks its backend handle otherwise.
- **`open_remembered_or_swept` sweeps when the remembered port is gone**,
  and says so, rather than stopping to ask the user to type `--scan`; the
  fallback can name its reason through `on_fallback(port, error)`.
- **The version is single-sourced** from `vinsynlib.__version__`, and
  `is_compatible_version` tolerates a pre-release or build suffix and
  refuses a non-version rather than guessing at one.
- **`spec` declares the `hardware` subcommand as needing a unit**, which
  it does.

## [0.1.0] — 2026-10-06

The shared base of nine sibling browsers, assembled from nine copies of
the same modules that had drifted apart: the settings cache, the favourites
database, the keymap and legend, the parser, the port listing, the error
format, and the command-line conventions.
