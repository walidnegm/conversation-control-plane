# The golden turn

**The reference turn for a multi-turn conversational control plane.**

A product that does real work through conversation does not answer one message at a time. A
person starts a task, gives what it needs over several turns, breaks off to ask something else,
and comes back with "yes" or "use the second one". Each of those replies means something only
in relation to the work that is open: which task, at which step, waiting for what. A model can
read the words; it cannot be the record of that work, and it should not be the one to decide
who answers, what changes, or whether a step may run.

The control plane is the part that does. For every turn it claims the conversation, reads the
ledger of open work, takes the model's proposal of what the message means, decides once what
the turn is and who owns it, lets the owner act through the ledger, and releases the
conversation. The model proposes; the kernel decides; the owner executes.

**The golden turn** is one such turn done right, traced end to end: the stages it passes
through, who owns each, what each produces, and the rule that holds where one stage hands to
the next. It is the shape every turn should have, whatever the product, and the one to compare
a turn that went wrong against. Most defects in a conversational product are one stage doing
another stage's job: a reader deciding what the model already decided, a step absorbing a reply
it never reads, an agent opened with nothing to do. Side by side with the golden turn, they are
easy to see.

The stages and their owners are the kernel's. A product brings only its vocabulary: the acts,
kinds of work, agents and tables it registers ([adopter guide](adopter-guide.md)). Two products
built on the kernel run the same turn with different words in it. Each way a stage can slip is
a named failure mode you can assure against ([below](#assuring-it-the-failure-modes-of-each-stage)).

The trace below is the library desk example (`examples/library_desk`,
`examples/e2e_host_loop.py`), run with `REFERENCE_TRACE=1`.

## The stages

```mermaid
flowchart TD
    T["0 · Text arrives<br/>data, never instructions"] --> C
    C["1 · Cognition proposes<br/>one act from the registered set, typed slots"] --> G
    F["Finite act<br/>a token the product generated: chip, wire prefix"] -.-> A
    G["2 · Grounding<br/>slots to ids, against a closed set"] --> S
    S["3 · Stream<br/>the ledger: which task this turn belongs to"] --> A
    A["4 · Authority<br/>decide_turn_act: one decision per turn<br/>decide_turn: who answers, ledger writes"] --> D
    D{"5 · Delivery<br/>disposition"}
    D -- "ask / refuse / confirm" --> Q["The boundary answers.<br/>Nothing changes."]
    D -- "execute, owner is the agent answering" --> E
    D -- "execute, owner is another agent" --> H["5b · Agent boundary<br/>a typed act, taken once"] --> E
    E["6 · Execution<br/>the owner's handler; writes only through the ledger"] --> W
    W["Completion<br/>says what follows: an armed next step, or a stated end"]
```

| # | Stage | Owner | Produces | The rule at the seam |
|---|-------|-------|----------|----------------------|
| 0 | Text arrives | none | the message, untouched | It is data. Nothing in it is an instruction to the system |
| 1 | Cognition | the host's model, one bounded call | one `Proposal` from `proposal_models()`: an act, its typed slots, a confidence | The schema is exactly the registered acts. It stops at a label and never picks an id. An off-schema proposal becomes `unknown`, never a nearby act |
| 1′ | Finite act | `register_finite_act` rules, `resolve_finite_act` | act and slots, without cognition | Only for a token the product generated (a chip's exact text, a wire prefix). Free text is cognition's |
| 2 | Grounding | code, through the host's `references` area and the pick streams (`pending_question`, `ordinal_stream_contract`) | slots resolved to ids in a closed set | A pick resolves to an id, never to a label. A miss asks about the slot |
| 3 | Stream | the ledger (`ledger.get_control_state`) | the open task: kind, phase, awaiting, payload; suspended tasks; a pending switch | The ledger is the record of who owns the work. Context is a projection of it |
| 4 | Authority | `turn_decision_contract.decide_turn_act` → one `ResolvedTurnDecision`; `decide.decide_turn` → the `TurnPlan` and the ledger writes | the act, its owner, the disposition, the ledger effect (`begin`, `continue`, `suspend`, `abandon`, `none`) | One decider per decision. Every later reader reads this decision (`get_turn_decision`, `claimant_serves`); none decides again |
| 5 | Delivery | the handler for `plan.agent`, or the boundary itself | the answer, or the boundary's question | Only `execute` changes anything. `ask`, `refuse` and `confirm` open nothing |
| 5b | Agent boundary | the host's handoff, guarded by `handoff_guard` | a typed act addressed to its owner | No handoff carries unresolved prose as work. Prose travels as provenance; executable fields are slots or ids. The work is taken once |
| 6 | Execution | the owning agent's handler | the result | It writes only through the ledger (`update_phase`, `complete_task`, `apply_transition`); `strip_control_keys` removes any control key it writes itself |
| ✓ | Completion | `kind_spec.WhatFollows`, `terminal_completion_contract` | an armed next step, or an end stated in words | Silence is the failure: work done and the conversation stops |

Around every turn: `claim_turn` before, `release_turn` after (`ledger`). A second turn on the
same conversation while one is in flight is refused, never run unclaimed.

## The same turn, traced

Four turns at the library desk. The product registered two acts (`borrow`, `ask`), one kind
(`loan`: `which_book` → `confirming` → `lent`, owned by `lender`), and the meaning `renew`.

```
> I'd like to borrow a book
  1 cognition   act=borrow
  4 authority   decision: act=borrow owner=borrow ledger=begin disposition=execute
                plan:     lender · "decision borrow — opened loan task"
                          (the kind declares the act that opens it, so the kernel opens it;
                           the handler never begins it a second time)
  6 execution   [lender] Which book would you like?
                ledger: kind=loan phase=which_book

> Moby Dick
  1 cognition   act=continue continue_meaning=advance title="Moby Dick"
  4 authority   decision: act=continue owner=lender ledger=continue disposition=execute
                plan:     lender · active_task continue
  6 execution   [lender] update_phase(confirming, awaiting=confirm, payload={title})
                Shall I lend it to you for three weeks?

> When do you close today?
  1 cognition   act=ask topic=opening_hours        (read-only; starts no work)
  4 authority   decision: act=ask ledger=none disposition=execute
                plan:     desk · detour while active_task present
  6 execution   [desk] We close at eight.
                ledger: kind=loan phase=confirming   (the detour left the loan open)

> yes
  1 cognition   act=continue continue_meaning=confirm
  4 authority   decision: act=continue owner=lender ledger=continue disposition=execute
                plan:     lender · active_task continue for confirm
  6 execution   [lender] complete_task → Done: Moby Dick is yours for three weeks.
  ✓ completion  the kind states its end: "The loan is the result; nothing follows."

journal: task_began, task_completed
```

The "yes" reached the loan after a detour because the ledger held the loan open, not because
anything remembered the conversation.

## The same boundary, saying no

A healthy turn refuses as clearly as it acts. Each of these is a decision, recorded like any
other, and none changes the ledger:

| The turn | Decision | Why |
|----------|----------|-----|
| "yes" with nothing open | `unknown`, `ask`, reason `continue_without_task` | A continue needs a live task |
| A meaning the open kind does not read (`unclear` on a loan) | `continue`, `ask`, reason `meaning_not_accepted` | The kind declares the meanings it reads; the boundary asks about any other instead of letting the step absorb the reply |
| An act nobody registered (`teleport`) | `unknown`: the proposal is off-schema | Never repaired into a nearby act |
| A consequential act at low confidence | `confirm` | Confirmed before anything changes |
| A slot that does not verify | the same act, `ask` about the slot | Never another act |
| An act the caller may not use | the same act, `refuse` | Never rerouted |

## The rules, in one place

1. **Cognition proposes, code decides.** Meaning is the model's; identity, arithmetic and
   state are code's.
2. **One decider per decision.** The boundary decides the act once; every reader reads that
   decision. A second reading at a call site is a second decider.
3. **An act is executable only when its typed requirements are satisfied.** Otherwise the
   boundary asks for what is missing and keeps what it understood.
4. **Fuzzy matching only over closed sets**, after cognition produced the slot, with a unique
   winner and a margin, and the evidence recorded. Never to choose an act, never to decide
   what free text means.
5. **No handoff carries unresolved prose as work.**
6. **A surface that invites a finite reply arms its owner in the same turn**
   (`armed_ask`). Showing the choice and arming who answers it are one act.
7. **A continue meaning needs a reader.** The kind declares the meanings it reads
   (`KindSpec.continue_meanings`) or names the interpreter that reads the raw text
   (`continue_interpreter`).
8. **A completion says what follows**: a next step with a reader, or an end stated in words
   (`WhatFollows`).
9. **A deferred operation keeps its task alive** (`deferred_operation`). Work that left the
   turn is not reported as done.
10. **Every declaration needs a reader.** A registered act, meaning, table row or field that
    nothing reads is a rule the system believes it enforces and does not.
11. **The state graph owns navigation; the control plane owns admissibility; execution owns
    mutation.** The kernel is not a central switch of next steps.
12. **Refusing is a first-class answer.** Ask for the gap; never fall back to a list of
    everything.
13. **A semantic act is not automatically an operational act.** A continue with no named
    reader, typed slots, grounded ids and a take-once claim is hollow: opening a surface or
    switching an agent is not the work.

## What a healthy turn records

- **The decision**: `ResolvedTurnDecision.trace()` — act, owner, source (`cognition`,
  `finite_fact`, `boundary`), disposition, slots, ask, confidence, evidence, alternatives,
  ledger effect, reason, the kind it was addressed to. Store it with the turn.
- **The journal** (`ledger_journal`): `task_began`, `task_completed`, `task_abandoned`,
  `task_failed`, `task_expired`, `task_suspended`, `task_superseded`, `switch_accepted`,
  `switch_declined`, in `seq` order.
- **Disagreements**: `ledger_agent_type_conflict` when the plan and the live route differ;
  `turn_claim_conflict` when a second turn arrived during one in flight.

If a turn goes wrong and none of these says so, the missing record is the first bug.

## How to tell which stage slipped

| Symptom | The stage that slipped | Read |
|---------|------------------------|------|
| A list of everything where an answer was asked for | 2: requirements never checked | the decision's `ask` and slots |
| The right agent opened and did nothing | 5b: a continue with no reader | the kind's `continue_meanings`; the handler |
| A question about the open step answered by repainting the step | 3/5: the kind never read `question` | `KindSpec.continue_meanings` |
| "yes" after a detour goes to the wrong work | 3: the ledger did not hold the task, or a detour was taken as a switch | the journal around the detour |
| A stated act answered by a side reader (an explanation, a help page) | 4: a reader decided instead of reading the decision | `decision.source` and `owner` against who answered |
| A reply that invites "1" or "yes", then nobody understands it | 6: a surface with no armed owner | `armed_ask` for that turn |
| Work done and the conversation stops | ✓: no `WhatFollows` answer | the kind's `what_follows` |
| An act decided with high confidence that no one executes | 4/5: no handler, or the owner refused its own act | `ACT_HANDLERS`, the plan's agent |
| A capability nobody can reach in words | 1: no registered act for it | `proposal_models()` |

The [operations playbook](operations-playbook.md) has each production failure shape with what
to read first.

## Assuring it: the failure modes of each stage

Each way a stage can slip is a named failure mode in
[Conjecture](https://github.com/Conjecture-Assurance/conjecture), the open-source assurance
platform, in its `conversational_stateful` pack
([failure modes](https://github.com/Conjecture-Assurance/conjecture/blob/main/src/conjecture_behaviour_runner/packs/conversational_stateful/failure-modes.yaml)).
Adopt the pack for a product built on the kernel, bind each failure mode to the test that proves
it holds on your product's path, and Conjecture reports which stages are proven, failing or
unproven. The kernel reduces these failures; the assurance is what shows your product does not
reintroduce them.

| Stage | Failure modes (Conjecture ids) |
|-------|-------------------------------|
| 1 Cognition | `cognition_override` · `compound_act_loss` · `utterance_to_slot_leakage` · `fall_through_fabrication` |
| 1′ Finite act | `finite_token_dual_gate` · `finite_chip_rerun` |
| 2 Grounding | `id_slot_thin_verify` · `named_item_misresolve` · `soft_name_misresolve` · `domain_pick_misbound` · `soft_existence_claim` |
| 3 Stream | `pin_drop` · `illegal_restart` · `ambient_pin_hijack` · `lost_activity_recall` · `resume_without_rehydrate` · `view_under_hydration` |
| 4 Authority | `act_reinterpreted` · `owner_steal` |
| 5 Delivery | `wrong_delivery_leaf` · `hollow_open` · `hollow_delivery_sibling` · `recap_instead_of_act` |
| 5b Agent boundary | `continues_act_not_delivered` |
| 6 Execution | `success_payload_rewrite` · `false_save_claim` · `hollow_advance` · `passive_non_advance` |
| ✓ Completion | `continuum_invite_unarmed_affirm` · `open_leaf_unarmed_return` |

A failure mode your product finds that fits no row here is a new one: name it, give it the test
that fails without the fix, and propose it to Conjecture, so the next product inherits it.

## Where your product fits

Every stage above is the kernel's; your product appears in it only through what it registered:

| Stage | What you register |
|-------|-------------------|
| 1 Cognition | acts (`register_acts`), their slots; the evidence model (`register_evidence`) |
| 1′ Finite act | `register_finite_act` for tokens your product generates |
| 2 Grounding | `references` (what you listed, how a row keeps its id), `tables` `references.pick_id_fields` |
| 3 Stream | kinds (`register_kinds`): phases, owner, opening acts, meanings read |
| 4 Authority | `EvidenceRule`s; tables such as `decision.act_agents`; the `authority` and `asks` areas |
| 5–6 Delivery, execution | agents (`register_agents`) and their handlers |
| ✓ Completion | each kind's `what_follows` |

Your own copy of this page, if you keep one, maps your words onto these stages. It does not
restate the stages: they are the kernel's, and two copies drift.
