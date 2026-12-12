"""The agents a host registers: who they are, what they are called, and what they own.

The kernel ships no agents. A host registers one ``AgentSpec`` per agent at start-up,
exactly one of them the **front door**: the agent that owns a turn no other agent owns.
The kernel's agent tables (``contract.AGENT_REGISTRY``, ``canonical_agent``, the classifier
labels, the kind an agent's work is tracked under) are read from these registrations.

    from conversation_control_plane.agent_spec import AgentSpec, register_agents

    register_agents([
        AgentSpec("assistant", front_door=True, aliases=("help desk",)),
        AgentSpec("planner", handler="myapp.planner.Planner", owns_kind="plan"),
    ])
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    """One agent, as the host declares it.

    ``id``            the canonical agent id stored in the ledger
    ``aliases``       loose labels that name it (matched case-insensitively); the id always does
    ``handler``       an opaque reference the host resolves to the object that handles a turn;
                      an agent with a handler can be delegated to
    ``front_door``    the agent that owns a turn no other agent owns (exactly one)
    ``owns_kind``     the ledger kind this agent's work is tracked under, if any
    ``route_labels``  the classifier labels that name it (default: its id, when delegatable)
    ``specialist``    a live route naming it, while another agent's task is mid-flight, claims a
                      new task (at a gate it never does)
    """

    id: str
    aliases: tuple[str, ...] = ()
    handler: str = ""
    front_door: bool = False
    owns_kind: str = ""
    route_labels: tuple[str, ...] = ()
    specialist: bool = False


class AgentRegistrationError(ValueError):
    """An agent registration is invalid or contradicts one already made."""


#: The registered agents. The kernel ships none; the host registers its own.
AGENTS: dict[str, AgentSpec] = {}
_ALIASES: dict[str, str] = {}

#: A classifier label meaning "no single agent is named"; part of the kernel's vocabulary.
AMBIGUOUS_LABEL = "ambiguous"


def _norm(label: object) -> str:
    return str(label or "").strip().lower()


def register_agents(specs: Iterable[AgentSpec]) -> None:
    """Register the host's agents. Idempotent per spec; a different spec for an id is refused."""
    staged: dict[str, AgentSpec] = {}
    for spec in specs:
        if not isinstance(spec, AgentSpec):
            raise AgentRegistrationError(f"not an AgentSpec: {spec!r}")
        aid = str(spec.id or "").strip()
        if not aid or aid != spec.id:
            raise AgentRegistrationError(f"an agent needs a plain, non-empty id: {spec.id!r}")
        prior = AGENTS.get(aid) or staged.get(aid)
        if prior is not None and prior != spec:
            raise AgentRegistrationError(f"agent {aid!r} is already registered with a different spec")
        staged[aid] = spec
    every = {**AGENTS, **staged}
    doors = sorted(a for a, s in every.items() if s.front_door)
    if len(doors) > 1:
        raise AgentRegistrationError(f"more than one front-door agent: {doors}")
    aliases: dict[str, str] = {}
    for aid, spec in every.items():
        for label in (aid, *spec.aliases):
            key = _norm(label)
            if not key:
                continue
            if aliases.get(key, aid) != aid:
                raise AgentRegistrationError(f"label {label!r} names both {aliases[key]!r} and {aid!r}")
            aliases[key] = aid
    AGENTS.update(staged)
    _ALIASES.clear()
    _ALIASES.update(aliases)


def check_agents() -> None:
    """Fail when no front-door agent is registered (called by ``host.check()``)."""
    if not any(s.front_door for s in AGENTS.values()):
        raise AgentRegistrationError(
            "no front-door agent registered; call "
            "conversation_control_plane.agent_spec.register_agents(...) at start-up")


def _reset_for_tests() -> None:
    AGENTS.clear()
    _ALIASES.clear()


def front_door_agent() -> str:
    """The id of the front-door agent."""
    for aid, spec in AGENTS.items():
        if spec.front_door:
            return aid
    raise AgentRegistrationError("no front-door agent registered")


def canonical_agent_id(label: object) -> str | None:
    """The registered agent a loose label names, or ``None``."""
    return _ALIASES.get(_norm(label))


def agents_owning_kind(kind: str) -> frozenset[str]:
    """The agents whose work is tracked under ``kind``."""
    return frozenset(a for a, s in AGENTS.items() if kind and s.owns_kind == kind)


def kind_owned_by(agent: object) -> str | None:
    """The ledger kind an agent's work is tracked under, or ``None``."""
    spec = AGENTS.get(str(agent or "").strip())
    return spec.owns_kind or None if spec else None


def specialist_agents() -> frozenset[str]:
    """The agents a mid-flight route may divert to (``AgentSpec.specialist``)."""
    return frozenset(aid for aid, spec in AGENTS.items() if spec.specialist)


def route_labels() -> frozenset[str]:
    """Classifier labels that name an agent: the front door, each delegatable agent, and ``ambiguous``."""
    labels = {AMBIGUOUS_LABEL}
    for aid, spec in AGENTS.items():
        if spec.front_door:
            labels.add(aid)
        if spec.handler:
            labels.update(spec.route_labels or (aid,))
    return frozenset(labels)


class _HandlerTable(Mapping):
    """A live mapping agent id -> handler, for the agents that can be delegated to."""

    def _now(self) -> dict[str, str]:
        return {a: s.handler for a, s in AGENTS.items() if s.handler}

    def __getitem__(self, aid: str) -> str:
        spec = AGENTS.get(aid) if isinstance(aid, str) else None
        if spec is None or not spec.handler:
            raise KeyError(aid)
        return spec.handler

    def __iter__(self) -> Iterator[str]:
        return iter(self._now())

    def __len__(self) -> int:
        return len(self._now())

    def __repr__(self) -> str:
        return f"AGENT_REGISTRY({self._now()!r})"


#: agent id -> handler, for every registered agent that can be delegated to.
AGENT_REGISTRY: Mapping[str, str] = _HandlerTable()
