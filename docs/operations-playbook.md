# Operations playbook: when a conversation goes wrong

For whoever is on call for a product built on the kernel. Each section is one shape of failure:
what the user sees, what to read to confirm it, and where the fix belongs. The names are the
kernel's (`ledger`, `ledger_journal`, `decide`, `failure_modes`, `handoff_guard`); your product's
own agents, kinds and words appear only where you registered them.

The kernel reduces these failures; it does not prove they cannot happen. When one happens, fix
it where the wrong decision was made: a registration, a transition, a handler. Do not fix it in
a prompt or with a list of the user's phrases. That hides it until the next wording.

## What to read first (five minutes)

1. **The ledger now.** `ledger.get_control_state(db, tenant_id, conversation_id)` returns:
   - `active_task`: kind, agent, phase, awaiting, payload;
   - `suspended_tasks`;
   - `pending_switch`;
   - `_control_revision`;
   - `_turn_claim`.
2. **The journal.** `ledger_journal.list_control_events(...)` lists events in `seq` order:
   - `task_began`;
   - `task_completed`, `task_abandoned`, `task_failed`, `task_expired`;
   - `task_suspended`, `task_superseded`;
   - `switch_accepted`, `switch_declined`.

   `latest_task_event` gives the last event for one task.
3. **The decision for the failing turn.** This is the `ResolvedTurnDecision` your host
   recorded. Check:
   - its act, owner, `ledger` and `disposition`;
   - `addressed_kind`, the task the decision was made for;
   - for a continue, the `continue_meaning` it read.

   Then check the plan `decide_turn` returned: its agent, mode and reason.
4. **Platform events.** These are what your `events` hook logged, such as
   `handoff_ping_pong_blocked` and `ledger_agent_type_conflict`.

Then match what you see against the shapes below. Most incidents are one of them.

## 1. The thread is wedged

**Symptom.** Every new message is refused as "a previous turn is still executing"
(`conversation_turn_in_flight`).

**Read.** `ledger.read_turn_claim(...)`: who holds the claim, when it was taken and when it was
last renewed.

| Cause | Fix |
|-------|-----|
| A worker died without `release_turn` | Nothing to do by hand. After `turn_claim_orphan_steal_seconds` (a staleness setting, 30 by default) without a renewal, the next `claim_turn` takes the orphaned claim over. Make sure the release is in a `finally` |
| A long turn (streaming, a slow tool) outlived the claim | Call `renew_turn_claim` while the turn works |
| The claim store itself failed | `claim_turn` raises `TurnClaimInfrastructureError`; this fails closed by design. Map it to `turn_claim_unavailable` and ask the user to retry. Never run the turn unclaimed. `fail_open_on_error=True` is for a deliberately degraded host only |

## 2. Two agents hand the user back and forth

**Symptom.** A → B → A with no progress. The answers are fluent and nothing advances.

**Read.** The handoff trace (`handoff_guard.read_handoff_trace(context)`) and the
`handoff_ping_pong_blocked` event.

| Cause | Fix |
|-------|-----|
| The router proposes a handoff on what is a continue of the open task | The open task's continue wins when its kind reads that meaning. Check the kind's `continue_meanings` and the router's proposal for that turn |
| A move to another agent was never confirmed | A cross-agent move the user did not ask for plainly goes through `propose_switch`; the user accepts or declines it (`switch_accepted` / `switch_declined`) |
| An immediate reversal | `handoff_guard.would_ping_pong` / `would_handoff_cycle` block it already; if they did not fire, the host is moving agents outside `decide_turn` |

## 3. The work is done and the agent still owns the next turn

**Symptom.** The product shows a success card, and the next, unrelated message is answered by
the same agent.

**Read.** `active_task` after the success turn. Then the journal: if there is a `task_began` and
no terminal event, the task was never ended.

**Fix.** End the task when the work is really done: `complete_task` for success,
`complete_task(reason="abandon")` for a cancel. Both go through the transition the agent returns
and the host applies (`apply_transition`). An agent that finished but returned no transition
leaves the task open. The task stays open until something ends it, by design.

## 4. The work was ended and the user was still doing it

