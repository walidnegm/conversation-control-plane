"""Delivery-order contract — front-door detours beat active-flow handlers.

Portable invariant: when the turn's decision names an informative
front-door detour (``orient`` / ``choose_path``), ``decide_turn`` supersedes active guided
flows and the chat entrypoint delivers that detour **before** ledger-first
active-flow continuations (the host's guided setup flows, its gates, its concept
answers).

This module is the single owner for the supersede predicate — not per-handler
``_plan_mode != "detour"`` copies in the host's turn handler.

Which code-owned detours run before or after ``decide_turn`` is the host's order, kept
by the host; new detours extend that order and its allow-list, never a late handler at
the bottom of the host's turn handler.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
import logging

from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# Router ``discovery_kind`` labels that must beat active guided flows: the
# host's discovery detour kinds plus ``orientation``. Read at call time
# (``front_door_detour_kinds()``); the module attribute names below resolve
# through ``__getattr__`` so ``from … import FRONT_DOOR_DETOUR_KINDS`` still works.
DISCOVERY_DETOUR_KINDS = _tables.declare("delivery.discovery_detour_kinds", _tables.SET,
    'Router discovery labels the host treats as detours: delivered on the front door without leaving the open task.',
)
GLOSSARY_CONCEPT_KINDS = _tables.declare("delivery.glossary_concept_kinds", _tables.SET,
    'Concept kinds an explain decision delivers through the concept gate rather than a how-to overview.',
)
ORIENT_FOCUS_OWNERS = _tables.declare("delivery.orient_focus_owners", _tables.MAP,
    'Orient focus -> the delivery owner that answers it when nothing yields (default: discovery).',
)


def front_door_detour_kinds() -> frozenset[str]:
    return frozenset({*DISCOVERY_DETOUR_KINDS, "orientation"})


def is_discovery_detour_kind(kind: str | None) -> bool:
    return (kind or "").strip().lower() in DISCOVERY_DETOUR_KINDS


def __getattr__(name: str):
    if name == "FRONT_DOOR_DETOUR_KINDS":
        return front_door_detour_kinds()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# Post-decide delivery ladder. Stages before ``FRONT_DOOR_DELIVERY``
# must call ``active_flow_handler_must_yield()`` before returning.
STAGE_PRE_DECIDE_FINITE = "pre_decide_finite"
STAGE_DECIDE_TURN = "decide_turn"
STAGE_FRONT_DOOR_DELIVERY = "front_door_delivery"
STAGE_ACTIVE_FLOW_CONTINUE = "active_flow_continue"
STAGE_SURFACE_READ = "surface_read"
STAGE_ORCHESTRATOR = "orchestrator"


@dataclass(frozen=True)
class DetourDeliveryRow:
    """One row in the capability detour delivery-order table."""

    detour_id: str
    """Stable id matching ``dispatch=`` in ``_code_owned_dispatch_routing``."""

    timing: str
    """``pre_decide`` | ``post_decide_front_door`` | ``post_decide_active_flow``."""

    runs_after: str
    """Prior stage or handler this detour follows in the host's turn handler."""

    runs_before: str
    """Next stage this detour must precede (load-bearing)."""

    suppresses_labels: tuple[str, ...]
    """Router / plan labels this detour must clear or beat on the same turn."""

    authority_module: str
    """Code owner for cognition overrides (router authority or shape gate)."""





def is_front_door_detour_kind(kind: str | None) -> bool:
    return (kind or "").strip().lower() in front_door_detour_kinds()


