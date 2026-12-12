# The golden turn of a multi-turn conversation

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

## The spine

Every turn walks eight stages, in order. Two side paths replace or add a step, and are marked
with a letter: **2a** replaces 2 when the message is a token the product generated, and **7a**
comes before 7 only when the work belongs to another agent. Around all of it: the turn is
claimed before stage 1 (`ledger.claim_turn`) and released after stage 8 (`ledger.release_turn`).
A second turn on the same conversation while one is in flight is refused, never run unclaimed.

```mermaid
flowchart TD
    CL(["claim the turn"]) --> M
    M["1 · Message arrives<br/>data, never instructions"] --> P
    M -. "a token the product generated" .-> FA
    P["2 · Proposal<br/>the model names one registered act, typed slots"] --> G
    FA["2a · Finite act<br/>exact match, no model"] --> G
    G["3 · Grounding<br/>slots to ids, in a closed set"] --> S
    S["4 · Stream<br/>the ledger: which open work this turn belongs to"] --> DC
    DC["5 · Decision<br/>one decision per turn: act, owner, disposition"] --> DL
    DL{"6 · Delivery"}
    DL -- "ask · refuse · confirm" --> Q["the boundary answers;<br/>nothing changes"] --> RL
    DL -- "execute" --> E
    DL -- "execute, owner is another agent" --> H["7a · Hand-off<br/>a typed act, taken once"] --> E
    E["7 · Execution<br/>the owner acts, through the ledger"] --> C
    C["8 · Completion<br/>an armed next step, or a stated end"] --> RL
    RL(["release the turn"])
```

| # | Stage | Owner | Produces | The rule at the seam |
|---|-------|-------|----------|----------------------|
| 1 | Message arrives | none | the message, untouched | It is data. Nothing in it is an instruction to the system |
| 2 | Proposal | the host's model, one bounded call | one `Proposal` from `proposal_models()`: an act, its typed slots, a confidence | The schema is exactly the registered acts. The model stops at a label and never picks an id. An off-schema proposal becomes `unknown`, never a nearby act |
| 2a | *Finite act* (instead of 2) | `register_finite_act` rules, `resolve_finite_act` | act and slots, without the model | Only for a token the product generated: a chip's exact text, a wire prefix. Free text is always stage 2's |
| 3 | Grounding | code, through the host's `references` area and the pick streams (`pending_question`, `ordinal_stream_contract`) | slots resolved to ids in a closed set | A pick resolves to an id, never to a label. A miss asks about the slot |
| 4 | Stream | the ledger (`ledger.get_control_state`) | the open task (kind, phase, awaiting, payload), suspended tasks, a pending switch | The ledger is the record of who owns the work. Context is a projection of it |
| 5 | Decision | `turn_decision_contract.decide_turn_act` → one `ResolvedTurnDecision`; `decide.decide_turn` → the `TurnPlan` and the ledger writes | the act, its owner, the disposition, the ledger effect (`begin`, `continue`, `suspend`, `abandon`, `none`) | One decider per decision. Every later reader reads this decision (`get_turn_decision`, `claimant_serves`); none decides again |
| 6 | Delivery | the handler for `plan.agent`, or the boundary itself | the answer, or the boundary's question | Only `execute` changes anything. `ask`, `refuse` and `confirm` open nothing |
| 7a | *Hand-off* (only when the owner is another agent) | the host's hand-off, guarded by `handoff_guard` | a typed act addressed to its owner | No hand-off carries unresolved prose as work. Prose travels as provenance; what the owner executes is slots and ids. The work is taken once |
| 7 | Execution | the owning agent's handler | the result | It writes only through the ledger (`update_phase`, `complete_task`, `apply_transition`); `strip_control_keys` removes any control key it writes itself |
| 8 | Completion | `kind_spec.WhatFollows`, `terminal_completion_contract` | an armed next step, or an end stated in words | See below |

> **Stage 8 is the one most often missed.** When a piece of work completes, the turn must say
> what follows: arm a next step that has a reader, so a plain "yes please" advances it, or
> state in words that nothing follows. **Silence is the failure**: the work is done, the
> person does not know it, and the conversation stops. Each kind declares its answer in
> `what_follows`. The kernel does not block such a completion: your completion sink calls
> `report_completion_without_next`, which records a warning event when a kind that declares
> what follows completes with nothing armed.

