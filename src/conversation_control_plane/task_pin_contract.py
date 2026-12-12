"""Multi-turn task pins: which kind of work holds the conversation, and who answers it.

Every multi-turn stream is a ledger ``active_task.kind`` with typed entity pins
(ids after resolve) and sole-continue delivery ownership. The kinds themselves,
their phases and their pins are the host's, registered at start-up.

Cognition (LLM) labels start/continue/detour; code owns pins, phases, and which
leaf may answer. No parallel sticky ``*_active`` flags as authority.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from typing import Any, Mapping

# --- Kinds ---------------------------------------------------------------------
#
# A host registers its kinds (``KindSpec``); the kernel names none of them. The draft
# stream's kinds are read from the registry (``kind_spec.draft_stream``).

# Kinds that own follow-up turns until detour / new_task / complete: derived from the kinds the
# host registers (KindSpec.sole_continue), a live view.
from conversation_control_plane.kind_spec import SOLE_CONTINUE_KINDS as SOLE_CONTINUE_KINDS  # noqa: E402


KIND_TO_EXCLUSIVE_OWNER = _tables.declare("pins.kind_to_exclusive_owner", _tables.MAP,
    'Kind -> the delivery owner that holds the turn while a task of that kind is open.',
)


def active_task_from_context(
    context: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    task = (context or {}).get("active_task")
    return task if isinstance(task, dict) else None


def active_task_kind(context: Mapping[str, Any] | None) -> str | None:
    task = active_task_from_context(context)
    if not task:
        return None
    kind = str(task.get("kind") or "").strip()
    return kind or None


def is_sole_continue_kind(kind: str | None) -> bool:
    return bool(kind) and kind in SOLE_CONTINUE_KINDS


def payload_dict(task: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(task, Mapping):
        return {}
    raw = task.get("payload")
    return dict(raw) if isinstance(raw, dict) else {}


def active_kind_blocks_front_door_leaves(
    context: Mapping[str, Any] | None,
    *,
    task_intent: str | None = None,
) -> bool:
    """True when sole-continue kind owns the turn (block concept_gate / product howto).

    Explicit ``detour`` / ``new_task`` / ``abandon`` may supersede (classifier-owned).
    """
    kind = active_task_kind(context)
    if not is_sole_continue_kind(kind):
        return False
    intent = (task_intent or "continue").strip().lower()
    if intent in ("detour", "new_task", "abandon", "handoff"):
        return False
    return True


def sole_continue_blocks_greenfield_start(
    active_task: Mapping[str, Any] | None,
    *,
    start_kind: str,
    task_intent: str | None = None,
) -> bool:
    """True when ledger already owns ``start_kind`` — do **not** re-run greenfield start.

    Load-bearing for pre-``decide_turn`` short-circuits that start a kind. If an
    early path ignores this, mid-flow turns (chips, ordinal picks) re-enter the
    start and the same prompt repeats forever.

    Explicit ``new_task`` / ``abandon`` / ``detour`` / ``handoff`` may supersede
    (classifier-owned escape). Prefer ledger-authoritative ``active_task`` over
    a stale context mirror.
    """
    if not isinstance(active_task, dict):
        return False
    kind = str(active_task.get("kind") or "").strip()
    if not kind or kind != (start_kind or "").strip():
        return False
    if not is_sole_continue_kind(kind):
        return False
    intent = (task_intent or "continue").strip().lower()
    if intent in ("detour", "new_task", "abandon", "handoff"):
        return False
    return True


def exclusive_owner_for_active_kind(
    context: Mapping[str, Any] | None,
    *,
    task_intent: str | None = None,
) -> str | None:
    """If multi-turn kind should own delivery, return exclusive owner id."""
    if not active_kind_blocks_front_door_leaves(context, task_intent=task_intent):
        return None
    kind = active_task_kind(context)
    return KIND_TO_EXCLUSIVE_OWNER.get(kind or "")


__all__ = [
    "KIND_TO_EXCLUSIVE_OWNER",
    "SOLE_CONTINUE_KINDS",
    "active_kind_blocks_front_door_leaves",
    "active_task_from_context",
    "active_task_kind",
    "exclusive_owner_for_active_kind",
    "is_sole_continue_kind",
    "payload_dict",
    "sole_continue_blocks_greenfield_start",
]
