"""Portable multi-turn stream contract — **all** chat-complete sole-continue kinds.

Every sole-continue kind a host registers shares these invariants.

## Invariants (every turn on a sole-continue stream)

1. **Phase owns dispatch** — after the entity is pinned, do not re-run entity
   resolve / list openers / ambient last_read as if greenfield.
2. **Pin owns identity** — ledger payload ids only; ``last_read_*`` is mirror,
   never sole authority for "which entity they meant this turn".
3. **LLM owns continue meaning** — sizing, verify chips, refine, detour labels;
   code owns finite path digits when a path menu was armed.
4. **Structural entity reference → code executes** — when the utterance contains
   a finite-grammar entity id (a host id such as ``<prefix>_…``)
   or a finite ordinal into a pin list, code **must** call the authority
   service (see ``stream_code_depth_contract``). Conversational freestyle about
   that entity is forbidden. Applies to **all** agentic multi-turn streams.
5. **No NL wordlist as sole arbiter** of what the user meant: cognition labels it.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from conversation_control_plane import tables as _tables

ENTITY_PIN_KEYS = _tables.declare("pins.entity_pin_keys", _tables.SEQUENCE,
    'Task-payload keys that hold an entity id the task is pinned to, in the order they are read.',
)

# The kinds and their phase tables are the host's, registered at start-up; these are live views.
from conversation_control_plane.kind_spec import (  # noqa: E402
    CONTINUE_PHASES_BY_KIND as CONTINUE_PHASES_BY_KIND,
    ENTITY_RESOLVE_PHASES_BY_KIND as ENTITY_RESOLVE_PHASES_BY_KIND,
    SOLE_CONTINUE_KINDS as SOLE_CONTINUE_KINDS,
)


# One reading of the active task, shared with task_pin_contract.
from conversation_control_plane.task_pin_contract import (  # noqa: E402
    active_task_from_context as active_task_from_context,
    active_task_kind as active_task_kind,
    is_sole_continue_kind as is_sole_continue_kind,
)


def stream_kind(context: Mapping[str, Any] | None) -> str | None:
    """Active sole-continue kind, or None."""
    kind = active_task_kind(context)
    if is_sole_continue_kind(kind):
        return kind
    return None


def stream_phase(context: Mapping[str, Any] | None) -> str:
    """Phase string from active_task (empty if none)."""
    task = active_task_from_context(context)
    if not task:
        return ""
    phase = str(task.get("phase") or "").strip()
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    if not phase and payload:
        phase = str(payload.get("phase") or "").strip()
    return phase


def phase_allows_entity_resolve(
    kind: str | None,
    phase: str,
    *,
    has_ledger_pin: bool = False,
) -> bool:
    """True only when this stream may still resolve / open entity picks.

    Once pinned into a continue phase, returns False — continue turns must go
    to cognition + code execution, not re-resolve.
    """
    if not kind or kind not in SOLE_CONTINUE_KINDS:
        # No sole-continue stream: greenfield may resolve.
        return True
    ph = (phase or "").strip()
    continue_set = CONTINUE_PHASES_BY_KIND.get(kind)
    if continue_set is not None and ph in continue_set:
        return False
    resolve_set = ENTITY_RESOLVE_PHASES_BY_KIND.get(kind)
    if resolve_set is not None:
        # Empty phase + pin: inventory ordinal must not steal (fixtures
        # and mid-stream before phase stamp). Treat as continue, not greenfield.
        if has_ledger_pin and not ph:
            return False
        if ph in resolve_set:
            return True
        # Unknown phase with pin → fail closed (no re-resolve).
        if has_ledger_pin and ph not in resolve_set:
            return False
        return ph in resolve_set or ph == ""
    # Default: if we have a pin and a non-empty phase, assume continue.
    if has_ledger_pin and ph:
        return False
    return True


def context_may_seed_entity_resolve(
    *,
    kind: str | None,
    phase: str,
    generic_howto: bool,
    has_list_inventory: bool,
    has_list_position: bool,
) -> bool:
    """Whether ambient conversation context (last_read, etc.) may seed resolve.

    False for generic how-to without list pick (pin-hijack class — all streams).
    """
    if generic_howto and not has_list_inventory and not has_list_position:
        return False
    if not phase_allows_entity_resolve(kind, phase):
        return False
    return True


def ledger_entity_pins(context: Mapping[str, Any] | None) -> dict[str, str]:
    """Typed pins from active_task.payload only (authority)."""
    task = active_task_from_context(context)
    if not task:
        return {}
    payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
    out: dict[str, str] = {}
    for key in ENTITY_PIN_KEYS:
        val = str(payload.get(key) or "").strip()
        if val:
            out[key] = val
    return out


def has_ledger_entity_pin(context: Mapping[str, Any] | None) -> bool:
    return bool(ledger_entity_pins(context))


def continue_must_use_cognition(
    kind: str | None,
    phase: str,
    *,
    has_ledger_pin: bool = False,
) -> bool:
    """True when this turn's meaning must be LLM/assessor, not re-resolve."""
    if not kind or kind not in SOLE_CONTINUE_KINDS:
        return False
    return not phase_allows_entity_resolve(
        kind, phase, has_ledger_pin=has_ledger_pin,
    )


def task_intent_allows_supersede(task_intent: str | None) -> bool:
    """Classifier-owned escapes from sole-continue."""
    return (task_intent or "continue").strip().lower() in (
        "detour", "new_task", "abandon", "handoff",
    )


def sole_continue_blocks_entity_resolve(
    context: Mapping[str, Any] | None,
    *,
    task_intent: str | None = "continue",
) -> bool:
    """True when greenfield entity resolve / name re-open must not run.

    Platform gate for **all** sole-continue kinds. Detour/new_task
    always allows resolve. Continue + pin + continue-phase → block.
    """
    if task_intent_allows_supersede(task_intent):
        return False
    kind = stream_kind(context)
    if not kind:
        return False
    phase = stream_phase(context)
    has_pin = has_ledger_entity_pin(context)
    return not phase_allows_entity_resolve(
        kind, phase, has_ledger_pin=has_pin,
    )


__all__ = [
    "CONTINUE_PHASES_BY_KIND",
    "ENTITY_PIN_KEYS",
    "ENTITY_RESOLVE_PHASES_BY_KIND",
    "SOLE_CONTINUE_KINDS",
    "active_task_from_context",
    "active_task_kind",
    "context_may_seed_entity_resolve",
    "continue_must_use_cognition",
    "has_ledger_entity_pin",
    "is_sole_continue_kind",
    "ledger_entity_pins",
    "phase_allows_entity_resolve",
    "sole_continue_blocks_entity_resolve",
    "stream_kind",
    "stream_phase",
    "task_intent_allows_supersede",
]