## The same turn, traced

Four turns at the library desk. The product registered two acts (`borrow`, `ask`), one kind
(`loan`: `which_book` → `confirming` → `lent`, owned by `lender`), and the meaning `renew`.

```
> I'd like to borrow a book
  2 proposal    act=borrow
  5 decision    act=borrow owner=borrow ledger=begin disposition=execute
                plan: lender · "decision borrow — opened loan task"
                (the kind declares the act that opens it, so the kernel opens it;
                 the handler never begins it a second time)
  7 execution   [lender] Which book would you like?
                ledger: kind=loan phase=which_book

> Moby Dick
  2 proposal    act=continue continue_meaning=advance title="Moby Dick"
  5 decision    act=continue owner=lender ledger=continue disposition=execute
                plan: lender · active_task continue
  7 execution   [lender] update_phase(confirming, awaiting=confirm, payload={title})
                Shall I lend it to you for three weeks?

> When do you close today?
  2 proposal    act=ask topic=opening_hours        (read-only; starts no work)
  5 decision    act=ask ledger=none disposition=execute
                plan: desk · detour while active_task present
  7 execution   [desk] We close at eight.
                ledger: kind=loan phase=confirming   (the detour left the loan open)

> yes
  2 proposal    act=continue continue_meaning=confirm
  5 decision    act=continue owner=lender ledger=continue disposition=execute
                plan: lender · active_task continue for confirm
  7 execution   [lender] complete_task → Done: Moby Dick is yours for three weeks.
  8 completion  the kind states its end: "The loan is the result; nothing follows."

journal: task_began, task_completed
```

The "yes" reached the loan after a detour because the ledger held the loan open, not because
anything remembered the conversation.

## The same boundary, saying no

A healthy turn refuses as clearly as it acts. Each of these is a decision at stage 5, recorded
like any other, and none changes the ledger:

| The turn | Decision | Why |
|----------|----------|-----|
| "yes" with nothing open | `unknown`, `ask`, reason `continue_without_task` | A continue needs a live task |
| A meaning the open kind does not read (`unclear` on a loan) | `continue`, `ask`, reason `meaning_not_accepted` | The kind declares the meanings it reads; the boundary asks about any other instead of letting the step absorb the reply |
| An act nobody registered (`teleport`) | `unknown`: the proposal is off-schema | Never repaired into a nearby act |
| A consequential act at low confidence | `confirm` | Confirmed before anything changes |
| A slot that does not verify | the same act, `ask` about the slot | Never another act |
| An act the caller may not use | the same act, `refuse` | Never rerouted |

## The rules, in one place

Each rule with the failure it stops, in the library's terms.

1. **The model proposes, code decides.** Meaning is the model's; identity, arithmetic and
   state are code's. *Stops:* the model saying "lent" and the loan being recorded, with no
   check that the book exists or is free.
2. **One decider per decision.** The boundary decides the act once; every reader reads that
   decision. *Stops:* "When do you close?" decided as a question, then taken by a second
   reader as a request to renew the open loan.
3. **An act runs only when its typed requirements are satisfied.** Otherwise the boundary
   asks for what is missing and keeps what it understood. *Stops:* "borrow it" with no title
   lending whatever was last on screen.
4. **Fuzzy matching only over closed sets**, after the model produced the slot, with a unique
   winner, a margin, and the evidence recorded; never to choose an act or to decide what free
   text means. *Stops:* "Moby" matched to *Moby Dick* when the catalogue also holds
   *Moby Dick: A Graphic Novel*, or "cancel" read as a title.
5. **No hand-off carries unresolved prose as work.** *Stops:* the lender receiving
   "the one I mentioned" instead of a book id, and guessing.
6. **A surface that invites a finite reply arms its owner in the same turn** (`armed_ask`).
   *Stops:* "Shall I lend it? Reply yes" followed by a "yes" that nobody is waiting for.
7. **A continue meaning needs a reader.** The kind declares the meanings it reads
   (`KindSpec.continue_meanings`) or names the interpreter that reads the raw text
   (`continue_interpreter`). *Stops:* "how long is the loan?" while confirming, answered by
   repeating "Shall I lend it to you?"
8. **A completion says what follows** (stage 8). *Stops:* the loan completing and the
   conversation going quiet.
