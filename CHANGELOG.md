# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/) (pre-1.0: a minor version may change the contract).

## 0.2.1 — 2026-12-12

Documentation only: no change to the kernel, its contract or the host interface.

### Added

- **The golden turn** (`docs/multi-turn-golden-turn.md`): one correct turn traced end to end on the
  library desk, the owner of each stage in the kernel, the rules at each seam, the refusals a
  healthy boundary gives, what a healthy turn records, and a symptom-to-stage table. It
  replaces the golden-turn pages removed when the SDK restarted from the working kernel, and
  is written against the host interface instead of a single product. A test
  (`tests/test_golden_turn_is_true.py`) keeps the modules and refusals it names true.
- **README**: where the kernel sits beside LangGraph, agent SDKs and Temporal; why
  understanding a message is not controlling the work; a table of what the kernel enforces
  and what it leaves to the host; mermaid diagrams of the plane and of one turn.

## 0.2.0 — 2026-12-12

### Added

- **Integration examples** (`examples/integrations/`): one host loop for the library desk and
  three ways to run its agent — plain Python, a model's tool loop (the model proposes through
  a tool built from `proposal_models()`; the client in CI is scripted and needs no key), and a
  LangGraph specialist whose checkpoint is keyed by the conversation id. In each, the agent
  returns a reply and a transition and the host is the only ledger writer. CI runs all three.
- **Operations playbook** (`docs/operations-playbook.md`): ten failure shapes (a wedged thread,
  ping-pong, an owner that outlives its work, a false completion, an absorbed continue, a
  borrowed agreement, a stale revision, a repeating detour, ledger/journal drift, a refused
  start-up), each with what to read and where the fix belongs, in the kernel's own terms.

### Changed

- The `detour_repeat_blocked` hint says "your current task", not the original product's
  "your current workflow".
- `pre_decide_owner_contract.recommendation_setup_free_text_gate_note` is removed: it explained
  one of the original product's own decisions and now lives in that product.
