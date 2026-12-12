"""Host hooks: the one typed interface through which a product plugs into the kernel.

The kernel decides turns, keeps the ledger and owns the transition protocol. A
host product owns its agents, its kinds of work, its gates and its words. Where
the kernel needs a product answer — *is this reply a control chip of the open
draft?*, *what is this agent called?*, *log this event* — it asks the host
through this module, never by importing the host.

**Shape.** One object, :data:`HOST`, with one attribute per area:

==================  ==========================================================
``events``          where the kernel's platform events go
``storage``         the database session factory and context writes
``settings``        the kernel's time horizons (turn-claim TTL, pending TTLs)
``words``           what the product calls its agents, kinds and steps
``perception``      product readings of the turn (intent, fast path, finite act, material)
``agents``          resolving an agent id to the object that handles a turn
``work``            the host's reading of the open draft's turns
``pending``         the committing agent's pending store and gate phases
``references``      what was listed for the user; closed-set membership
``authority``       whether the host lets a kind open here
``session``         a resumed conversation's reorientation card
``asks``            the ask the host armed, if any, and who owns the next turn
==================  ==========================================================

Each member is declared below as a method or constant whose signature is the
contract. Its body is the default: the answer the kernel gets when no product
is present (no chip matches, no list was shown, no event sink). A member with
no honest default (``storage.session_factory``) raises :class:`HostError`.

**Registration.** A host calls :func:`register` once per area at start-up::

    from conversation_control_plane import host

    host.register("events", log_platform_event=my_logger, log_platform_event_bg=my_bg_logger)
    host.register("words", agent_words=AGENT_WORDS, kind_phrase=kind_phrase)
    host.check()   # fails fast if a required member is missing

Registration is validated (the member must exist, a function must accept every
parameter the contract declares, a constant must have the contract's type),
deterministic (one value per member) and idempotent (registering the same
object again is a no-op; a different object for a member already registered is
an error). There is no discovery and no plugin framework: the host names what
it provides, in code, at start-up.

The kernel reads ``HOST.<area>.<member>`` at call time, so a registration made
after the kernel modules are imported still takes effect.
"""
from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

__all__ = [
    "HOST",
    "HostError",
    "NoDraftImprovement",
    "check",
    "register",
    "registered",
]

HOST_INTERFACE_VERSION = "2.2"


class HostError(RuntimeError):
    """A host registration is invalid, or a required member was never registered."""


class _Required:
    """Marker: the member has no default and the host must register it."""

    def __init__(self, area: str, member: str) -> None:
        self.area = area
        self.member = member

    def __call__(self, *_a: Any, **_k: Any) -> Any:
        raise HostError(
            f"host member {self.area}.{self.member} is required and was not "
            f"registered; call conversation_control_plane.host.register("
            f"{self.area!r}, {self.member}=...) at start-up"
        )


@dataclass(frozen=True)
class NoDraftImprovement:
    """The default draft-improvement reading: no improvement act was recognised."""

    label: str = "none"
    confidence: float = 0.0
    source: str = "fallback"
    turn_kind: str = ""
    report_changes: bool = False

    @property
    def applies_structural_brief(self) -> bool:
        return False


# ---------------------------------------------------------------------------
# Areas. Each class declares its members; the bodies are the defaults.
# ---------------------------------------------------------------------------


class Area:
    """Base: an area's members are its public methods and constants."""

    _area_name = ""
    _required: frozenset[str] = frozenset()

    def __getattribute__(self, name: str) -> Any:
        if name in type(self)._required and name not in object.__getattribute__(self, "__dict__"):
            return _Required(type(self)._area_name, name)
        return object.__getattribute__(self, name)


class Events(Area):
    """Where the kernel's platform events go. Default: nowhere."""

    _area_name = "events"

    def log_platform_event(self, db: Any, event_type: str, severity: str, message: str, *,
                           details: dict[str, Any] | None = None, tenant_id: str | None = None,
                           account_id: str | None = None, reference_id: str | None = None) -> str | None:
        """Record a kernel event in the caller's session; return its id, or None. Default: drop it."""
        return None

    def log_platform_event_bg(self, event_type: str, severity: str, message: str, *,
                              details: dict[str, Any] | None = None, tenant_id: str | None = None,
                              account_id: str | None = None, reference_id: str | None = None) -> str | None:
        """Record a kernel event outside any session (fire and forget). Default: drop it."""
        return None