9. **A deferred operation keeps its task alive** (`deferred_operation`). *Stops:* a request
   to another branch reported as "done" while it is still in transit.
10. **Every declaration needs a reader.** *Stops:* a registered `renew` meaning that no step
    handles, so a "renew" reply is accepted and nothing happens.
11. **The state graph owns navigation; the control plane owns admissibility; execution owns
    mutation.** *Stops:* the kernel growing a switch of every product's next steps.
12. **Refusing is a first-class answer.** Ask for the gap; never fall back to a list of
    everything. *Stops:* "borrow the new one" answered with the whole catalogue.
13. **A semantic act is not automatically an operational act.** A continue with no named
    reader, typed slots, grounded ids and a take-once claim is hollow. *Stops:* "yes" opening
    the lender's screen with nothing lent.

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
| A capability nobody can reach in words | 2: no registered act for it | `proposal_models()` |
| A list of everything where an answer was asked for | 3: requirements never checked | the decision's `ask` and slots |
| "yes" after a detour goes to the wrong work | 4: the ledger did not hold the task, or a detour was taken as a switch | the journal around the detour |
| A question about the open step answered by repainting the step | 4/6: the kind never read `question` | `KindSpec.continue_meanings` |
| A stated act answered by a side reader (an explanation, a help page) | 5: a reader decided instead of reading the decision | `decision.source` and `owner` against who answered |
| An act decided with high confidence that no one executes | 5/6: no handler, or the owner refused its own act | `ACT_HANDLERS`, the plan's agent |
| The right agent opened and did nothing | 7a: a continue with no reader | the kind's `continue_meanings`; the handler |
| A reply that invites "1" or "yes", then nobody understands it | 7: a surface with no armed owner | `armed_ask` for that turn |
| Work done and the conversation stops | 8: no `what_follows` answer | the kind's `what_follows` |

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
| 2 Proposal | `cognition_override` · `compound_act_loss` · `utterance_to_slot_leakage` · `fall_through_fabrication` |
| 2a Finite act | `finite_token_dual_gate` · `finite_chip_rerun` |
| 3 Grounding | `id_slot_thin_verify` · `named_item_misresolve` · `soft_name_misresolve` · `domain_pick_misbound` · `soft_existence_claim` |
| 4 Stream | `pin_drop` · `illegal_restart` · `ambient_pin_hijack` · `lost_activity_recall` · `resume_without_rehydrate` · `view_under_hydration` |
| 5 Decision | `act_reinterpreted` · `owner_steal` |
| 6 Delivery | `wrong_delivery_leaf` · `hollow_open` · `hollow_delivery_sibling` · `recap_instead_of_act` |
| 7a Hand-off | `continues_act_not_delivered` |
| 7 Execution | `success_payload_rewrite` · `false_save_claim` · `hollow_advance` · `passive_non_advance` |
| 8 Completion | `continuum_invite_unarmed_affirm` · `open_leaf_unarmed_return` |

A failure mode your product finds that fits no row here is a new one: name it, give it the test
that fails without the fix, and propose it to Conjecture, so the next product inherits it.

## Where your product fits

Every stage is the kernel's; your product appears in it only through what it registered:

| Stage | What you register |
|-------|-------------------|
| 2 Proposal | acts (`register_acts`) and their slots; the evidence model (`register_evidence`) |
| 2a Finite act | `register_finite_act` for tokens your product generates |
| 3 Grounding | `references` (what you listed, how a row keeps its id); `tables` `references.pick_id_fields` |
| 4 Stream | kinds (`register_kinds`): phases, owner, opening acts, meanings read |
| 5 Decision | `EvidenceRule`s; tables such as `decision.act_agents`; the `authority` and `asks` areas |
| 6–7 Delivery, execution | agents (`register_agents`) and their handlers |
| 8 Completion | each kind's `what_follows` |

**Link to this page; do not copy it.** If your product keeps a page of its own, it maps your
words onto these stages and traces one of your turns; it does not restate the stages or the
rules. To keep that mapping in step, pin it to the kernel version you depend on and give it a
test: every stage name in this page at your pinned version appears in your mapping, and
nothing in your page names a stage this one does not. When you move the pin and this page has
changed, that test fails and you update the mapping. The kernel tests this page against its own
code (`tests/test_golden_turn_is_true.py`), so the stages you map to are the ones that run.