**Symptom.** The user returns to the task and the product starts over, or shows a status of
"nothing in progress" that contradicts the screen.

**Read.** A `task_completed` in the journal on a turn that was not the end of the work.

| That turn was… | The right transition |
|----------------|----------------------|
| A resume / start-fresh card after an idle gap | continue: the task stays the owner. *Start fresh* is an abandon, not a complete |
| A status question ("where are we?") | none |
| A detour question answered by another agent while the task is open | none: the task stays open (the `read_only`, `starts_work=False` act) |
| Work that left the turn and is still running (`OperationOutcome.DEFERRED`) | continue: the task owns it until the result lands |

**Never infer completion from an absence** (an empty result, a missing field, "it looks
finished"). Only the agent that owns the work says it is done.

## 5. The user answers and the same card comes back

**Symptom.** The routing is right and the owner is right, but the reply ignores what the user
said and repaints the step.

**Read.** The decision's `continue_meaning` (for example `question`), and whether the owning
agent has a branch for it.

**Fix.** A kind declares the continue meanings its agent reads (`KindSpec.continue_meanings`),
and the boundary asks the user about any meaning the kind does not declare. This shape means the
kind declares a meaning that its agent does not actually read. Add the reader in the same change
as the declaration, or remove the declaration so the boundary asks instead of the agent absorbing
it.

## 6. One task's "yes" advanced another

**Symptom.** The user agreed to the step in front of them, and a different, suspended or pinned
piece of work moved forward.

**Read.** The decision's `addressed_kind` and the kind of the reader that acted.

**Fix.** An agreement belongs to the task it was decided for. A reader acts on it only when the
decision addressed that reader's kind; a decline is not scoped this way. A reader that treats any
"yes" as its own is the defect.

## 7. Control state changed under the decision

**Symptom.** `control_revision_stale` (`StaleControlRevisionError`): a write named an
`expected_version` that was no longer current.

**Read.** Who else wrote the ledger for this conversation between the read and the write.

**Fix.** There are two writers. Only the host writes the ledger, inside the claimed turn, through
the ledger API. An agent, a background job or a UI that writes control keys directly is the
second writer. `apply_context_updates` strips control keys from an agent's context updates for
this reason. Retrying the turn is safe; the error is retryable.

## 8. The same detour keeps answering

**Symptom.** The same side answer (a help text, a status card) comes back turn after turn instead
of the open task resuming.

**Read.** The detour trace (`handoff_guard.read_detour_trace`) and the `detour_repeat_blocked`
failure.

**Fix.** `detour_repeat_exceeded` stops a detour once it has fired its budget in the window. If
the detour keeps winning before that, find why the boundary decided it: usually a proposal that
reads a reply to the open task as a new question.

## 9. The ledger and the journal disagree

**Symptom.** `active_task` says one thing and the last journal events say another, or an audit
asks whether the journal was altered.

**Read.**
- `ledger_journal.rebuild_projection_hints(events)` replays the journal into what the projection
  should roughly say. It is a debugging aid, not a routing authority.
- `verify_hash_chain(events, tenant_id=..., conversation_id=...)` reports any break in the
  journal's hash chain.

**Fix.** The projection is what live turns route on. A disagreement means a write went around
the ledger API, as in §7. A hash-chain break means the journal was edited outside the kernel.
Treat that as a security event.

## 10. Start-up refuses to run

**Symptom.** The service will not start; `host.check()`, `agent_spec.check_agents()` or
`kind_spec.check_kinds()` raised.

**This is the kernel working.** A table names an act nobody registered, a kind names an agent
that does not exist, a host member has the wrong signature, or a row went to a table the kernel
does not declare. Fix the registration it names. Do not wrap the check: running anyway is how a
label reaches a turn that has no handler for it.

## Proving the fix

A fix is proven by replaying the conversation that failed on the path the user took. That means
claim, decide, handle, apply and release on a real ledger, as in `examples/e2e_host_loop.py` and
`examples/integrations/`. The proof checks the ledger and the journal after each turn, not just
the reply text. A test that calls one function in isolation proves the function changed. It does
not prove the conversation is fixed.

Keep that replay as a test. A fix that is not codified will come back with the next change.
