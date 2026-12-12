"""Executable contracts for the conversation control plane.

These types are the single source of truth for what a conversational agent must provide
and what the ledger / decide_turn exchange looks like.

Sibling SDK modules (typed envelopes — import from their modules, not inlined here):

- ``turn_timeout`` — inline POST /chat + SSE turn wall-clock cap + ``chat_turn_timed_out`` error code.
- ``session_staleness`` — idle-thread reorientation gate before acting on stale context.

Conversation Control Plane SDK, created by Bot0.ai. A host plugs its kinds, agents,
tables and answers in through ``host``; see the README.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Optional, Protocol

from conversation_control_plane.host import HOST as _HOST
from conversation_control_plane import agent_spec as _agents
from conversation_control_plane.ledger_keys import (
    CONTROL_KEYS,
    LEDGER_CONTROL_KEYS,
)

# -----------------------------------------------------------------------------
# Task lifecycle (returned by agents; control plane maps to ledger writes)
# -----------------------------------------------------------------------------

class TaskTransition(Enum):
    """Declarative transition reported by a conversational agent on each turn.

    Agents MUST return one of these. They MUST NOT write control keys
    (agent_type, pending_switch, active_task, suspended_tasks, the host's control keys, etc.)
    directly into context_updates. Control keys here are a contract violation.
    """
    BEGIN = "begin"          # Agent is starting a new task (provide phase + pending_ref)
    CONTINUE = "continue"    # Same task continues (possibly new phase/awaiting)
    COMPLETE = "complete"    # Task finished successfully — control plane must release ALL stickiness
    ABANDON = "abandon"      # User explicitly bailed or reset — release ALL stickiness
    NONE = "none"            # Turn had no task semantics (pure Q&A at the front door). Never sticky.


def strip_control_keys(context_updates: Optional[dict]) -> dict:
    """Return a copy of an agent's ``context_updates`` with any control keys
    removed, so control state cannot leak from an agent result.

    Domain keys (an order id, a booking id, and other durable
    user-facing references) pass through untouched. This is the single chokepoint
    that makes "agents emit domain-only updates" enforceable rather than
    aspirational."""
    if not context_updates:
        return {}
    return {k: v for k, v in context_updates.items() if k not in CONTROL_KEYS}


# -----------------------------------------------------------------------------
# Agent contract (what every conversational agent must implement)
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class AgentTurnResult:
    """Return value from a conversational agent's handle_turn (or equivalent).

    answer: The host's normal answer payload (blocks, sources, action, etc.).
            Unchanged from pre-substrate behavior.
    transition: The code-owned lifecycle signal (see TaskTransition).
    phase: Current or new phase name (routing-safe, e.g. "awaiting_name").
    awaiting: What the agent is now waiting for (e.g. "book_title", "switch_confirmation").
    pending_ref: Stable reference to the agent's own durable state
                 (e.g. "pending_order:<conversation id>").
                 The ledger stores only the ref; the agent owns the payload.
    context_updates: DOMAIN-ONLY keys (an order id, a booking id, etc.).
                     MUST NOT contain control keys. The control plane will add
                     ledger-managed keys after processing the transition.
    """
    answer: dict
    transition: TaskTransition
    phase: Optional[str] = None
    awaiting: Optional[str] = None
    pending_ref: Optional[str] = None
    context_updates: dict = field(default_factory=dict)
    # Model A lifecycle fields (optional for backward compatibility).
    task_id: Optional[str] = None
    kind: Optional[str] = None
    payload_patch: Optional[dict] = None
    outcome_reason: Optional[str] = None
    command_id: Optional[str] = None


class ConversationalAgent(Protocol):
    """Uniform interface that every conversational (heavy) agent must satisfy
    so the control plane can coordinate without knowing private shapes.

    agent_id: Stable string used in the ledger and TurnPlan (e.g. "lender").
    task_kind: "bounded" (has natural terminal state, strong capture) or
               "unbounded" (free consultation, weak sticky + short TTL).
    """
    agent_id: str
    task_kind: Literal["bounded", "unbounded"]

    def handle_turn(
        self,
        db: Any,                    # SQLAlchemy Session (kept as Any to avoid import cycles)
        tenant_id: str,
        *,
        query: str,
        history: Optional[list[tuple[str, str]]] = None,
        context: Optional[dict] = None,
        thread_id: Optional[str] = None,
    ) -> AgentTurnResult:
        """Execute one turn. Return declarative result + domain-only updates."""
        ...

    def classify_phase(
        self,
        db: Any,
        tenant_id: str,
        *,
        conversation_id: str,
    ) -> Optional[str]:
        """Return the current phase name from the agent's own durable state, or None if idle.

        Used by the ledger / decide_turn to decide "are we mid-task?" without the
        router re-classifying text. A specialist with a pending store reads its
        phase from that store.
        """
        ...

    def resolve_pending(
        self,
        db: Any,
        tenant_id: str,
        pending_ref: str,
    ) -> "PendingResolution":
        """Given a pending_ref the ledger previously stored, return whether the
        underlying agent-owned state still exists and is usable for resume.

        status:
          "exists"  — state is present and fresh enough
          "stale"   — state exists but is past the agent's own TTL / idle horizon
          "missing" — state was promoted, deleted, or expired

        summary: Small, routing-safe human string (e.g. "awaiting the book's title").
                 Never leaks full task details.
        """
        ...


@dataclass(frozen=True)
class PendingResolution:
    status: Literal["exists", "stale", "missing"]
    summary: Optional[str] = None


# -----------------------------------------------------------------------------
# Control-plane exchange types (TurnPlan is the output of decide_turn)
# -----------------------------------------------------------------------------

def ledger_kind_for_agent(agent: str | None) -> str | None:
    """Typed ``active_task.kind`` for agents that own a ledger-tracked sub-flow (``AgentSpec.owns_kind``)."""
    return _agents.kind_owned_by(agent)


@dataclass(frozen=True)
class ActiveTask:
    """Coarse view of the foreground task (what the ledger stores for routing)."""
    agent: str                    # e.g. "lender"
    phase: str
    awaiting: Optional[str] = None
    pending_ref: Optional[str] = None
    started_at: Optional[str] = None
    # Ledger-tracked-task tier: `kind` names a sub-flow the
    # agent owns (e.g. "loan"); `payload` is its conversation-scoped state (e.g.
    # the current draft) — carried in the LEDGER, not ad-hoc context flags.
    # Payload must stay small (pins/gates only) — never large artifacts.
    kind: Optional[str] = None
    payload: Optional[dict] = None
    # Immutable task *instance* identity (resume/complete by id, not agent alone).
    task_id: Optional[str] = None


@dataclass(frozen=True)
class TaskTransitionRequest:
    """Declarative lifecycle command from a specialist (Model A command surface).

    Prefer this over loose kwargs when wiring new agents. ``task_id`` is required
    for CONTINUE/COMPLETE/ABANDON once the task was begun with an id.
    """
    transition: TaskTransition
    task_id: Optional[str] = None
    kind: Optional[str] = None
    phase: Optional[str] = None
    awaiting: Optional[str] = None
    pending_ref: Optional[str] = None
    payload_patch: Optional[dict] = None
    outcome_reason: Optional[str] = None
    command_id: Optional[str] = None
    expected_version: Optional[int] = None


@dataclass(frozen=True)
class PendingSwitch:
    """Server-authored pending agent-switch confirmation state."""
    from_agent: str
    to_agent: str
    original_message: str
    source_message_id: Optional[str] = None
    requested_at: Optional[str] = None
    decision_id: Optional[str] = None
    control_revision: int = 0
    task_text: Optional[str] = None


class ControlAct(str, Enum):
    """Closed control-plane act set for a user turn."""

    NONE = "none"
    HANDOFF = "handoff"
    STAY = "stay"
    RESUME = "resume"
    ABANDON = "abandon"
    NEW_CHAT = "new_chat"


@dataclass(frozen=True)
class ConversationTurnEnvelope:
    """Validated separation between conversation control and domain work.

    ``task_text`` is the only text a domain agent may receive after a handoff.
    A null value means the turn is control-only and MUST be consumed without
    invoking a domain executor.
    """

    schema_version: int
    source_message_id: Optional[str]
    control_act: ControlAct
    target_agent: Optional[str]
    task_text: Optional[str]
    decision_id: str
    control_revision: int
    confidence: float = 0.0
    source: str = "classifier"


@dataclass(frozen=True)
class ActiveAgentProjection:
    """Server-owned projection of who owns the conversation's next turn."""

    active_agent_type: str
    response_agent_type: Optional[str]
    control_revision: int
    pending_target_agent_type: Optional[str] = None

    def to_dict(self) -> dict[str, object]:
        return {
            "active_agent_type": self.active_agent_type,
            "response_agent_type": self.response_agent_type,
            "control_revision": self.control_revision,
            "pending_target_agent_type": self.pending_target_agent_type,
        }


@dataclass(frozen=True)
class TurnPlan:
    """The single decision the control plane returns for a turn.

    This replaces ad-hoc routing and sticky checks in the host.
    """
    agent: str                    # who should handle this turn
    mode: str                     # "active_task" | "resume" | "detour" | "switch_confirm"
                                  # | "fresh" | "command" | "discovery"
    task: Optional[ActiveTask] = None
    reason: str = ""              # Observability trace (why this decision)
    discovery_kind: str = "none"


@dataclass(frozen=True)
class DecisionEnvelope:
    """The authoritative control decision for one user turn, carried across the
    queue boundary so the worker honors it instead of minting a second one.

    Lightweight + JSON-serializable: it embeds the resolved ``TurnPlan`` plus the
    source-message identity and the ledger ``control_revision`` it was issued
    against, so a worker can detect a *stale* decision (the ledger moved, or the
    message changed) before executing — without re-deriving lifecycle from the
    transcript. ``decision_id`` is the idempotency key (enforced at journal when
    present as command_id).
    """
    decision_id: str
    conversation_id: str
    tenant_id: str
    source_message_id: Optional[str]
    source_message_hash: Optional[str]
    control_revision: int
    issued_at: str
    issued_by: str
    turn_plan: TurnPlan
    # Schema for lossless queue round-trip (kind/payload/discovery must survive).
    schema_version: int = 2

    def to_dict(self) -> dict:
        tp = self.turn_plan
        task = tp.task
        return {
            "schema_version": self.schema_version,
            "decision_id": self.decision_id,
            "conversation_id": self.conversation_id,
            "tenant_id": self.tenant_id,
            "source_message_id": self.source_message_id,
            "source_message_hash": self.source_message_hash,
            "control_revision": self.control_revision,
            "issued_at": self.issued_at,
            "issued_by": self.issued_by,
            "turn_plan": {
                "agent": tp.agent,
                "mode": tp.mode,
                "reason": tp.reason,
                "discovery_kind": tp.discovery_kind,
                "task": (
                    {
                        "agent": task.agent,
                        "phase": task.phase,
                        "awaiting": task.awaiting,
                        "pending_ref": task.pending_ref,
                        "started_at": task.started_at,
                        "kind": task.kind,
                        "payload": task.payload,
                        "task_id": task.task_id,
                    }
                    if task else None
                ),
            },
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DecisionEnvelope":
        tp = (d or {}).get("turn_plan") or {}
        task_d = tp.get("task")
        task = (
            ActiveTask(
                agent=task_d.get("agent", ""),
                phase=task_d.get("phase", ""),
                awaiting=task_d.get("awaiting"),
                pending_ref=task_d.get("pending_ref"),
                started_at=task_d.get("started_at"),
                kind=task_d.get("kind"),
                payload=task_d.get("payload") if isinstance(task_d.get("payload"), dict) else None,
                task_id=task_d.get("task_id"),
            )
            if isinstance(task_d, dict) else None
        )
        return cls(
            decision_id=d.get("decision_id", ""),
            conversation_id=d.get("conversation_id", ""),
            tenant_id=d.get("tenant_id", ""),
            source_message_id=d.get("source_message_id"),
            source_message_hash=d.get("source_message_hash"),
            control_revision=int(d.get("control_revision") or 0),
            issued_at=d.get("issued_at", ""),
            issued_by=d.get("issued_by", ""),
            schema_version=int(d.get("schema_version") or 1),
            turn_plan=TurnPlan(
                agent=tp["agent"] if "agent" in tp else front_door_agent(),
                mode=tp.get("mode", "fresh"),
                task=task,
                reason=tp.get("reason", ""),
                discovery_kind=str(tp.get("discovery_kind") or "none"),
            ),
        )


# Full conversation control snapshot (what gets stored in context + surfaced to admin).
@dataclass(frozen=True)
class ControlState:
    agent_type: Optional[str] = None          # summary / display cache (the ledger is the truth)
    pending_switch: Optional[PendingSwitch] = None
    active_task: Optional[ActiveTask] = None
    suspended_tasks: list[ActiveTask] = field(default_factory=list)
    # The durable orchestrator plan (active multi-task decomposition)
    plan: Optional[dict] = None


# Agents. The host registers them (``agent_spec.register_agents``); these read the
# registrations. These are the internal control-plane agents, not a marketplace catalog.
# -----------------------------------------------------------------------------
#: agent id -> handler, for every registered agent that can be delegated to (live).
AGENT_REGISTRY = _agents.AGENT_REGISTRY


def front_door_agent() -> str:
    """The agent that owns a turn no other agent owns."""
    return _agents.front_door_agent()


def canonical_agent(value: object) -> Optional[str]:
    """Canonical agent_id for a loose label, or None if no registered agent has it.
    Callers that want passthrough for unknowns use ``canonical_agent(x) or x``."""
    return _agents.canonical_agent_id(value)


def canonical_agent_ids() -> set[str]:
    """The ids of every registered agent."""
    return set(_agents.AGENTS)


def delegatable_agent_ids() -> frozenset[str]:
    """The agents that can be delegated to (registered with a handler)."""
    return frozenset(AGENT_REGISTRY.keys())


def agents_owning_kind(kind: str) -> frozenset[str]:
    """The agents whose work is tracked under ``kind``."""
    return _agents.agents_owning_kind(kind)


def registry_route_intent_labels() -> frozenset[str]:
    """Route-classifier labels that name a registered agent, plus the front door and ``ambiguous``."""
    return _agents.route_labels()


def get_registered_agent(agent_id: str) -> str | None:
    """Return the module/class path for a registered conversational agent, or None."""
    if not agent_id:
        return None
    aid = canonical_agent(agent_id) or agent_id.lower()
    return AGENT_REGISTRY.get(aid)

# The host resolves an agent to an object that implements the Protocol (``handle_turn``).

def resolve_conversational_agent(agent_id: str, db: Any, tenant_id: str) -> Any:
    """Resolve a registered agent to an object with handle_turn (and other protocol methods).

    Returns something that can be called as agent.handle_turn(db, tenant_id, query=..., ... ) -> AgentTurnResult.
    The host answers through ``agents.resolve_conversational_agent``.
    """
    return _HOST.agents.resolve_conversational_agent(agent_id, db, tenant_id)