class Storage(Area):
    """The database the ledger lives in. The session factory is required."""

    _area_name = "storage"
    _required = frozenset({"session_factory", "apply_context_updates"})

    def session_factory(self) -> Callable[[], Any]:
        """Return a callable that opens a new SQLAlchemy ``Session``."""
        raise NotImplementedError  # pragma: no cover - replaced by _Required

    def apply_context_updates(self, db: Any, *, conversation_id: str, tenant_id: str,
                              updates: dict | None) -> None:
        """Persist conversation-context updates with control-key discipline."""
        raise NotImplementedError  # pragma: no cover - replaced by _Required


#: The kernel's time horizons and their defaults. A host may resolve them from
#: its own configuration by registering ``settings.resolve``.
SETTING_DEFAULTS: dict[str, float] = {
    "control_pending_switch_ttl_minutes": 10,
    "control_suspended_task_ttl_hours": 24,
    "turn_claim_ttl_seconds": 240,
    "turn_claim_orphan_steal_seconds": 30,
}


def setting_default(key: str) -> float:
    """The kernel default for a horizon (module-constant contexts use this)."""
    return SETTING_DEFAULTS[key]


class Settings(Area):
    """The kernel's time horizons. Default: :data:`SETTING_DEFAULTS`."""

    _area_name = "settings"

    def resolve(self, db: Any, key: str) -> float:
        """The system-wide value of a horizon, read at call time."""
        return setting_default(key)

    def source_root(self) -> str | None:
        """The host repository's root, for the self-checks that read its source.

        Default ``None``: there is no host source to check. (These repository
        self-checks are the host's and leave the kernel with the IP pass.)
        """
        return None


class Words(Area):
    """What the product calls its agents, kinds and steps. Default: no words."""

    _area_name = "words"

    #: agent id -> the name a person reads.
    agent_words: dict[str, str] = {}
    #: ledger kind -> an object with a ``title`` attribute.
    kind_words: dict[str, Any] = {}
    #: plan step id -> label.
    step_labels: dict[str, str] = {}

    def kind_phrase(self, kind: str, payload: Mapping[str, Any] | None = None) -> str:
        """A short phrase naming a task of ``kind`` for prose; the task's ``payload`` lets the host name its subject. Default: ""."""
        return ""

    def step_label(self, step_id: str, plan: Mapping[str, Any] | None = None) -> str:
        """The label a person reads for a plan step. Default: the step id."""
        return step_id


class Perception(Area):
    """Product readings of the turn. Default: nothing recognised."""

    _area_name = "perception"

    def classify_intent(self, db: Any, tenant_id: str, *, query: str, active_task: Optional[dict] = None,
                        suspended_tasks: Optional[list] = None, messages: Optional[list] = None,
                        environment: Optional[str] = None) -> Any:
        """What this turn wants relative to the active task (an ``IntentResult``).

        Default: the kernel's own reading of the turn's decision.
        """
        from conversation_control_plane.classifier import classify_intent

        return classify_intent(db, tenant_id, query=query, active_task=active_task,
                               suspended_tasks=suspended_tasks, messages=messages, environment=environment)

    def fast_path(self, query: str, active_task: Optional[dict]) -> Any:
        """An exact full-message command's ``IntentResult``, or ``None``. Default: the kernel's."""
        from conversation_control_plane.classifier import _fast_path

        return _fast_path(query, active_task)

    def finite_act(self, text: str, *, open_task: Optional[Mapping[str, Any]] = None,
                   payload: Optional[Mapping[str, Any]] = None) -> frozenset[str]:
        """The finite roles ``text`` plays for the open work (``turn_roles``). Default: none."""
        return frozenset()

    def material(self, text: str) -> frozenset[str]:
        """The kinds of work material ``text`` carries (``turn_roles``). Default: none."""
        return frozenset()

class Agents(Area):
    """Resolving the agents that handle turns. Default: no agents."""

    _area_name = "agents"

    def resolve_conversational_agent(self, agent_id: str, db: Any, tenant_id: str) -> Any:
        """An object with ``handle_turn`` for ``agent_id``, or ``None``."""
        return None

    def resolve_pending_for_agent(self, db: Any, tenant_id: str, conversation_id: str, agent: str,
                                  pending_ref: str | None) -> dict | None:
        """Whether an agent's pending work still exists, before a resume."""
        if not pending_ref:
            return {"status": "missing", "summary": "no ref"}
        return {"status": "exists", "summary": f"pending for {agent}"}