- Comments and docstrings describe the kernel in its own terms: the original product's kinds,
  agents, screens, incident transcripts and timestamps are gone from them. Code is unchanged
  (each module's syntax tree, docstrings aside, equals the previous one).

- **Acts are the host's (host interface 2.1).** The kernel ships nine acts every conversation
  has and seven continue meanings; a host registers its own acts (`ActSpec`, `register_acts`),
  slots, continue meanings, evidence model and evidence rules. Kernel rules read an act's
  declared facts and role, never its name. `TurnProposal` is gone: `proposal_models()` returns
  the live schema. `host.check()` fails start-up when a table or a kind names an act or a
  meaning nobody registered. The original product's 17 acts and their slot values left the
  kernel.
- **Pick lists are the host's (host interface 2.2).** The host registers its list families
  (`references.pick_id_fields`) and may supply `references.shape_candidate` and
  `references.row_label`; the typed-pick and `select <noun>:` grammars are built from the
  registered nouns. The original product's row shapes and scorecard label left the kernel.
- **The kernel declares only the tables it reads.** Eleven tables no kernel rule read are gone
  (`delivery.owner_priority`, `delivery.pre_decide_detour_ids`, `delivery.detour_order`,
  `pins.kinds_yield_to_concept_packaging`,
  `pins.owners_yield_to_concept_packaging`, `pins.known_pending_purposes`,
  `pins.pin_bound_read_kinds`, `pre_decide.ambient_pin_context_keys`,
  `pre_decide.foreign_dispatches`, `pre_decide.foreign_families`,
  `pins.sole_continue_kinds_suppress_surface_read`). A host that registered rows
  for them keeps those rows in its own code; registering them now is refused as undeclared.
- **Kinds of work, their phases and their pins are the host's.** `task_pin_contract` and
  `multi_turn_stream_contract` keep only the generic reading of the active task
  (`active_task_kind`, `is_sole_continue_kind`, `payload_dict`, the exclusive-owner table,
  `sole_continue_blocks_greenfield_start`, `sole_continue_blocks_entity_resolve`, ...). The
  original product's kind ids, pick purposes, per-kind phase tables and cost, project,
  scorecard and concept-thread helpers left the kernel, with the tables only they read
  (`pins.cost_out_phases`, `pins.project_workspace_phases`, `pins.concept_thread_phases`,
  `pins.kind_to_pending_purpose`, `pins.foreign_capability_start_read_kinds`,
  `pins.foreign_library_surface_read_kinds`, `pins.read_kind_to_ledger_kind`). A kind's phases
  are its `KindSpec.phases`. The keys that pin a task to an entity are the host's
  `pins.entity_pin_keys` table (a sequence), read by `ledger_entity_pins`; with none registered
  no task is pinned. `assert_owner_begin_pin_demotion_table` no longer checks named kinds.
- **`KindSpec` carries only what the kernel reads.** Each field no kernel rule read was decided
  on its own:
  - `version` is removed: it versioned nothing, and a host that versions its kinds keeps that
    in its own code.
  - `gates` and `GateSpec` are removed: the kernel type-checked them and read nothing. Gates are
    product steps, and a host that has them keeps its own gate table (the original product's
    copy in its kind specs had drifted from the table it actually read).
  - `required_projection` and `pending_ref_type` are removed: nothing read them.
    `pending_ref_prefix`, which the kernel reads, stays.
  - `terminal_phases` is removed: reaching a phase does not by itself end a task (a task can
    sit in a phase that may end it while it waits for the person), so the kernel does not
    complete on phase. A host completes a task explicitly, with a completion reason.
  - `exclusive_owner` is removed: the kernel reads the `pins.kind_to_exclusive_owner` table,
    and two sources for one fact had disagreed.
- **`words.kind_phrase(kind, payload)`** replaces `kind_phrase(kind, *, work_system_name)`. The
  kernel passes the task's payload and the host decides which of its keys names the subject;
  the kernel no longer reads a product payload key.
- **The control payload's rules are the host's.** `sanitize_control_payload` is a generic
  algorithm: drop forbidden keys, keep allowed ones (when strict), keep `gates` flat, and meet a
  size cap by dropping the largest values not kept on trim. The host declares every rule in
  tables: `payload.forbidden_keys`, `payload.allowed_keys`, `payload.kind_keys`,
  `payload.kind_may_carry`, `payload.kind_max_bytes` (default 4,096 bytes),
  `payload.keep_on_trim`, and `payload.kind_trim` (`module:function` for a kind that trims
  itself). With nothing registered a strict sanitize keeps no keys. The original product's key
  lists, drafting allowances and engagement-pack trimming left the kernel; their constants
  (`ALLOWED_CONTROL_PAYLOAD_KEYS`, `DRAFTING_CONTROL_PAYLOAD_KEYS`, ...) are gone. The
  reference host declares its loan's `title`, which the kernel had always stripped.
- **Referential binding is the host's (`work.bind_reference`).** A short reply that refers to
  the host's open artifact ("use it", "that one") is bound by the host, asked at the same place
  in `decide_turn`'s order as before; with nothing registered the step is skipped.
  `referential_turn` left the kernel with the original product's draft-artifact binding.
- **Identity pins are the host's.** `workflow_identity_pin_present` reads `pins.identity_keys`
  and `pins.identity_nested_keys`; with nothing registered no pin is present. The keys that ride
  on a draft open for authority only are the kernel's five (`live_query`, `open_query`,
  `task_intent`, `read_kind`, `route_intent`) plus the host's `pins.draft_open_transport_keys`.
  The open-authority failure-class inventory (`pins.open_authority_failure_classes`,
  `assert_open_authority_classes_registered`, `crawl_drafting_open_sinks_sealed`) named the
  original product's purity classes and source files; it left the kernel.
