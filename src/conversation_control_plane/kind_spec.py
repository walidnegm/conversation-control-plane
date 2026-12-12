"""Kinds of work: the declaration a host registers for each kind its ledger tracks.

A kind is not a free string. A host declares each kind of work it runs (its phases, the
phases where an entity is still being resolved, the phases where continuing owns the turn,
the ``continue`` meanings its step reads, what follows its completion) as a
:class:`KindSpec`, and registers them at start-up::

    from conversation_control_plane import kind_spec

    kind_spec.register_kinds([KindSpec(kind="intake", owner_agent="assistant",
                                       phases=frozenset({"collecting", "complete"}), ...)])

The kernel ships no kinds. Every table the kernel reads by kind (``KIND_REGISTRY``,
``SOLE_CONTINUE_KINDS``, the phase tables, the continue-meaning tables, what follows a
completion) is a live view over what the host registered, so a module that imported one of
them before registration still sees the registered kinds.

Registration is validated and idempotent: the same spec again is a no-op; a different spec
for a kind already registered is refused. ``host.check()`` fails when no kind is registered.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Set
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from conversation_control_plane import tables as _tables


@dataclass(frozen=True)
class WhatFollows:
    """What follows one kind's completion: the next-step edges it may arm, or a stated end."""

    #: Edge ids the host's next-step table knows; completing the kind should arm one of them.
    edges: tuple[str, ...] = ()
    #: Why nothing follows, in words — required when ``edges`` is empty.
    end: str = ""


@dataclass(frozen=True)
class KindSpec:
    """The full declaration of one kind of work."""

    #: The kind's name as the ledger stores it in ``active_task.kind``.
    kind: str
    #: The agent whose task this kind is; the ledger records it on the task.
    owner_agent: str
    #: Every phase a task of this kind may be in.
    phases: frozenset[str]
    #: Phases where an entity named by the user is still being resolved.
    entity_resolve_phases: frozenset[str] = field(default_factory=frozenset)
    #: Phases in which a ``continue`` belongs to this kind's step.
    continue_phases: frozenset[str] = field(default_factory=frozenset)
    #: The ``continue`` meanings this kind's step reads, beyond HOST_CONTINUE_MEANINGS.
    continue_meanings: frozenset[str] = field(default_factory=frozenset)
    #: ``module:function`` that reads the raw text itself; such a kind receives every meaning.
    continue_interpreter: str = ""
    #: False while the host has not yet traced which meanings the step reads: the boundary
    #: does not limit the kind until it is audited.
    continue_audited: bool = True
    #: ``module:function`` returning the open card's blocks (taking the ledger context), so a
    #: question the step cannot answer leaves the person on that card.
    open_card: str = ""
    #: True when the kind owns follow-up turns until a detour, a new task or completion.
    sole_continue: bool = True
    #: What follows its completion; None when the host has not declared it.
    what_follows: Optional[WhatFollows] = None
    #: True when the front door hosts the kind and the turn's relative intent, as perceived,
    #: decides it: abandon completes it, a confident detour leaves it open, a new task falls
    #: through to Switch/Stay, anything else continues it.
    perceived_continuation: bool = False
    #: Decision acts that open this kind: continue it when it is open, otherwise supersede the
    #: open task and begin it at ``open_phase``.
    opened_by_acts: frozenset[str] = field(default_factory=frozenset)
    #: Continue meanings that open this kind the same way (each also one it reads).
    opened_by_meanings: frozenset[str] = field(default_factory=frozenset)
    #: The phase it is opened at; required when anything opens it.
    open_phase: str = ""
    #: A draft kind names the kind its work is committed to and the agent that opens it there
    #: (several agents may own the successor). A host has at most one such draft stream.
    commits_to: str = ""
    committed_by: str = ""
    #: The prefix of the kind's pending reference: ``<prefix>:<conversation id>``.
    pending_ref_prefix: str = ""
    #: Live route intents that name this kind's work.
    route_intents: frozenset[str] = field(default_factory=frozenset)
    #: A decided draft act that names another owner leaves this kind outright (no Switch/Stay).
    left_by_draft_act: bool = False
    #: Surface reads the host delivers while this kind is open: neither an answer to its
    #: open question nor a competing start.
    yields_to_reads: frozenset[str] = field(default_factory=frozenset)


# ---------------------------------------------------------------------------
# A continue meaning needs a reader.
# The decision hands the open kind a ``continue`` with a meaning. A kind declares which
# meanings its step reads (or names the interpreter that reads the raw text itself); the
# boundary passes those and asks about any other, so no step silently absorbs a meaning it
# never reads.
# ---------------------------------------------------------------------------

#: Meanings the host handles for every open kind, whatever the step.
HOST_CONTINUE_MEANINGS: frozenset[str] = frozenset({
    # The default, and what every step does when nothing narrower applies.
    "advance",
    # Fail-soft: the step re-reads the text itself.
    "unclear",
    # Answered by the pending-switch handler when a switch is armed.
    "accept_switch",
    "decline_switch",
})


class KindRegistrationError(ValueError):
    """A kind registration is invalid or contradicts one already made."""


