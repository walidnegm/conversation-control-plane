"""Session-staleness re-orientation gate (control-plane).

When a user returns after a long gap while an active multi-turn stream is
live, code re-orients with Resume / Start Fresh **before** acting on a
terse continue ("yes", "lets continue") that might confirm something set
up hours earlier.

## Known idle policy (do not invent silent different cutoffs)

| Horizon | Default | Where | What happens |
|---|---|---|---|
| **Draft soft reorient** | host-set | the host's idle reset | Restorable draft: stash + **Resume card**; live pending kept |
| **Session reorient (this module)** | **max(60m, suspended_ttl/6)** ≈ **4h** when TTL=24h | sole-continue + gate awaits | Resume card before continue acts |
| **Hard wipe (nothing restorable)** | **2h** default (``conversation_idle_reset_seconds``) | empty pending only | Drop history; never a silent wipe of restorable work |

User-visible honesty: after these gaps, the product must say so (card), not
silently re-enter a multi-call continue. The host's soft path and this gate share
the same card type (``session_reorientation``).
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables

from conversation_control_plane.agent_spec import front_door_agent as _front_door_agent
from conversation_control_plane.host import HOST as _HOST
import datetime as dt
import logging
from typing import Any, Mapping

from conversation_control_plane.contract import canonical_agent

# Kind → user-facing stream label (sole-continue paints), from the host's words.
def _kind_label() -> dict[str, str]:
    return {k: w.title for k, w in _HOST.words.kind_words.items()}


def __getattr__(name: str):
    if name == "_KIND_LABEL":
        return _kind_label()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# Mid-flight markers that used to skip reorient (bug: silent continue after hours).
_MIDFLIGHT_AWAITING = frozenset({"", "in_progress", "none", "null"})

# Ledger ``awaiting`` tokens → product voice. Never paint raw snake_case
# ("Resuming … at **plan_act**").
# The kernel's own waiting states; the host names its gates in ``session.awaiting_labels``.
_KERNEL_AWAITING_LABEL: dict[str, str] = {
    "in_progress": "in-progress work",
    "in-progress work": "in-progress work",
    "the previous step": "where you left off",
}
AWAITING_LABELS = _tables.declare("session.awaiting_labels", _tables.MAP,
    "Awaiting label -> the short phrase a person reads for it in a reorientation (product voice).",
)


def product_voice_awaiting_label(
    awaiting: str | None,
    *,
    plan: Mapping[str, Any] | None = None,
) -> str | None:
    """Map ledger awaiting tokens to product voice (or omit unsafe internals).

    Returns a short user-facing phrase, or ``None`` when the token must not
    appear in prose (unknown snake_case). Callers omit the clause when None.
    """
    import re

    raw = str(awaiting or "").strip()
    if not raw:
        return "in-progress work"
    key = raw.casefold().replace(" ", "_").replace("-", "_")
    if key in _MIDFLIGHT_AWAITING or key in {"none", "null", ""}:
        return "in-progress work"
    if key in AWAITING_LABELS:
        return str(AWAITING_LABELS[key])
    if key in _KERNEL_AWAITING_LABEL:
        return _KERNEL_AWAITING_LABEL[key]
    # A host's step ids may double as awaiting_detail
    try:
        _STEP_LABELS = _HOST.words.step_labels
        step_label = _HOST.words.step_label

        if key in _STEP_LABELS:
            # Names the world the document contains, given the plan.
            return str(step_label(key, plan))
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).debug(
            "step label lookup skipped",
            exc_info=True,
        )
    # Already human prose (spaces / title words) — keep
    if " " in raw and not re.search(r"_[a-z]", raw.casefold()):
        return raw
    # Unknown snake_case / camelCase machine token → do not paint
    if re.fullmatch(r"[a-z][a-z0-9_]{1,80}", key) and "_" in key:
        return None
    if re.fullmatch(r"[a-z]+(?:[A-Z][a-z0-9]+)+", raw):
        return None
    return raw


def resume_session_product_lead(
    *,
    awaiting: str | None = None,
    plan: Mapping[str, Any] | None = None,
) -> str:
    """Code-owned Resume lead — no internal awaiting tokens in prose."""
    label = product_voice_awaiting_label(awaiting, plan=plan)
    if label and label not in ("in-progress work", "where you left off"):
        return (
            f"Picking up where you left off — **{label}**."
        )
    return "Picking up where you left off."


def transport_resume_product_lead(
    *,
    kind: str | None = None,
    awaiting: str | None = None,
    plan: Mapping[str, Any] | None = None,
) -> str:
    """Lead after FE transport recovery when no idle reorient card was pending.

    Distinct from idle Resume: connection hiccup, not a multi-hour pause.
    Still names the live product stream when known — never generic
    \"re-tap Apply\" prompt (a draft re-run after a brief disconnect).
    """
    step = product_voice_awaiting_label(awaiting, plan=plan)
    kind_key = str(kind or "").strip()
    stream = _kind_label().get(kind_key) if kind_key else None
    if step and step not in ("in-progress work", "where you left off"):
        return (
            f"**Connection restored** — still on **{step}**. "
            f"Here's the card again."
        )
    if stream:
        return (
            f"**Connection restored** — still on **{stream}**. "
            f"Here's where you left off."
        )
    return (
        "You're still on this chat. "
        "What would you like to work on next?"
    )


def _humanize_age(minutes: float) -> str:
    """Portable age label (kept local so this module has no orientation.py dep)."""
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{int(minutes)}m ago"
    hours = minutes / 60.0
    if hours < 24:
        return f"{int(hours)}h ago"
    days = hours / 24.0
    return f"{int(days)}d ago"

SESSION_REORIENTATION_RESUME_ACTION = "resume_current_session"
SESSION_REORIENTATION_START_FRESH_ACTION = "start_fresh"
#: Parked inbound ask while Resume/Start Fresh is showing.
SESSION_REORIENTATION_PARKED_QUERY = "session_reorientation_parked_query"
_PARKED_QUERY_MAX = 500
# Chip grammar this module (and the status card) already emits — not NL.
_SESSION_REORIENT_NON_PARKABLE = frozenset({
    SESSION_REORIENTATION_RESUME_ACTION,
    SESSION_REORIENTATION_START_FRESH_ACTION,
    "resume",
    "start fresh",
    "continue",  # a retired chip's send_text
    "yes",
})
# Start Fresh success — same copy on the idle card *and* a minted fresh pane
# (no pause card on the new thread).
START_FRESH_LEAD = "Starting fresh. What would you like to work on next?"


def session_reorientation_stale_choice_lead() -> str:
    """Chip arrived when this thread has no Resume/Start Fresh card pending.

    Not \"pause card\" — the user may never have seen one here (Start Fresh
    mints a fresh pane).
    """
    return (
        "That choice is no longer open on this chat. "
        "What would you like to work on next?"
    )
SESSION_REORIENTATION_ACTION_IDS = frozenset(
    {
        SESSION_REORIENTATION_RESUME_ACTION,
        SESSION_REORIENTATION_START_FRESH_ACTION,
    }
)


def _parse_iso(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        parsed = dt.datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def reorientation_threshold_minutes(db: Any) -> float:
    """Re-confirm before the suspended-task prune horizon (default 24h → 4h)."""
    try:
        from conversation_control_plane.ledger import suspended_task_ttl_minutes

        ttl = float(suspended_task_ttl_minutes(db))
    except Exception:  # noqa: BLE001
        ttl = 24 * 60.0
    return max(60.0, ttl / 6.0)


def _gap_minutes_since_last_turn(context: dict[str, Any] | None) -> float | None:
    ctx = context or {}
    marker = ctx.get("_last_completed_turn")
    if isinstance(marker, dict):
        ts = _parse_iso(marker.get("completed_at"))
        if ts is not None:
            return max(
                0.0,
                (dt.datetime.now(dt.timezone.utc) - ts).total_seconds() / 60.0,
            )
    active = ctx.get("active_task")
    if isinstance(active, dict):
        ts = _parse_iso(active.get("started_at"))
        if ts is not None:
            return max(
                0.0,
                (dt.datetime.now(dt.timezone.utc) - ts).total_seconds() / 60.0,
            )
    return None


def _ack_covers_last_completed_turn(context: dict[str, Any] | None) -> bool:
    ctx = context or {}
    if not ctx.get("session_reorientation_ack"):
        return False
    resolved_at = _parse_iso(ctx.get("session_reorientation_resolved_at"))
    marker = ctx.get("_last_completed_turn")
    completed_at = (
        _parse_iso(marker.get("completed_at"))
        if isinstance(marker, dict)
        else None
    )
    if resolved_at is None or completed_at is None:
        return True
    return resolved_at >= completed_at


def _active_is_multi_turn_stream(active: dict[str, Any]) -> bool:
    """True when ledger marks a multi-turn stream (sole-continue or the committer)."""
    from conversation_control_plane.kind_spec import draft_stream

    _draft, _succ, _committer = draft_stream()
    kind = str(active.get("kind") or "").strip()
    if _succ and kind == _succ:
        return True
    try:
        from conversation_control_plane.multi_turn_stream_contract import (
            is_sole_continue_kind,
        )

        if is_sole_continue_kind(kind):
            return True
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).debug(
            "sole_continue kind probe skipped",
            exc_info=True,
        )
    agent = str(active.get("agent") or "").strip()
    from conversation_control_plane.pre_decide_owner_contract import COMMITTER_AGENTS

    return bool(agent) and agent in ({_committer} | set(COMMITTER_AGENTS)) - {""}


def should_reorient_before_acting(
    db: Any,
    *,
    context: dict[str, Any] | None,
    query: str,
) -> bool:
    """True when a stale-gap turn must re-orient instead of silent continue.

    Fires for:
      - specific gate awaits (historical: confirm/domain/etc.)
      - **any sole-continue / committer multi-turn stream** after the threshold,
        even when ``awaiting`` is ``in_progress`` (mid-stream continue)

    Does **not** fire when the user already acked Resume/Start Fresh for this
    gap, or when a reorient card is already pending.

    ``query`` is reserved for host short-circuits (finite chips still reorient —
    honesty before mutating acts after a long idle gap).
    """
    _ = query
    ctx = context or {}
    if _ack_covers_last_completed_turn(ctx):
        return False
    if ctx.get("session_reorientation_pending"):
        return False
    active = ctx.get("active_task")
    if not isinstance(active, dict):
        return False

    awaiting = str(active.get("awaiting") or "").strip().lower()
    multi = _active_is_multi_turn_stream(active)
    at_specific_gate = awaiting not in _MIDFLIGHT_AWAITING
    if not multi and not at_specific_gate:
        return False

    gap = _gap_minutes_since_last_turn(ctx)
    if gap is None:
        return False
    if gap < reorientation_threshold_minutes(db):
        return False
    return True


def needs_session_reorientation_surface(
    db: Any,
    *,
    context: dict[str, Any] | None,
    query: str = "",
) -> bool:
    """True when host should open the Resume/Start Fresh card (no LLM).

    Covers both first stale-gap fire and re-show while a card is already
    pending (user clicked Continue repair again without Resume).
    """
    ctx = context or {}
    try:
        # The open work answers this turn at once (a finite act of its own); the
        # reorientation card must not interpose.
        if _HOST.session.holds_off(db, query, ctx):
            return False
    except Exception:  # noqa: BLE001
        pass
    if ctx.get("session_reorientation_pending"):
        return True
    return should_reorient_before_acting(db, context=ctx, query=query)


def query_is_parkable_on_reorient(query: str) -> bool:
    """True when the inbound turn is work to replay after Resume.

    Finite chips and the Resume/Start Fresh labels are not parked — those
    are the stale-confirm case this gate exists for. A real question is.
    The return ask was dropped, then Continue was unarmed.
    """
    q = (query or "").strip()
    if not q:
        return False
    if q.casefold() in _SESSION_REORIENT_NON_PARKABLE:
        return False
    try:
        from conversation_control_plane.pending_question import (
            is_ui_chip_send_text,
        )

        if is_ui_chip_send_text(q):
            return False
    except Exception:  # noqa: BLE001
        pass
    try:
        if _HOST.session.is_finite(q):
            return False
    except Exception:  # noqa: BLE001
        pass
    return True


def parked_query_from_context(context: dict[str, Any] | None) -> str:
    raw = (context or {}).get(SESSION_REORIENTATION_PARKED_QUERY)
    return str(raw or "").strip()[:_PARKED_QUERY_MAX]


def try_package_parked_reorient_query(
    db: Any,
    tenant_id: str,
    *,
    query: str,
    context: dict[str, Any] | None,
    kind: str,
) -> dict[str, Any] | None:
    """Answer the parked inbound on Resume when the open stream is a concept thread.

    Other kinds still reopen their leaf; the parked ask becomes the chip
    send_text there; otherwise Resume recaps the thread and never answers
    the question the person came back with.
    """
    return _HOST.session.answer_parked(db, tenant_id, query=query, context=context, kind=kind)


def build_session_staleness_reorientation(
    *,
    context: dict[str, Any] | None,
    db: Any,
    query: str = "",
) -> dict[str, Any]:
    """Code-owned re-orientation reply + context marker."""
    del db  # threshold already applied by caller; kept for API symmetry
    ctx = context or {}
    active = ctx.get("active_task") if isinstance(ctx.get("active_task"), dict) else {}
    agent = canonical_agent(active.get("agent")) or active.get("agent") or _front_door_agent()
    label = _HOST.words.agent_words.get(str(agent), str(agent))
    kind = str(active.get("kind") or "").strip()
    _payload = active.get("payload") if isinstance(active.get("payload"), dict) else {}
    stream = _HOST.words.kind_phrase(kind, _payload) or (f"work with the {label}" if label else "your work")
    raw_awaiting = str(active.get("awaiting") or "").strip()
    _payload = active.get("payload") if isinstance(active.get("payload"), dict) else {}
    awaiting_voice = (
        product_voice_awaiting_label(raw_awaiting, plan=_payload.get("plan"))
        or "in-progress work"
    )
    gap = _gap_minutes_since_last_turn(ctx) or 0.0
    # _humanize_age already ends with "ago" / "just now" — do not append another.
    age = _humanize_age(gap)
    # Product voice: stream + optional stage — never raw plan_act / snake_case.
    # Said ONCE: the prose carries the message; the card keeps its
    # title and the Resume / Start Fresh buttons (an empty summary is not
    # drawn). Internal stage names are never shown.
    stage = f" — at {awaiting_voice}" if awaiting_voice and awaiting_voice != "in-progress work" else ""
    text = (
        f"We were in the middle of {stream}{stage}, about **{age}**. "
        "Pick up where we left off, or start fresh?"
    )
    summary = ""
    parked = ""
    if query_is_parkable_on_reorient(query):
        parked = (query or "").strip()[:_PARKED_QUERY_MAX]
        text = (
            f"{text} I'll answer what you just asked if you Resume."
        )
    ctx_updates: dict[str, Any] = {
        "session_reorientation_pending": True,
        "session_reorientation_shown_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    if parked:
        ctx_updates[SESSION_REORIENTATION_PARKED_QUERY] = parked
    return {
        "action": "answer",
        "route": None,
        "answer": {
            "answer": text,
            "sources": [],
            "blocks": [
                {
                    "type": "session_reorientation",
                    "data": {
                        "title": "Resume previous session?",
                        "summary": summary,
                        "agent": agent,
                        "agent_label": label,
                        # FE may show stage — product voice only
                        "awaiting": awaiting_voice,
                        "age_label": age,
                        "kind": kind or None,
                        "parked_query": parked or None,
                        "actions": [
                            {
                                "action_id": SESSION_REORIENTATION_RESUME_ACTION,
                                "label": "Resume",
                                "variant": "primary",
                            },
                            {
                                "action_id": SESSION_REORIENTATION_START_FRESH_ACTION,
                                "label": "Start Fresh",
                                "variant": "secondary",
                            },
                        ],
                    },
                },
            ],
        },
        "context_updates": ctx_updates,
        "response_agent_type": agent,
    }


__all__ = [
    "build_session_staleness_reorientation",
    "needs_session_reorientation_surface",
    "parked_query_from_context",
    "query_is_parkable_on_reorient",
    "try_package_parked_reorient_query",
    "SESSION_REORIENTATION_PARKED_QUERY",
    "product_voice_awaiting_label",
    "reorientation_threshold_minutes",
    "resume_session_product_lead",
    "session_reorientation_stale_choice_lead",
    "SESSION_REORIENTATION_ACTION_IDS",
    "SESSION_REORIENTATION_RESUME_ACTION",
    "SESSION_REORIENTATION_START_FRESH_ACTION",
    "START_FRESH_LEAD",
    "should_reorient_before_acting",
]
