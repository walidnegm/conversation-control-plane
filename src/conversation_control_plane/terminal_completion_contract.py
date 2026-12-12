"""A terminal outcome closes its ledger task, and nothing else does.

**The law:** exactly one predicate, :func:`terminal_outcome`, decides whether an
agent turn ended the unit of work it was doing. Every place in a host that turns
a turn result into ``complete_task`` or ``abandon_task`` (a *completion sink*)
reads that predicate; no sink re-derives it from the result on its own.

The rule has two halves, and both are load-bearing:

* a real terminal (a committed result, a created object, a delivered answer, a
  cancel or recovery) **must** close the task, or the stale task captures every
  later message as its own;
* an idle, reorienting or continuing turn **must not**, however its context
  updates look. A reorientation card releases the responding agent
  (``agent_type: None``); that is a release of the responder, not completion of
  the work.

Where several sinks each carried their own copy of the condition, the copies
diverged, which is the failure this module exists to prevent. A host keeps its
own inventory of the sites that emit a terminal signal and the sinks that write
one, and checks that each sink reads this predicate.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables

from conversation_control_plane.host import HOST as _HOST
from typing import Any, Mapping, Optional

#: The two outcomes that close a task. ``complete`` and ``abandon`` share the
#: projection clear and differ only in journal event identity (``task_completed``
#: vs ``task_abandoned``) — see ``ledger.complete_task``.
TERMINAL_SIGNALS: frozenset[str] = frozenset({"complete", "abandon"})

#: Declared transitions that are explicitly NOT terminal. ``reorient`` is the
#: idle card; ``continue`` advances the same task (``update_phase``).
NON_TERMINAL_SIGNALS: frozenset[str] = frozenset({"reorient", "continue", "begin"})

#: A block type whose presence means the turn rendered the idle/staleness card.
REORIENTATION_BLOCK_TYPE = "session_reorientation"

#: Dispatches that DELIVER a product-concept answer and therefore end
#: their unit of work.
#:
#: Almost no concept-answer task ever completed: most were superseded by a
#: later turn. The cause was a registration gap rather than a broken handler —
#: the kind declared a terminal phase and no path emitted it.
#:
#: What the survivors cost: an orientation step that claims any turn with an
#: active_task hands every LATER question in that conversation to the
#: where-you-are card, and the concept answer never runs.
CONCEPT_ANSWER_DISPATCHES: frozenset[str] = frozenset({
    "concept_gate",
    "product_concept",
})



RESULT_DONE_KEYS = _tables.declare("completion.result_done_keys", _tables.SET,
    "Keys of an agent's result whose truthy value means its task is complete (e.g. a saved artifact).",
)

def delivered_concept_answer(result: Mapping[str, Any] | None) -> bool:
    """True when this turn DELIVERED a product-concept answer.

    Read off the routing the concept sites already stamp, not off the prose:
    `_code_owned_dispatch_routing(dispatch="concept_gate", ...)` is the common
    factory behind every one of them, so this needs no edit at six return
    sites and cannot drift from what they actually emit.

    An EMPTY answer is not a delivery. The concept path returns
    `{"answer": "", "blocks": []}` when packaging declines, and completing a
    task on a refusal would close work the user never got.
    """
    if not isinstance(result, Mapping):
        return False
    routing = result.get("routing")
    if not isinstance(routing, Mapping):
        return False
    # TWO SPELLINGS, BOTH REAL. `_code_owned_dispatch_routing(dispatch=…)`
    # takes a `dispatch` argument but emits it as `layer="code_dispatch:<name>"`
    # — the `dispatch` key only survives on the internal turn result, not on
    # what persistence receives. Reading only the key cost a live re-test:
    # the card was delivered, the predicate said no, and the task stayed open.
    dispatch = str(routing.get("dispatch") or "").strip().lower()
    if not dispatch:
        layer = str(routing.get("layer") or "").strip().lower()
        if layer.startswith("code_dispatch:"):
            dispatch = layer.split(":", 1)[1].strip()
    if dispatch not in CONCEPT_ANSWER_DISPATCHES:
        return False
    answer = result.get("answer")
    if not isinstance(answer, Mapping):
        return False
    spoken = str(answer.get("answer") or "").strip()
    blocks = answer.get("blocks")
    return bool(spoken) or bool(isinstance(blocks, (list, tuple)) and blocks)


def _blocks_of(result: Mapping[str, Any] | None) -> list:
    """Content blocks, wherever this result shape carries them."""
    if not isinstance(result, Mapping):
        return []
    blocks = result.get("blocks")
    if not isinstance(blocks, list):
        answer = result.get("answer")
        blocks = answer.get("blocks") if isinstance(answer, Mapping) else None
    return blocks if isinstance(blocks, list) else []


def declared_transition(
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
) -> str:
    """The transition this turn declared, normalised ('' when it declared none)."""
    raw = None
    if isinstance(result, Mapping):
        raw = result.get("transition")
    if not raw and isinstance(context_updates, Mapping):
        raw = context_updates.get("transition")
    if not raw and isinstance(result, Mapping):
        cu = result.get("context_updates")
        if isinstance(cu, Mapping):
            raw = cu.get("transition")
    return str(raw or "").strip().lower()


def explicit_agent_release(context_updates: Mapping[str, Any] | None) -> bool:
    """``{"agent_type": None}`` was written *explicitly* by this turn.

    The key must be PRESENT and falsy. Absent is not a
    release — an absent key once fell through to ``response_agent_type``
    and re-began the task the turn had just finished.
    """
    return (
        isinstance(context_updates, Mapping)
        and "agent_type" in context_updates
        and not context_updates.get("agent_type")
    )


def is_reorientation(
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
) -> bool:
    """This turn showed the idle / session-staleness card, not an outcome.

    A reorientation card releases ``agent_type`` and declares no
    transition. That is a release of the *responder*, never a completion of the
    *work*, and reading it as terminal closes a task the user is still in.
    """
    if isinstance(context_updates, Mapping) and context_updates.get(
        "session_reorientation_pending"
    ):
        return True
    if isinstance(result, Mapping):
        cu = result.get("context_updates")
        if isinstance(cu, Mapping) and cu.get("session_reorientation_pending"):
            return True
    if declared_transition(result, context_updates) == "reorient":
        return True
    return any(
        isinstance(b, Mapping) and b.get("type") == REORIENTATION_BLOCK_TYPE
        for b in _blocks_of(result)
    )


def terminal_outcome(
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
) -> Optional[str]:
    """``"complete"`` / ``"abandon"`` when this turn closes its task, else None.

    The single reading of I3. Terminal when the turn *declares* a terminal
    transition, *committed its work*, or *explicitly released the agent* — and
    never when it merely reoriented or continued.
    """
    if is_reorientation(result, context_updates):
        return None

    transition = declared_transition(result, context_updates)
    if transition in TERMINAL_SIGNALS:
        return transition
    if transition in NON_TERMINAL_SIGNALS:
        return None

    if isinstance(result, Mapping) and any(result.get(k) for k in RESULT_DONE_KEYS):
        return "complete"
    if explicit_agent_release(context_updates):
        return "complete"
    # A delivered concept answer ends its unit of work. Last, so an
    # explicitly declared NON-terminal transition on a concept turn still
    # wins — a thread that says it is continuing is continuing.
    if delivered_concept_answer(result):
        return "complete"
    return None


def is_terminal(
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
) -> bool:
    """Boolean form of :func:`terminal_outcome`."""
    return terminal_outcome(result, context_updates) is not None


# ---------------------------------------------------------------------------
# What FOLLOWS a completion.
#
# The half above says what ENDS a unit of work. This half says what comes
# AFTER it: every ledger kind declares either the continuum edges its
# completion arms (an offer + the pin that lets "yes please" advance it —
# `product_continuum_next_step_contract.CONTINUUM_EDGE_TABLE`) or, in words,
# why nothing follows. "End" is a valid declaration; silence is not.
#
# Why: completions that offer nothing although the product has a next step
# are each one site that forgot; nothing
# could see it. The table makes the decision once per kind, a host's test
# should hold it, and the completion
# sinks report a completion of an edge-declaring kind that armed no next step.
#
# Not determinism: code records only the offer it just made. Whether a reply
# means "yes" stays exact chip grammar or the router's own judgement.
# ---------------------------------------------------------------------------


# What follows a completion is a property each kind declares (KindSpec.what_follows); this is
# the live view over the host's registered kinds.
from conversation_control_plane.kind_spec import KIND_WHAT_FOLLOWS, WhatFollows  # noqa: E402,F401


def completion_without_next(
    kind: str | None,
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
) -> Optional[str]:
    """A finding when a kind that declares edges completed with no next step
    armed, else None. Read by the completion sinks; it reports, never blocks."""
    follows = KIND_WHAT_FOLLOWS.get(str(kind or ""))
    if follows is None or not follows.edges:
        return None
    if terminal_outcome(result, context_updates) != "complete":
        return None
    cus = [context_updates] if isinstance(context_updates, Mapping) else []
    if isinstance(result, Mapping) and isinstance(result.get("context_updates"), Mapping):
        cus.append(result["context_updates"])
    for cu in cus:
        # An offer was pinned, or the turn began the next unit of work.
        if cu.get("pending_continuum_next_step") or cu.get("active_task"):
            return None
    return f"{kind} completed without arming any of {', '.join(follows.edges)}"


def report_completion_without_next(
    kind: str | None,
    result: Mapping[str, Any] | None,
    context_updates: Mapping[str, Any] | None = None,
    *,
    context: Mapping[str, Any] | None = None,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
) -> Optional[str]:
    """The sinks' one call: the finding, as a platform event (warning).

    ``kind`` None: the result's own ``kind``, else the open task's in
    ``context`` — the unit of work this turn completed."""
    if not kind:
        kind = (result or {}).get("kind") if isinstance(result, Mapping) else None
    if not kind and isinstance(context, Mapping) and isinstance(context.get("active_task"), Mapping):
        kind = context["active_task"].get("kind")
    finding = completion_without_next(kind, result, context_updates)
    if not finding:
        return None
    try:
        log_platform_event_bg = _HOST.events.log_platform_event_bg

        log_platform_event_bg(
            "continuum_unarmed_completion", "warning", finding,
            details={"kind": kind, "conversation_id": conversation_id},
            tenant_id=tenant_id,
        )
    except Exception:  # noqa: BLE001 — a report never breaks the turn
        pass
    return finding
