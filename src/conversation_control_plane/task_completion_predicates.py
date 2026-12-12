"""Whether a task's obligation still exists — derived from authoritative state.

THE DEFECT, stated properly:

    "Task state can diverge from the state of the thing the task exists to
     accomplish, and nothing is responsible for reconciling the two."

Not "active tasks need a TTL". A task can be finished while its TASK RECORD
is stale: the authoritative state already satisfies its completion predicate.

The underlying mistake is that completion is modelled PROCEDURALLY: the code
path that performs the work must remember to close the task, and every caller
of `complete_task` sits inside the flow that owns its task. That is
fragile the moment two surfaces or two agents can satisfy the same objective —
and a card, a canvas and a chat can all satisfy this one.

    COMPLETION CANNOT BELONG EXCLUSIVELY TO THE CODE PATH THAT PERFORMS THE
    WORK. When the objective has independent authoritative state, task
    completion must be DERIVABLE FROM THAT STATE.

So a task kind declares a PREDICATE over authoritative state — does this
obligation still exist? — and three layers ask it:

    1. MUTATION-TIME   the resource changes → reconcile tasks referencing it.
                       Prevents divergence.
    2. READ-TIME       before a task steers a turn → reconcile.
                       Heals divergence, but only for conversations someone
                       comes back to.
    3. SWEEPER         an audit pass over open tasks nobody will read again.
                       Keeps operational counts truthful.

NO TTL COMPLETES A TASK. Time cannot establish satisfaction: a genuinely
long-running obligation can be valid for weeks. Age may TRIGGER reconciliation
or escalation, never manufacture a completion — the same doctrine as the rest
of this system, where absence of a signal is never evidence of a negative
result.



For example: a value-setup task holds a frozen copy of the figures it asked
for, the record is completed minutes later through another surface, and the
task never finds out. It sits in progress for hours, still holding a stale copy
of an answer that has since been given, and still steering the turn.

THE SHAPE, WHICH IS NOT SPECIFIC TO THIS TASK. A ledger task's completion
condition usually lives in ANOTHER TABLE: a saved record, a catalog row, a
score. Every `complete_task` call sits inside the flow that owns the task — so a condition satisfied OUT OF BAND (a card save, a
canvas edit, another agent, a second tab) is never noticed. And unlike
`pending_switch` and `suspended_tasks`, an `active_task` has NO TTL: nothing
expires it, so the only exit is the owning flow reaching its own end.

A pending_ref commonly points at exactly this kind of external resource.

RULES FOR A PREDICATE.

  * Deterministic and code-owned. It reads ground truth — an id lookup, a row,
    a validator already used elsewhere. It never asks a model anything: this
    is execution, not cognition.
  * It reuses the SAME rule the task's own flow uses. Do not restate the
    business rule; two readers of one rule cannot disagree about whether the
    rule is met, and two copies eventually will.
  * Cheap. It runs on the read path of every turn that has an active task.
  * Conservative. Anything unclear — a missing ref, a bad row, an exception —
    returns NOT satisfied. Closing a live obligation by accident is far worse
    than leaving a dead one open for one more turn, which is the status quo.

WHAT THIS DOES NOT DO. A predicate establishes LIVENESS — does the obligation
still exist. It says nothing about AUTHORITY — whether a live task is entitled
to steer THIS turn. Those are separate invariants and this module owns only
the first.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

#: (db, tenant_id, task) -> (obligation_discharged, human reason)
CompletionPredicate = Callable[[Any, str, Mapping[str, Any]], "tuple[bool, str]"]

#: Each task kind declares the authoritative predicate for whether its
#: obligation still exists. A kind with no entry is never reconciled — opting
#: in is deliberate, and a kind that has not opted in behaves exactly as it
#: does today.
TASK_COMPLETION_PREDICATES: dict[str, CompletionPredicate] = {}


def register(kind: str, predicate: CompletionPredicate) -> None:
    TASK_COMPLETION_PREDICATES[kind] = predicate


def registered_kinds() -> frozenset[str]:
    return frozenset(TASK_COMPLETION_PREDICATES)


def obligation_discharged(
    db: Any, tenant_id: str, task: Mapping[str, Any] | None,
) -> tuple[bool, str]:
    """Has this task's obligation already been met in authoritative state?

    Returns (False, "") for any kind with no predicate — the default is the
    behaviour we have today, so registering a kind is opt-in and a kind that
    has not opted in is never affected.
    """
    if not isinstance(task, Mapping):
        return False, ""
    kind = str(task.get("kind") or "")
    predicate = TASK_COMPLETION_PREDICATES.get(kind)
    if predicate is None:
        return False, ""
    try:
        return predicate(db, tenant_id, task)
    except Exception:  # noqa: BLE001 — a reconciliation never breaks a turn
        logger.debug("completion predicate failed for kind=%s", kind,
                     exc_info=True)
        return False, ""


def _ref_suffix(task: Mapping[str, Any], prefix: str) -> str:
    """The id out of a `prefix:id` pending_ref, or "" when it is not one."""
    ref = str(task.get("pending_ref") or "")
    if not ref.startswith(prefix + ":"):
        return ""
    return ref[len(prefix) + 1:].strip()


# A host registers the predicates of its own kinds at start-up with :func:`register`;
# the kernel ships none.
