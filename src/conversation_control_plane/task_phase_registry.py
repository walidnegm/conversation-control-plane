"""Registered task phase/kind contracts — validate ledger sub-state at write time.

Guards keyed on ``active_task.kind`` or ``phase`` must not read fields agents never
set. ``begin_task`` / ``update_phase`` auto-fill required ``kind`` values and emit
``task_phase_invalid`` when phase/awaiting fall outside the registered envelope.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from conversation_control_plane import tables as _tables
from conversation_control_plane.contract import ledger_kind_for_agent

CODE_TASK_PHASE_INVALID = "task_phase_invalid"


class TaskPhaseInvalidError(Exception):
    """Raised when begin_task/update_phase would persist an unregistered phase/awaiting.

    Model A / production-grade: invalid phase is **reject**, not log-and-persist.
    """

    def __init__(
        self,
        message: str,
        *,
        agent: str = "",
        kind: str | None = None,
        phase: str = "",
        awaiting: str | None = None,
    ) -> None:
        self.code = CODE_TASK_PHASE_INVALID
        self.agent = agent
        self.kind = kind
        self.phase = phase
        self.awaiting = awaiting
        super().__init__(message or "task_phase_invalid")


@dataclass(frozen=True)
class TaskPhaseValidation:
    ok: bool
    code: str | None = None
    message: str | None = None
    normalized_kind: str | None = None


@dataclass(frozen=True)
class PhaseEnvelope:
    """The phases (and awaitings) a task of one agent and kind may be in."""

    #: The phases a task may be in.
    phases: frozenset[str]
    #: The awaitings a task may carry; None means awaiting is not validated.
    awaitings: frozenset[str] | None = None


_PhaseEnvelope = PhaseEnvelope


_REGISTRY = _tables.declare("phases.envelopes_by_agent", _tables.MAP,
    'Agent -> {kind (or None): PhaseEnvelope}: the phases and awaitings a task of that agent and kind may be in.',
)


def required_kind_for_agent(agent: str | None) -> str | None:
    """Return the ledger ``kind`` specialists must carry, or None if optional."""
    return ledger_kind_for_agent(agent)


def normalize_task_fields(
    *,
    agent: str,
    phase: str,
    awaiting: str | None,
    kind: str | None,
) -> TaskPhaseValidation:
    """Auto-fill required kind and validate phase/awaiting against the registry."""
    agent_key = (agent or "").strip()
    phase_key = (phase or "").strip()
    if not agent_key or not phase_key:
        return TaskPhaseValidation(
            ok=False,
            code=CODE_TASK_PHASE_INVALID,
            message="active_task requires agent and phase",
        )

    required = required_kind_for_agent(agent_key)
    normalized_kind = (kind or "").strip() or None
    if required and not normalized_kind:
        normalized_kind = required

    agent_rows = _REGISTRY.get(agent_key)
    if not agent_rows:
        return TaskPhaseValidation(ok=True, normalized_kind=normalized_kind)

    envelope = agent_rows.get(normalized_kind) or agent_rows.get(None)
    if envelope is None:
        return TaskPhaseValidation(
            ok=False,
            code=CODE_TASK_PHASE_INVALID,
            message=f"unregistered kind={normalized_kind!r} for agent={agent_key}",
            normalized_kind=normalized_kind,
        )

    if phase_key not in envelope.phases:
        return TaskPhaseValidation(
            ok=False,
            code=CODE_TASK_PHASE_INVALID,
            message=(
                f"phase={phase_key!r} not in registered phases for "
                f"{agent_key}/{normalized_kind or 'default'}"
            ),
            normalized_kind=normalized_kind,
        )

    awaiting_key = (awaiting or "").strip() or None
    if (
        envelope.awaitings is not None
        and awaiting_key is not None
        and awaiting_key not in envelope.awaitings
    ):
        return TaskPhaseValidation(
            ok=False,
            code=CODE_TASK_PHASE_INVALID,
            message=(
                f"awaiting={awaiting_key!r} not in registered awaitings for "
                f"{agent_key}/{normalized_kind or 'default'}"
            ),
            normalized_kind=normalized_kind,
        )

    return TaskPhaseValidation(ok=True, normalized_kind=normalized_kind)


def require_valid_task_fields(
    *,
    agent: str,
    phase: str,
    awaiting: str | None,
    kind: str | None,
) -> TaskPhaseValidation:
    """Validate phase/awaiting and raise :class:`TaskPhaseInvalidError` on failure."""
    validation = normalize_task_fields(
        agent=agent, phase=phase, awaiting=awaiting, kind=kind,
    )
    if not validation.ok:
        raise TaskPhaseInvalidError(
            validation.message or "task_phase_invalid",
            agent=agent,
            kind=validation.normalized_kind or kind,
            phase=phase,
            awaiting=awaiting,
        )
    return validation


def active_task_from_ledger(context: dict | None) -> dict[str, Any]:
    """Return ``active_task`` from context — sole routing authority for foreground agent."""
    if not isinstance(context, dict):
        return {}
    active = context.get("active_task")
    return active if isinstance(active, dict) else {}


def ledger_foreground_agent(context: dict | None) -> str:
    """Foreground specialist id from ledger only (never ``context.agent_type`` mirror)."""
    return str(active_task_from_ledger(context).get("agent") or "").strip()


__all__ = [
    "CODE_TASK_PHASE_INVALID",
    "active_task_from_ledger",
    "ledger_foreground_agent",
    "normalize_task_fields",
    "required_kind_for_agent",
]