- **The draft stream's words are the host's.** `decide_turn`'s drafting step writes every
  kind, agent, mode and reason from the registered draft stream (`draft_stream()`), and the
  keys a draft records from `draft.payload_keys` (`topic`, `seed_kind`); with no key declared
  the role is not written. `DRAFTING_KIND` and `WORKFLOW_BUILD_KIND` are gone from
  `task_pin_contract` and `contract`; the ledger's seed-bearing kinds are the draft and its
  successor.
- **More host tables, fewer product words.** `pre_decide_owner_contract` names only
  `OWNER_DEFAULT`; a kind's owner comes from `pre_decide.kind_owners` /
  `pre_decide.kind_prefix_owners`, the committer's gates from `pre_decide.committer_agents` and
  `pre_decide.committer_gate_phases`, and the ambient keys a sticky owner drops from
  `pre_decide.ambient_identity_keys` and `pre_decide.committer_ambient_caches`. Also
  `session.awaiting_labels`, `invitation.armed_surface_accepts`, `ledger.host_control_keys`
  (live in `LEDGER_CONTROL_KEYS` and `LEDGER_MUTABLE_PROJECTION_KEYS`),
  `claimed.fat_leaf_awaiting`, `completion.result_done_keys`, `plane.read_only_dispatches` and
  `grammar.confirm_awaiting_gates`.
- **`authority.may_continue`.** The host may demote a continue the kernel would take (a route to
  another product surface, an identifier naming other work at an open gate); the original
  product's rule (`active_task_continue_contract`) left the kernel.
- **Left the kernel:** the original product's gate-reply grammar (structure chips, the
  post-commit binary, never-a-title tokens) from `finite_confirm_grammar`, which keeps the
  generic confirm / decline / save grammar; `saved_work_from_ledger` and `SAVED_WORK_KIND`;
  the product owner ids; an incident name.
- **Completion reasons are the kernel's plus the host's.** The kernel declares `complete`,
  `abandon`, `failed`, `expired`, `superseded` and `satisfied`; a host declares its product
  outcomes in the `ledger.completion_reasons` table. `COMPLETION_REASON_EVENTS` is a live view
  of both, and a host row cannot rename a kernel reason.
- The kernel's comments state rationale only; the original product's incident ids, internal
  labels and file paths are gone.
- **Licence: Apache License 2.0** (was MIT), for its explicit patent grant and trademark terms.
  Releases up to and including 0.1.0 remain available under the MIT License.
- The SDK is developed in this repository. It was previously exported from the Bot0 monorepo;
  the kernel is refreshed to Bot0's state of 2026-12-09 (decision boundary, ledger, dispatch
  phases, terminal completion).

### Added

- **Adopter guide** (`docs/adopter-guide.md`): the concepts a host registers, why, what happens
  if it does not, and recipes (add an act, a kind with its agent, a pick-list family) that CI
  runs against the reference host.
- **Host registration reference** (`docs/host-reference.md`), generated from the code by
  `scripts/generate_host_reference.py`. A test fails when it is stale or when a registration
  call, spec field, table or host member has no description.
- `tables.declare(name, shape, doc)` takes a one-line description of a row, required;
  `tables.declared()` lists every table with its shape, description and declaring module.
- The reference host keeps its registrations as data (`ACTS`, `MEANINGS`, `AGENTS`, `KINDS`,
  `TABLES`) registered once by `register()`.
- A reference host (`examples/library_desk`): a library help desk with nothing in common with
  the product the kernel came from. CI runs its turn loop on PostgreSQL and its vocabulary
  probe on every change. The storage the kernel needs is stated as a schema.
- A new README: what the kernel does, how a host registers, the turn loop, and the measured
  limits of the vocabulary.
- Continuous integration on Python 3.11 and 3.12, a package build-and-install check, and
  protected `main`.
- `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, issue templates and `NOTICE`.

### Fixed

- A host can register a table before importing the kernel module that declares it.

- A kind opened by an act is opened under the kind's declared owner, and that owner answers the
  turn. It was always opened under the front door.
- The test suite runs from a clean checkout (the repository root is on the test path, so the
  example host loop imports).

## 0.1.0

First public release, under the MIT License.