def _decision_discovery_kind() -> str:
    """The front-door kind the turn's decision names, or ``""``.

    ``orient`` names its focus (``orientation`` included); ``choose_path`` is
    the intent-clarify door. Any other act names none. No decision → ``""``.
    """
    try:
        from conversation_control_plane.turn_decision_contract import (
            act_role,
            decision_topic,
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return ""
    if d is None:
        return ""
    if act_role(d.act) == "orient":
        return decision_topic(d.act, d.slots or {})
    if d.act == "choose_path":
        return "intent_clarify"
    return ""


def _discovery_kind_candidates(
    *,
    discovery: dict[str, str] | None = None,
    plan: Any = None,
) -> list[str]:
    out: list[str] = []
    if plan is not None:
        out.append(str(getattr(plan, "discovery_kind", None) or ""))
    if isinstance(discovery, dict):
        out.append(str(discovery.get("kind") or ""))
    out.append(_decision_discovery_kind())
    return out



ACTION_EXCLUSIVE_OWNERS = _tables.declare("delivery.action_exclusive_owners", _tables.SET,
    'Delivery owners that hold an action in progress; a front-door detour never supersedes them.',
)


@dataclass(frozen=True)
class ExclusiveTurnOwner:
    """Single delivery owner for one user turn after authority sealing."""

    owner_id: str
    reason: str = ""


#: The ``product_concept_kind`` that means "a question about the product",
#: routed to ``concept_gate`` rather than to a how-to overview. Registered in
#: ``turn_decision_contract.CONCEPT_KINDS``.
PRODUCT_KNOWLEDGE_KIND = "product_knowledge"


_OWNER_BY_ACT = _tables.declare("delivery.owner_by_act", _tables.MAP,
    'Decided act -> the delivery owner that answers it (default: the front door).',
)


def turn_owner_from_decision(decision: Any, *, active_task: Any = None) -> ExclusiveTurnOwner:
    """The turn's delivery owner, read off its one ``ResolvedTurnDecision``.

    ``continue`` belongs to the open task — its kind's owner from
    ``KIND_TO_EXCLUSIVE_OWNER`` (the same table the sole-continue contract
    uses). Every other act names its own owner. ``explain`` splits on the
    decision's concept kind exactly as packaging does: a product question is
    ``concept_gate``, a how-to overview is ``product_concept``.
    """
    act = str(getattr(decision, "act", "") or "")
    slots = dict(getattr(decision, "slots", None) or {})
    if act == "continue":
        kind = ""
        if isinstance(active_task, dict):
            kind = str(active_task.get("kind") or "").strip()
        try:
            from conversation_control_plane.task_pin_contract import (
                KIND_TO_EXCLUSIVE_OWNER,
            )

            owner = KIND_TO_EXCLUSIVE_OWNER.get(kind, "")
        except Exception:  # noqa: BLE001
            owner = ""
        return ExclusiveTurnOwner(owner or "default", f"decision:continue kind={kind or '-'}")
    from conversation_control_plane.turn_decision_contract import act_role, decision_topic

    role = act_role(act)
    if role == "explain":
        concept = decision_topic(act, slots)
        if concept in GLOSSARY_CONCEPT_KINDS:
            return ExclusiveTurnOwner("concept_gate", f"decision:{act} {concept}")
        return ExclusiveTurnOwner("product_concept", f"decision:{act} {concept}")
    if role == "orient":
        # The focus's owner is declared once, in the host's focus-owner table.
        focus = decision_topic(act, slots)
        owner = ORIENT_FOCUS_OWNERS.get(focus.strip().lower()) or "discovery"
        return ExclusiveTurnOwner(owner, f"decision:{act} {focus}")
    return ExclusiveTurnOwner(_OWNER_BY_ACT.get(act, "default"), f"decision:{act}")


# ``select_exclusive_turn_owner`` and its unguarded cascade are deleted.
# They re-picked the delivery owner from legacy router labels and free text
# (a second decider over a projection of the decision); the owner is read off
# the decision by ``turn_owner_from_decision``. Their private helpers
# (``_observe_declared_priority``, ``sole_continue_blocks_concept_gate_owner``)
# went with them.


def exclusive_owner_allows_front_door_discovery(owner: ExclusiveTurnOwner | str) -> bool:
    oid = owner.owner_id if isinstance(owner, ExclusiveTurnOwner) else str(owner)
    return oid == "discovery"


def exclusive_owner_allows_concept_gate(owner: ExclusiveTurnOwner | str) -> bool:
    """Concept gate only when it *is* the exclusive owner.

    Action sole-continue owners (the draft stream and the host's other action
    kinds) never allow packaging. ``default`` also refuses — a residual path,
    not a concept answer.
    """
    oid = owner.owner_id if isinstance(owner, ExclusiveTurnOwner) else str(owner)
    return oid == "concept_gate"


def exclusive_owner_allows_product_concept(owner: ExclusiveTurnOwner | str) -> bool:
    oid = owner.owner_id if isinstance(owner, ExclusiveTurnOwner) else str(owner)
    return oid == "product_concept"


def front_door_detour_supersedes_active_flow(
    *,
    discovery: dict[str, str] | None = None,
    plan: Any = None,
) -> bool:
    """True when a router-owned front-door detour must beat an active guided flow.

    Action exclusive owners (the draft stream, surfaces, specialists) never yield
    to discovery — seals the multi-winner race.

    Composed ``product_concept`` / ``concept_gate`` / ``default`` also never
    yield: leftover ``intent_clarify`` on a stale discovery dict must not
    steal a concept answer. Only owner ``discovery`` may
    supersede via the front door.

    The owner is the turn's decision (``turn_owner_from_decision``);
    the ``unified_signal=`` legacy parameter is gone.
    """
    try:
        from conversation_control_plane.turn_decision_contract import (
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        d = None
    if d is not None:
        owner = turn_owner_from_decision(d)
        # session_activities owns the orientation read; it is
        # the front-door orientation detour, not an action that holds a flow.
        if owner.owner_id in ACTION_EXCLUSIVE_OWNERS and owner.owner_id != "session_activities":
            return False
        if owner.owner_id in ("product_concept", "concept_gate", "default"):
            return False
    return any(
        is_front_door_detour_kind(k)
        for k in _discovery_kind_candidates(discovery=discovery, plan=plan)
    )


def discovery_detour_supersedes_active_flow(
    *,
    discovery: dict[str, str] | None = None,
    plan: Any = None,
) -> bool:
    """Facade name for execute-layer guards — includes orientation detours.

    Adopters may import from ``dispatch_phase.discovery_detour_supersedes_active_flow``
    or this module; both delegate to ``front_door_detour_supersedes_active_flow``.
    """
    return front_door_detour_supersedes_active_flow(
        discovery=discovery,
        plan=plan,
    )


def plan_owns_front_door_delivery(plan: Any = None) -> bool:
    """True when ``decide_turn`` opened or detoured for a front-door delivery."""
    if plan is None:
        return False
    mode = str(getattr(plan, "mode", None) or "").strip().lower()
    dk = str(getattr(plan, "discovery_kind", None) or "none").strip().lower()
    return mode in ("discovery", "detour") and is_front_door_detour_kind(dk)


def active_flow_handler_must_yield(
    *,
    plan: Any = None,
    discovery: dict[str, str] | None = None,
) -> bool:
    """Recipe for ledger-first / gate handlers: yield to front-door delivery."""
    return (
        plan_owns_front_door_delivery(plan)
        or front_door_detour_supersedes_active_flow(
            discovery=discovery,
            plan=plan,
        )
    )


__all__ = [
    "DetourDeliveryRow",
    "FRONT_DOOR_DETOUR_KINDS",  # noqa: F822 — module __getattr__ (read from the host)
    "STAGE_ACTIVE_FLOW_CONTINUE",
    "STAGE_DECIDE_TURN",
    "STAGE_FRONT_DOOR_DELIVERY",
    "STAGE_ORCHESTRATOR",
    "STAGE_PRE_DECIDE_FINITE",
    "STAGE_SURFACE_READ",
    "active_flow_handler_must_yield",
    "discovery_detour_supersedes_active_flow",
    "front_door_detour_supersedes_active_flow",
    "is_front_door_detour_kind",
    "plan_owns_front_door_delivery",
    "turn_owner_from_decision",
    "ExclusiveTurnOwner",
    "ACTION_EXCLUSIVE_OWNERS",
    "exclusive_owner_allows_concept_gate",
    "exclusive_owner_allows_front_door_discovery",
    "exclusive_owner_allows_product_concept",
]