class Work(Area):
    """The host's reading of the open draft's turns (``work_turn``). Default: nothing read."""

    _area_name = "work"

    def read_turn(self, db: Any, tenant_id: str, *, depth: str, query: str,
                  messages: Sequence[Any] | None = None, open_task: Mapping[str, Any] | None = None,
                  payload: Mapping[str, Any] | None = None, has_draft: bool = False) -> Any:
        """A ``work_turn.WorkTurn`` for this turn at ``depth``."""
        from conversation_control_plane.work_turn import WorkTurn

        return WorkTurn()

    def answers_open_fork(self, payload: Mapping[str, Any] | None, text: str) -> bool:
        """Whether ``text`` answers a fork question the open draft is waiting on."""
        return False

    def open_topic(self, text: str, *, seed_kind: Any = "none") -> tuple[str, str | None]:
        """The seed kind a draft act opens with and the topic it names (``None``: no topic).

        A seed kind of ``"none"`` leaves the kernel's own topic. Default: no seed.
        """
        return "none", None

    def keep_stepped_draft(self, incoming: Any, extra: Mapping[str, Any] | None,
                           prior_payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """The draft to write: an incoming empty draft must not clobber a stepped one."""
        return incoming

    def stamp_payload(self, payload: dict[str, Any], *, extra: Mapping[str, Any] | None = None,
                      has_steps: bool = False) -> dict[str, Any]:
        """The draft payload with the host's write-time stamps. Default: unchanged."""
        return payload

    def is_users_own(self, payload: Mapping[str, Any] | None) -> bool:
        """Whether a stepped draft payload is the person's own work (keeps the draft sticky)."""
        return True

    def release_if_done(self, db: Any, tenant_id: str, conversation_id: str,
                        context: Mapping[str, Any] | None, task: Mapping[str, Any] | None) -> bool:
        """Release the open task when its work is finished; ``True`` when it was released."""
        return False

    def is_save_act(self, act_id: str) -> bool:
        """True when ``act_id`` is the chip id the host's save card sends to save the open work."""
        return False

    def is_proceed(self, extra: Mapping[str, Any] | None) -> bool:
        """True when a turn's extra payload is the open draft's proceed chip, not new material."""
        return False

    def released_this_turn(self) -> bool:
        """True when the host already released its open work on this turn (a finished cycle)."""
        return False

    def bind_reference(self, db: Any, tenant_id: str, conversation_id: str, *, query: str,
                       control: Mapping[str, Any], messages: Sequence[Any] | None = None) -> Any:
        """A ``contract.TurnPlan`` when a short reply refers to the host's open artifact; else ``None``.

        Asked before the open task's own continue, so "that one" or "use it" binds to the work
        the reply refers to rather than reaching a generic continue. Default: nothing bound.
        """
        return None


class Pending(Area):
    """The committing agent's pending store and the phases its cards imply. Default: none."""

    _area_name = "pending"

    def review_phase(self, db: Any, tenant_id: str | None, conversation_id: str | None) -> str:
        """The committer's pending phase when it is a review gate the draft must not steal; else ""."""
        return ""

    def clear(self, db: Any, tenant_id: str, conversation_id: str) -> None:
        """Clear the committer's pending session (an intake takes the turn from its review gate)."""
        return None

    def phase_from_delivery(self, blocks: Any) -> tuple[str | None, str | None]:
        """The (phase, awaiting) a delivered card implies; (None, None) when it implies none."""
        return None, None

    def delivered_card(self, blocks: Any) -> str:
        """The card among ``blocks`` that implies a phase, for reports only; "" when none."""
        return ""

    def gate_holds(self, db: Any, *, tenant_id: str, conversation_id: str | None,
                   context: Mapping[str, Any] | None = None, query: str = "") -> bool:
        """True when the committer's open review gate holds this turn before any decision."""
        return False

    def stamp_question(self, pending: dict[str, Any], *, synthetic: bool = False) -> dict[str, Any]:
        """Stamp the host's write-time quality onto a pending question; returns it."""
        return pending


class References(Area):
    """What the conversation has listed for the user, and whether a value belongs to a closed set.

    A *family* is the host's name for one kind of referent: the entity type a list row or a pin
    carries. The kernel names a family only where its own rule is about that family. Default:
    nothing was listed and nothing is proven.
    """

    _area_name = "references"

    def shown(self, context: Mapping[str, Any] | None, family: str) -> list[dict[str, Any]]:
        """The rows of ``family`` most recently listed in this conversation, in display order."""
        return []

    def position(self, text: str, *, max_position: int | None = None) -> int | None:
        """The 1-based list position ``text`` picks, or ``None``. Finite grammar, never a guess."""
        return None

    def is_member(self, db: Any, tenant_id: str, family: str, value: str) -> bool:
        """True when ``value`` is a registered member of the closed set ``family``. Fails closed."""
        return False

    def routed_subject(self, context: Mapping[str, Any] | None, *, intent: str = "",
                       layer: str = "") -> str:
        """The pinned subject the live route opens a front-door surface on, or ""."""
        return ""

    def shape_candidate(self, item: Mapping[str, Any], number: int) -> dict[str, Any] | None:
        """The pick-list row the kernel keeps for one listed ``item``, or ``None`` to drop it.

        Default: a row with an ``id``, or the id field of a family in
        ``references.pick_id_fields``, keeps its number, id, name and entity type.
        """
        from conversation_control_plane.pending_question import generic_candidate

        return generic_candidate(item, number)

    def row_label(self, item: Mapping[str, Any], noun: str) -> str:
        """The label a ``select <noun>: <label>`` chip names ``item`` by. Default: its name."""
        return str(item.get("name") or "").strip()


class Authority(Area):
    """Whether the host lets a kind open here. Default: it may, for no reason of the host's."""

    _area_name = "authority"

    def may_open(self, kind: str, *, context: Mapping[str, Any] | None = None, query: str = "",
                 signals: Mapping[str, Any] | None = None) -> tuple[bool, str]:
        """(allowed, reason). The kernel keeps its own open rules; this is the host's refusal."""
        return True, "ok"

    def may_continue(self, *, active_agent: str | None, live_route_intent: str | None,
                     awaiting: str | None, query: str | None, finite_gate_ack: bool,
                     classifier_continue: bool) -> bool:
        """Whether the open task may take this turn as its continue. Default: it may.

        Asked only once the kernel would continue: the host may demote it (a route to a
        different product surface, an identifier that names other work at an open gate).
        A finite yes / no at the gate (``finite_gate_ack``) should still continue.
        """
        return True


class Session(Area):
    """A conversation resumed after a gap: when the reorientation card waits. Default: it never does."""

    _area_name = "session"

    def holds_off(self, db: Any, query: str, context: Mapping[str, Any] | None) -> bool:
        """True when the open work answers ``query`` at once, so the card must not interpose."""
        return False

    def is_finite(self, query: str) -> bool:
        """True when ``query`` is one of the host's finite acts, never work to replay after Resume."""
        return False

    def answer_parked(self, db: Any, tenant_id: str, *, query: str,
                      context: Mapping[str, Any] | None, kind: str) -> dict[str, Any] | None:
        """Answer a question parked across the reorientation, or ``None`` to reopen the leaf."""
        return None


class Asks(Area):
    """Asks the host armed: which one, if any, owns the next free-text turn. Default: none."""

    _area_name = "asks"

    def armed(self, moment: str, *, context: Mapping[str, Any] | None = None,
              history: Sequence[Any] | None = None, query: str = "",
              active_task: Mapping[str, Any] | None = None, db: Any = None,
              tenant_id: str | None = None, conversation_id: str | None = None) -> Any:
        """The ``armed_ask.ArmedAsk`` that owns this turn at ``moment``, or ``None``."""
        return None


# ---------------------------------------------------------------------------
# The host object and registration.
# ---------------------------------------------------------------------------

_AREA_TYPES: dict[str, type[Area]] = {
    cls._area_name: cls
    for cls in (Events, Storage, Settings, Words, Perception, Agents,
                Asks, Work, Pending, References, Session, Authority)
}


class Host:
    """The registered host. Read members as ``HOST.<area>.<member>``."""

    def __init__(self) -> None:
        self.events = Events()
        self.storage = Storage()
        self.settings = Settings()
        self.words = Words()
        self.perception = Perception()
        self.agents = Agents()
        self.asks = Asks()
        self.work = Work()
        self.pending = Pending()
        self.references = References()
        self.session = Session()
        self.authority = Authority()


HOST = Host()


class _Horizons:
    """The kernel's horizons as the ledger reads them: a default, and the live value."""

    @staticmethod
    def default(key: str) -> float:
        return setting_default(key)

    @staticmethod
    def resolve_global(db: Any, key: str) -> float:
        return HOST.settings.resolve(db, key)


#: ``horizons.default(key)`` at load time, ``horizons.resolve_global(db, key)`` at call time.
horizons = _Horizons()


class _HostBoundTable(Mapping):
    """A table whose rows are fixed except some read from the host at call time."""

    def __init__(self, rows: Mapping[str, Any], live: Mapping[str, Callable[[], Any]]) -> None:
        self._rows = dict(rows)
        self._live = dict(live)

    def __getitem__(self, key: str) -> Any:
        if key in self._live:
            return self._live[key]()
        return self._rows[key]

    def __iter__(self):
        yield from self._rows
        yield from (k for k in self._live if k not in self._rows)

    def __len__(self) -> int:
        return len(set(self._rows) | set(self._live))


def host_bound_table(rows: Mapping[str, Any], *, live: Mapping[str, Callable[[], Any]]) -> Mapping[str, Any]:
    """A read-only table whose ``live`` rows are computed from the host when read."""
    return _HostBoundTable(rows, live)


def _members(cls: type[Area]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for klass in reversed(cls.__mro__):
        if klass in (object, Area):
            continue
        for name, value in vars(klass).items():
            if not name.startswith("_"):
                out[name] = value
    return out


def _check_signature(where: str, contract: Callable[..., Any], value: Any) -> None:
    if not callable(value):
        raise HostError(f"{where} must be callable, got {type(value).__name__}")
    try:
        got = inspect.signature(value)
    except (TypeError, ValueError):
        return  # a builtin or C callable: nothing to compare
    params = got.parameters.values()
    if any(p.kind is p.VAR_POSITIONAL for p in params) and any(p.kind is p.VAR_KEYWORD for p in params):
        return  # a forwarder accepts anything
    want = list(inspect.signature(contract).parameters.values())[1:]  # drop self
    have = got.parameters
    for p in want:
        q = have.get(p.name)
        if q is None:
            if p.kind is p.KEYWORD_ONLY and any(x.kind is x.VAR_KEYWORD for x in params):
                continue
            raise HostError(f"{where} must accept parameter {p.name!r} (contract: {inspect.signature(contract)})")
        positional = (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        if p.kind in positional and q.kind not in positional:
            raise HostError(f"{where}: parameter {p.name!r} must be positional")
        if p.default is not p.empty and q.default is q.empty:
            raise HostError(f"{where}: parameter {p.name!r} must be optional")


def register(area: str, /, **members: Any) -> None:
    """Register a host's members for one area. Validated, idempotent, one value per member."""
    cls = _AREA_TYPES.get(area)
    if cls is None:
        raise HostError(f"unknown host area {area!r}; areas are {sorted(_AREA_TYPES)}")
    instance = getattr(HOST, area)
    declared = _members(cls)
    for name, value in members.items():
        where = f"host member {area}.{name}"
        if name not in declared:
            raise HostError(f"{where} is not part of the host interface")
        contract = declared[name]
        if inspect.isfunction(contract):
            _check_signature(where, contract, value)
        elif contract is not None and not isinstance(value, type(contract)):
            raise HostError(f"{where} must be a {type(contract).__name__}, got {type(value).__name__}")
        current = instance.__dict__.get(name, _UNSET)
        if current is value:
            continue
        if current is not _UNSET:
            raise HostError(f"{where} is already registered with a different value")
        instance.__dict__[name] = value


_UNSET = object()


def registered() -> dict[str, list[str]]:
    """The members a host has registered, by area (for start-up diagnostics)."""
    return {area: sorted(getattr(HOST, area).__dict__) for area in _AREA_TYPES}


def check() -> None:
    """Fail fast if a required member was never registered."""
    missing = [
        f"{area}.{name}"
        for area, cls in _AREA_TYPES.items()
        for name in sorted(cls._required)
        if name not in getattr(HOST, area).__dict__
    ]
    if missing:
        raise HostError("required host members not registered: " + ", ".join(missing))
    from conversation_control_plane.kind_spec import KindRegistrationError, check_kinds

    try:
        check_kinds()
    except KindRegistrationError as e:
        raise HostError(str(e)) from e
    from conversation_control_plane.turn_decision_contract import ActRegistrationError, check_acts

    try:
        check_acts()
    except ActRegistrationError as e:
        raise HostError(str(e)) from e
    from conversation_control_plane.agent_spec import AgentRegistrationError, check_agents

    try:
        check_agents()
    except AgentRegistrationError as e:
        raise HostError(str(e)) from e


def _reset_for_tests() -> None:
    """Drop every registration (tests only)."""
    for area in _AREA_TYPES:
        getattr(HOST, area).__dict__.clear()
