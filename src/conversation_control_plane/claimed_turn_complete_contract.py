"""A claimed turn must complete.

**Law (SDK TARGET):** if a claimant takes the turn it owes a complete
outcome or an explicit refusal. Hollow = the turn **spoke** and
**neither plane moved**.

| Complete | Incomplete (hollow) |
|----------|---------------------|
| Control mutation (ledger begin/advance/complete) | Answer + stale ``active_task`` |
| Declared read-only (concept answer, inventory list) | Answer + no declaration |
| Typed refuse | Half-answer / fail-soft with no awaiting |

**Not** a ``chat()`` rewrite. Both host rails call
:func:`finalize_claimed_turn`:

* the host's output validation (inline chat)
* the host's async worker turn, **after** the ledger mirror

Worker re-entry sets :func:`set_defer_plane_report` so the inline rail does
not fire ``turn_plane_unmoved`` **before** the worker writes the ledger.

Fat-leaf answers must arm the matching ``awaiting``
(:func:`fat_leaf_awaiting_matches` · the host's ``pending.phase_from_delivery``).

Failure class: ``claimed_turn_incomplete``.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import HOST as _HOST
from typing import Any

FAILURE_CLASS = "claimed_turn_incomplete"
SDK_ANCHOR = "sdk-target-claimed-turn-complete"

#: Pickers whose finite grammar is a chip, not yes/ok. Exact confirm here is
#: fail-soft: re-show the card. Confirm that ADVANCES a gate lives in
#: ``CONFIRM_AWAITING_GATES`` (the host's confirm gates) — not this set.
#: The host's pickers (awaiting labels), in ``claimed.fat_leaf_awaiting``: a picker on
#: screen answered with "ok" re-shows the card rather than clearing the wait.
FAT_LEAF_CONFIRM_IS_NOT_ADVANCE = _tables.declare("claimed.fat_leaf_awaiting", _tables.SET,
    "Awaiting labels of the host's chip pickers: an exact confirm there re-shows the card, it does not advance.",
)


def claimed_turn_is_complete(
    *,
    answered: bool,
    plane_moved: bool,
    read_only_declared: bool,
    typed_refuse: bool = False,
) -> bool:
    """True when an answering turn satisfied the claimed-turn law."""
    if not answered:
        return True
    return bool(plane_moved or read_only_declared or typed_refuse)


def fat_leaf_awaiting_matches(
    blocks: Any,
    awaiting: str | None,
) -> bool:
    """Shipped fat leaf must match ledger awaiting (or there is no fat leaf)."""
    try:
        _phase_from_delivery = _HOST.pending.phase_from_delivery
    except Exception:  # noqa: BLE001
        return True
    _phase, expected = _phase_from_delivery(blocks)
    if not expected:
        return True
    return str(awaiting or "").strip() == str(expected).strip()


def arm_fat_leaf_awaiting(
    db: Any,
    *,
    tenant_id: str,
    conversation_id: str,
    result: Any = None,
    blocks: Any = None,
) -> str | None:
    """Write the awaiting the shipped card implies. Returns what it armed.

    **The inline half of the claimed-turn law.** The host's ``pending.phase_from_delivery``
    already knows which awaiting a delivered card implies — the map is right
    and has been. Only the async worker ever *wrote* it. On the
    inline rail the same derivation was called for one purpose: to decide
    whether to put ``fat_leaf_awaiting_mismatch`` in a log line.

    So a card asking a bounded question could reach the user with the ledger
    owning nothing, and the next turn had nothing to continue. *Open-leaf
    arming*: the package that asks must arm who owns the reply.

    For example: a step was accepted, a picker card shipped,
    ``awaiting`` stayed null while ``phase`` named the picker, and "ok"
    fell through to the conversational LLM — *"Great! If you have any more
    questions…"* — with ``blocks=[]``. Live tasks held a phase and no awaiting, and the same phase
    appeared both armed and unarmed, which is the two-rails signature rather
    than randomness.

    Deliberately narrow, because an arming write is an authority:

    * only for a card the host maps to a phase (``pending.phase_from_delivery``);
    * only when an active task **already exists** — this never mints one
      (``threadless_turn_bind_contract``: protocol surfaces do not mint);
    * only when the task's agent owns the card;
    * only when the derived awaiting **differs**, so it is idempotent;
    * never raises — a turn must not fail because its bookkeeping did.

    ``blocks=`` is the delivery-choke-point entry. This was wired
    to one rail of the host's while many of its leaves returned by other
    paths and never reached it, so a code-dispatch host could ship a review
    card with the ledger owning nothing. Same shape as a path picker armed
    anywhere but the choke point:
    *a leaf gets its reader by rendering the block, not by remembering to.*
    """
    if db is None or not conversation_id:
        return None
    try:
        _phase_from_delivery = _HOST.pending.phase_from_delivery
        from conversation_control_plane.ledger import (
            get_control_state,
            update_phase,
        )
    except Exception:  # noqa: BLE001
        return None

    if blocks is None:
        answer = result.get("answer") if isinstance(result, dict) else None
        blocks = answer.get("blocks") if isinstance(answer, dict) else None
    try:
        phase, awaiting = _phase_from_delivery(blocks)
    except Exception:  # noqa: BLE001
        return None
    if not awaiting:
        return None

    try:
        state = get_control_state(db, tenant_id or "", conversation_id) or {}
        task = state.get("active_task")
        if not isinstance(task, dict) or not task.get("agent"):
            # No open task: the card is not a continuation of anything this
            # rail owns, and minting one here would be the bind this contract
            # forbids elsewhere.
            return None
        if str(task.get("awaiting") or "").strip() == str(awaiting).strip():
            return None
        update_phase(
            db,
            tenant_id=tenant_id or "",
            conversation_id=conversation_id,
            agent=str(task.get("agent")),
            phase=phase or str(task.get("phase") or "active"),
            awaiting=awaiting,
        )
        return awaiting
    except Exception:  # noqa: BLE001 — bookkeeping never breaks a turn
        import logging

        logging.getLogger(__name__).debug(
            "fat leaf awaiting arm skipped", exc_info=True,
        )
        return None


#: How far back to look for the card the reader was actually shown. A hollow
#: turn can follow it, so "the last message" is not the answer: a stranded
#: thread often needs more than one step back.
STRANDED_LOOKBACK_MESSAGES: int = 8


def heal_stranded_awaiting(
    db: Any,
    *,
    tenant_id: str,
    conversation_id: str,
    active_task: Any,
) -> str | None:
    """Recover a lost ``awaiting`` from the last card the user was shown.

    ``arm_fat_leaf_awaiting`` stops new strandings; it cannot reach the ones
    that already exist, and those threads are stuck precisely because nothing
    ships a card any more — the turn falls through to prose, so there is
    nothing to arm from: a task that holds a phase and no awaiting is
    usually recoverable this way.

    Why it scans back rather than reading the last message: the hollow turn
    that strands a thread is itself the newest message, and it buried the card.
    A picker one step behind a generic reply is found only by the scan.

    Narrow for the same reason arming is: a phase with no awaiting, an agent
    that owns it, and a card in the closed map. Never mints, never raises, and
    idempotent because the write it makes fails its own guard next time.
    """
    if db is None or not conversation_id:
        return None
    if not isinstance(active_task, dict):
        return None
    if str(active_task.get("awaiting") or "").strip():
        return None
    agent = str(active_task.get("agent") or "").strip()
    phase = str(active_task.get("phase") or "").strip()
    if not agent or not phase:
        return None

    try:
        import json as _json

        from sqlalchemy import text as _text

        _phase_from_delivery = _HOST.pending.phase_from_delivery
        from conversation_control_plane.ledger import update_phase

        rows = db.execute(
            _text(
                "SELECT blocks FROM conversation_messages "
                "WHERE conversation_id = :cid AND role = 'assistant' "
                "ORDER BY created_at DESC LIMIT :lim",
            ),
            {"cid": conversation_id, "lim": STRANDED_LOOKBACK_MESSAGES},
        ).fetchall()
    except Exception:  # noqa: BLE001
        return None

    for (raw,) in rows or []:
        blocks = raw
        if isinstance(blocks, str):
            try:
                blocks = _json.loads(blocks)
            except Exception:  # noqa: BLE001
                continue
        try:
            found_phase, awaiting = _phase_from_delivery(blocks)
        except Exception:  # noqa: BLE001
            continue
        if not awaiting:
            continue
        try:
            update_phase(
                db,
                tenant_id=tenant_id or "",
                conversation_id=conversation_id,
                agent=agent,
                phase=found_phase or phase,
                awaiting=awaiting,
            )
        except Exception:  # noqa: BLE001 — a repair never blocks routing
            import logging

            logging.getLogger(__name__).debug(
                "stranded awaiting heal skipped", exc_info=True,
            )
            return None
        return awaiting
    return None


def confirm_fails_soft_to_redisplay(
    *,
    awaiting: str | None,
    query: str | None,
) -> bool:
    """True when yes/ok must re-show the fat leaf, not advance or LLM.

    The card's chips are the grammar. ``ok`` is not a pick. Clearing awaiting
    on continue then handing the turn to the agent's model leaves the
    conversation mute until a refresh.
    """
    aw = str(awaiting or "").strip()
    if aw not in FAT_LEAF_CONFIRM_IS_NOT_ADVANCE:
        return False
    try:
        from conversation_control_plane.finite_confirm_grammar import (
            CONFIRM_AWAITING_GATES,
            is_exact_confirm_or_decline,
        )
    except Exception:  # noqa: BLE001
        return False
    if aw in CONFIRM_AWAITING_GATES:
        return False
    return is_exact_confirm_or_decline(query or "")


def _fat_leaf_type(blocks: Any) -> str:
    """Which card the reader is looking at — for the report, not for policy."""
    try:
        return str(_HOST.pending.delivered_card(blocks) or "") or "?"
    except Exception:  # noqa: BLE001
        return "?"


def finalize_claimed_turn(
    *,
    conversation_id: str = "",
    dispatch: str = "",
    answer_len: int = 0,
    extra: Any = None,
    blocks: Any = None,
    awaiting: str | None = None,
) -> bool:
    """Output-rail hook: report plane-unmoved; note fat-leaf awaiting mismatch.

    Returns True when an unmoved answering turn was reported.
    """
    from conversation_control_plane.plane_movement import (
        report_unmoved_turn,
        should_defer_plane_report,
    )

    if should_defer_plane_report():
        return False
    detail: list[Any] = []
    if extra is not None:
        if isinstance(extra, (list, tuple)):
            detail.extend(extra)
        else:
            detail.append(extra)
    if blocks is not None and not fat_leaf_awaiting_matches(blocks, awaiting):
        # After `arm_fat_leaf_awaiting` runs on the same rail this is no longer
        # "worth noting" — the card shipped, the writer had everything it
        # needed, and the ledger still disagrees. Say which card, so the next
        # instance names itself instead of being found in a transcript.
        detail.append(
            f"fat_leaf_awaiting_mismatch:{_fat_leaf_type(blocks)}"
            f":ledger={awaiting or 'null'}",
        )
    return report_unmoved_turn(
        conversation_id=conversation_id,
        dispatch=dispatch,
        answer_len=answer_len,
        extra=detail or None,
    )


__all__ = [
    "FAILURE_CLASS",
    "SDK_ANCHOR",
    "STRANDED_LOOKBACK_MESSAGES",
    "FAT_LEAF_CONFIRM_IS_NOT_ADVANCE",
    "arm_fat_leaf_awaiting",
    "confirm_fails_soft_to_redisplay",
    "claimed_turn_is_complete",
    "fat_leaf_awaiting_matches",
    "heal_stranded_awaiting",
    "finalize_claimed_turn",
]