#: The registered kinds. The kernel ships none; the host registers its own.
KIND_REGISTRY: dict[str, KindSpec] = {}


def register_kinds(specs: Iterable[KindSpec]) -> None:
    """Register the host's kinds. Idempotent per spec; a different spec for a kind is refused."""
    staged: dict[str, KindSpec] = {}
    for spec in specs:
        if not isinstance(spec, KindSpec):
            raise KindRegistrationError(f"not a KindSpec: {spec!r}")
        name = str(spec.kind or "").strip()
        if not name or name != spec.kind:
            raise KindRegistrationError(f"a kind needs a plain, non-empty name: {spec.kind!r}")
        prior = KIND_REGISTRY.get(name) or staged.get(name)
        if prior is not None and prior != spec:
            raise KindRegistrationError(f"kind {name!r} is already registered with a different spec")
        if spec.what_follows is not None and not spec.what_follows.edges and not spec.what_follows.end:
            raise KindRegistrationError(f"kind {name!r}: what_follows names no edge and states no end")
        if spec.opened_by_acts or spec.opened_by_meanings:
            if spec.open_phase not in spec.phases:
                raise KindRegistrationError(
                    f"kind {name!r}: opened by an act or meaning, so open_phase must be one of its phases")
            for other in [*KIND_REGISTRY.values(), *staged.values()]:
                if other.kind == name:
                    continue
                shared = (spec.opened_by_acts & other.opened_by_acts) | (
                    spec.opened_by_meanings & other.opened_by_meanings)
                if shared:
                    raise KindRegistrationError(
                        f"kind {name!r}: {sorted(shared)} already open kind {other.kind!r}")
        if spec.commits_to:
            if not spec.committed_by:
                raise KindRegistrationError(
                    f"kind {name!r}: commits to {spec.commits_to!r} but names no agent to commit it")
            for other in [*KIND_REGISTRY.values(), *staged.values()]:
                if other.kind != name and other.commits_to:
                    raise KindRegistrationError(
                        f"kind {name!r}: {other.kind!r} is already the draft stream; a host has one")
        staged[name] = spec
    KIND_REGISTRY.update(staged)


def draft_stream() -> tuple[str, str, str]:
    """(draft kind, successor kind, committing agent); empty strings when the host declares none."""
    for spec in KIND_REGISTRY.values():
        if spec.commits_to:
            return spec.kind, spec.commits_to, spec.committed_by
    return "", "", ""


DRAFT_PAYLOAD_KEYS = _tables.declare("draft.payload_keys", _tables.MAP,
    "Role -> the draft payload key the host stores it under: 'topic' (what the draft is about) and "
    "'seed_kind' (how the draft was seeded). A role with no key is not written.",
)


def draft_payload_key(role: str) -> str:
    """The draft payload key the host stores ``role`` under; "" when it declares none."""
    return str(DRAFT_PAYLOAD_KEYS.get(role) or "")


def pending_ref_for(kind: str, conversation_id: str | None) -> str | None:
    """The pending reference a task of ``kind`` carries in this conversation, if it declares one."""
    spec = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
    if spec is None or not spec.pending_ref_prefix or not conversation_id:
        return None
    return f"{spec.pending_ref_prefix}:{conversation_id}"


def kind_yields_to_read(kind: str | None, read: str | None) -> bool:
    """True when the open ``kind`` lets the host deliver the surface read ``read``."""
    spec = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
    return bool(spec is not None and read and read in spec.yields_to_reads)


def kind_opened_by(act: str | None, meaning: str | None = None) -> Optional[KindSpec]:
    """The registered kind a decision act (or a continue meaning) opens, if any."""
    for spec in KIND_REGISTRY.values():
        if (act and act in spec.opened_by_acts) or (meaning and meaning in spec.opened_by_meanings):
            return spec
    return None


def registered_kinds() -> frozenset[str]:
    return frozenset(KIND_REGISTRY)


def check_kinds() -> None:
    """Fail when no kind is registered (called by ``host.check()``)."""
    if not KIND_REGISTRY:
        raise KindRegistrationError(
            "no kinds registered; call conversation_control_plane.kind_spec.register_kinds(...) at start-up")
    draft, successor, _ = draft_stream()
    if draft and successor not in KIND_REGISTRY:
        raise KindRegistrationError(f"draft kind {draft!r} commits to {successor!r}, which is not registered")


def _reset_for_tests() -> None:
    KIND_REGISTRY.clear()


class _KindSet(Set):
    """A live set of registered kinds whose spec satisfies ``keep``."""

    def __init__(self, keep: Callable[[KindSpec], bool]) -> None:
        self._keep = keep

    def _now(self) -> frozenset[str]:
        return frozenset(k for k, s in KIND_REGISTRY.items() if self._keep(s))

    def __contains__(self, kind: object) -> bool:
        s = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
        return s is not None and self._keep(s)

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(self._now()))

    def __len__(self) -> int:
        return len(self._now())

    @classmethod
    def _from_iterable(cls, it: Iterable[str]) -> frozenset[str]:
        return frozenset(it)

    def __hash__(self) -> int:
        return hash(self._now())

    def __repr__(self) -> str:
        return f"frozenset({sorted(self._now())!r})"


class _KindTable(Mapping):
    """A live mapping kind -> one field of its spec, for the kinds where the field is set."""

    def __init__(self, read: Callable[[KindSpec], Any]) -> None:
        self._read = read

    def __getitem__(self, kind: str) -> Any:
        s = KIND_REGISTRY.get(kind) if isinstance(kind, str) else None
        v = self._read(s) if s is not None else None
        if not v:
            raise KeyError(kind)
        return v

    def __iter__(self) -> Iterator[str]:
        return iter([k for k, s in KIND_REGISTRY.items() if self._read(s)])

    def __len__(self) -> int:
        return sum(1 for s in KIND_REGISTRY.values() if self._read(s))

    def __repr__(self) -> str:
        return repr(dict(self))


#: Kinds that own follow-up turns until a detour, a new task or completion.
SOLE_CONTINUE_KINDS: Set = _KindSet(lambda s: s.sole_continue)
#: Phases where entity resolve or pick is still allowed, by kind.
ENTITY_RESOLVE_PHASES_BY_KIND: Mapping[str, frozenset[str]] = _KindTable(lambda s: s.entity_resolve_phases)
#: Phases where continuing owns the turn (no entity re-resolve), by kind.
CONTINUE_PHASES_BY_KIND: Mapping[str, frozenset[str]] = _KindTable(lambda s: s.continue_phases)
#: The meanings each kind's step reads, beyond HOST_CONTINUE_MEANINGS.
KIND_CONTINUE_MEANINGS: Mapping[str, frozenset[str]] = _KindTable(lambda s: s.continue_meanings)
#: Kinds whose step reads the raw text itself (``module:function``).
KIND_CONTINUE_INTERPRETERS: Mapping[str, str] = _KindTable(lambda s: s.continue_interpreter)
#: Kinds whose step has not been traced yet; the boundary does not limit them.
KIND_CONTINUE_UNAUDITED: Set = _KindSet(lambda s: not s.continue_audited)
#: How each enforced kind's open card is shown again (``module:function``).
KIND_OPEN_CARD: Mapping[str, str] = _KindTable(lambda s: s.open_card)
#: What follows each kind's completion.
KIND_WHAT_FOLLOWS: Mapping[str, WhatFollows] = _KindTable(lambda s: s.what_follows)


def open_card_blocks(kind: str | None, context: Any) -> list[dict[str, Any]]:
    """The open step's card for ``kind``, or [] when none is declared or available."""
    ref = KIND_OPEN_CARD.get(str(kind or "").strip())
    if not ref:
        return []
    try:
        import importlib

        module, _, fn = ref.partition(":")
        blocks = getattr(importlib.import_module(module), fn)(context)
        return [b for b in (blocks or []) if isinstance(b, dict)]
    except Exception:  # noqa: BLE001 — never break the ask
        return []


def accepted_continue_meanings(kind: str | None) -> frozenset[str] | None:
    """The continue meanings an open ``kind`` may receive, or None for no limit.

    None when the kind declares no meanings (nothing to enforce) or names an interpreter (it
    reads every meaning itself). Otherwise the host meanings plus the kind's declared ones; the
    boundary asks about anything else.
    """
    key = str(kind or "").strip()
    if not key or key not in KIND_CONTINUE_MEANINGS and key not in KIND_CONTINUE_INTERPRETERS:
        return None
    if KIND_CONTINUE_INTERPRETERS.get(key):
        return None
    return HOST_CONTINUE_MEANINGS | KIND_CONTINUE_MEANINGS.get(key, frozenset())


def get_kind_spec(kind: str | None) -> KindSpec | None:
    if not kind:
        return None
    return KIND_REGISTRY.get(str(kind).strip())


def require_kind_spec(kind: str) -> KindSpec:
    spec = get_kind_spec(kind)
    if spec is None:
        raise KeyError(f"unregistered kind: {kind!r}")
    return spec


def sole_continue_kinds_registered() -> frozenset[str]:
    return frozenset(SOLE_CONTINUE_KINDS)


def missing_kind_specs() -> frozenset[str]:
    """Sole-continue kinds with no spec: empty by construction, since the set is derived."""
    return sole_continue_kinds_registered() - frozenset(KIND_REGISTRY)


__all__ = [
    "CONTINUE_PHASES_BY_KIND",
    "ENTITY_RESOLVE_PHASES_BY_KIND",
    "HOST_CONTINUE_MEANINGS",
    "KIND_CONTINUE_INTERPRETERS",
    "KIND_CONTINUE_MEANINGS",
    "KIND_CONTINUE_UNAUDITED",
    "KIND_OPEN_CARD",
    "KIND_REGISTRY",
    "KIND_WHAT_FOLLOWS",
    "KindRegistrationError",
    "KindSpec",
    "SOLE_CONTINUE_KINDS",
    "WhatFollows",
    "accepted_continue_meanings",
    "check_kinds",
    "get_kind_spec",
    "missing_kind_specs",
    "open_card_blocks",
    "register_kinds",
    "registered_kinds",
    "require_kind_spec",
    "sole_continue_kinds_registered",
]
