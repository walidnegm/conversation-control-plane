"""One authoritative turn decision.

This module is the ONLY place a turn's act is decided:

    exact product token / armed-gate grammar ──▶ FINITE_ACTS ─┐   (a fact)
    router ──▶ TurnProposal (one act, slots, evidence) ───────┤   (cognition proposes)
                                                              ▼
                               decide_turn_act()  — the canonical boundary
                       schema · product state · evidence · authority · slots
                                                              ▼
                               ResolvedTurnDecision  — one, typed, immutable
                                                              ▼
                               ACT_HANDLERS[act] — exactly one handler runs

Law: no defect fix may introduce another decision authority for a
decision that already has an owner. Nothing outside this module assigns an
act, rewrites one, vetoes one or redirects a turn. Consumers read
``get_turn_decision()`` and execute.
"""
from __future__ import annotations

import contextvars
import typing
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, Literal, Mapping, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, create_model

from conversation_control_plane import tables as _tables

# ---------------------------------------------------------------------------
# The act vocabulary — the kernel's acts, and the acts a host registers.
#
# The kernel ships the acts every conversation has: continuing the open task,
# choosing between readings, leaving or resuming work, and the turn nobody
# understood. A host registers its own work acts (``register_acts``), each with
# the proposal model the router fills and the facts the boundary needs. The
# proposal schema is built from both, once per registration, never per turn.
# ---------------------------------------------------------------------------

KERNEL_ACTS: tuple[str, ...] = (
    "continue", "choose_path", "abandon", "resume", "handoff", "reset",
    "converse", "off_platform", "unknown",
)

#: Continue meanings every step reads. A host adds the ones its kinds read
#: (``register_continue_meanings``).
KERNEL_CONTINUE_MEANINGS: tuple[str, ...] = (
    "advance", "question", "unclear",
    # agrees to the step just named ("yes", "go ahead") — the only meaning that
    # may pass a write/commit gate; advance never does
    "confirm",
    # refuses the step just named and stays in the task
    "decline",
    # a pending switch offer
    "accept_switch", "decline_switch",
)

#: The generic part an act may play, which kernel rules read instead of its name.
ACT_ROLES: tuple[str, ...] = (
    "",          # none
    "draft",     # turns what the user described into new work
    "example",   # opens new work from an example, no material needed
    "explain",   # answers a question about a topic (``topic_slot``)
    "orient",    # shows where the user can go (``topic_slot`` names the focus)
    "detour",    # a bounded side act that keeps the open task
)

Confidence = Literal["high", "medium", "low"]


# ---------------------------------------------------------------------------
# Proposal models — what cognition proposes. Never the authority.
# ---------------------------------------------------------------------------


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(_Base):
    """Facts the model observed. Evidence, never a second statement of the act.

    A host that needs more facts registers a subclass (``register_evidence``)."""

    material_present: bool = False


class RemainingIntent(_Base):
    """Another ask in the same message. Oriented or queued — never dropped."""

    act: str
    text_span: str = ""


class Proposal(_Base):
    """The fields every act's proposal carries. A host's act models subclass it
    and add their slots and an ``act: Literal["<name>"]`` field."""

    confidence: Confidence = "medium"
    reason: str = ""
    evidence: Evidence = Evidence()
    remaining: tuple[RemainingIntent, ...] = ()


_Proposal = Proposal


class ContinueP(Proposal):
    act: Literal["continue"]
    continue_meaning: str = "advance"


class Candidate(_Base):
    act: str
    label: str = ""


class ChoosePathP(Proposal):
    act: Literal["choose_path"]
    candidates: tuple[Candidate, ...] = ()
    clarify_topic: str = ""


class ControlP(Proposal):
    act: Literal["abandon", "resume", "handoff"]
    target_agent: str = ""
    task_text: str = ""


class BareP(Proposal):
    act: Literal["reset", "converse", "off_platform"]


class UnknownP(Proposal):
    act: Literal["unknown"]
    unmapped_request: str = ""


_KERNEL_MODELS: tuple[type[Proposal], ...] = (ContinueP, ChoosePathP, ControlP, BareP, UnknownP)

#: Each kernel act's handler id and whether it is read-only.
_KERNEL_RULES: dict[str, tuple[str, bool]] = {
    "continue": ("active_task", False),
    "choose_path": ("choose_path", False),
    "abandon": ("control", False),
    "resume": ("control", False),
    "handoff": ("control", False),
    "reset": ("control", False),
    "converse": ("converse", True),
    "off_platform": ("off_platform", True),
    "unknown": ("clarify", True),
}

#: Kernel acts that start no new work (the rest of the kernel's do).
_KERNEL_NOT_NEW_WORK: frozenset[str] = frozenset({
    "continue", "abandon", "reset", "resume", "handoff", "converse", "off_platform", "unknown",
})
_KERNEL_CONSEQUENTIAL: frozenset[str] = frozenset({"abandon", "reset"})


@dataclass(frozen=True)
class ActSpec:
    """One host act: its proposal model and what the boundary needs to know about it."""

    #: The act's name: the value of ``act`` in its proposal, and the key every table uses.
    name: str
    #: The model the router fills; subclasses ``Proposal`` with ``act: Literal[name]``.
    proposal: type
    #: The handler id stamped on the decision (default: the act's name).
    handler: str = ""
    #: A read-only act does not move the ledger.
    read_only: bool = False
    #: It writes, creates or deploys: low confidence becomes a confirmation.
    consequential: bool = False
    #: It opens a product surface over whatever is in progress.
    opens_surface: bool = False
    #: Deciding it asks for new work (a departure from the open task).
    starts_work: bool = True
    #: Slots holding references the boundary verifies, in order.
    ref_slots: tuple[str, ...] = ()
    #: The generic part it plays (``ACT_ROLES``).
    role: str = ""
    #: For ``explain`` / ``orient``: the slot naming the topic, and its default.
    topic_slot: str = ""
    topic_default: str = ""


class ActRegistrationError(ValueError):
    """An act registration is invalid or contradicts one already made."""


_ACT_SPECS: dict[str, ActSpec] = {}
_KERNEL_EXTENSIONS: dict[str, type] = {}
_HOST_MEANINGS: list[str] = []
_EVIDENCE_MODEL: list[type] = [Evidence]
_DESCRIBES_MATERIAL: list[Callable[[Mapping[str, Any]], bool]] = []
_GENERATION = [0]


def _bump() -> None:
    _GENERATION[0] += 1


def _check_model(name: str, model: Any) -> None:
    if not (isinstance(model, type) and issubclass(model, Proposal)):
        raise ActRegistrationError(f"act {name!r}: proposal must subclass Proposal")
    field = model.model_fields.get("act")
    if field is None or typing.get_origin(field.annotation) is not Literal or name not in typing.get_args(field.annotation):
        raise ActRegistrationError(f"act {name!r}: proposal needs act: Literal[{name!r}]")


def register_acts(specs: Any) -> None:
    """Register the host's acts. Idempotent for an identical spec; a different
    spec under a registered name, or a kernel act's name, is refused."""
    for spec in specs:
        if not isinstance(spec, ActSpec) or not spec.name:
            raise ActRegistrationError(f"not an ActSpec: {spec!r}")
        if spec.name in KERNEL_ACTS:
            raise ActRegistrationError(f"{spec.name!r} is a kernel act; extend it with extend_kernel_act")
        if spec.role not in ACT_ROLES:
            raise ActRegistrationError(f"act {spec.name!r}: unknown role {spec.role!r}")
        if spec.role in ("explain", "orient") and not spec.topic_slot:
            raise ActRegistrationError(f"act {spec.name!r}: role {spec.role!r} needs a topic_slot")
        _check_model(spec.name, spec.proposal)
        for slot in spec.ref_slots + ((spec.topic_slot,) if spec.topic_slot else ()):
            if slot not in spec.proposal.model_fields:
                raise ActRegistrationError(f"act {spec.name!r}: {slot!r} is not a field of its proposal")
        old = _ACT_SPECS.get(spec.name)
        if old is not None:
            if old != spec:
                raise ActRegistrationError(f"act {spec.name!r} is already registered differently")
            continue
        _ACT_SPECS[spec.name] = spec
        _bump()


def extend_kernel_act(name: str, proposal: type) -> None:
    """Give a kernel act more slots: ``proposal`` subclasses the kernel's model for it."""
    base = next((m for m in _KERNEL_MODELS if name in typing.get_args(m.model_fields["act"].annotation)), None)
    if base is None:
        raise ActRegistrationError(f"{name!r} is not a kernel act")
    if not (isinstance(proposal, type) and issubclass(proposal, base)):
        raise ActRegistrationError(f"the extension of {name!r} must subclass {base.__name__}")
    old = _KERNEL_EXTENSIONS.get(name)
    if old is not None and old is not proposal:
        raise ActRegistrationError(f"kernel act {name!r} is already extended")
    if old is None:
        _KERNEL_EXTENSIONS[name] = proposal
        _bump()


def register_continue_meanings(meanings: Any) -> None:
    """Continue meanings the host's steps read, beyond the kernel's."""
    for m in meanings:
        m = str(m)
        if m and m not in KERNEL_CONTINUE_MEANINGS and m not in _HOST_MEANINGS:
            _HOST_MEANINGS.append(m)
            _bump()


def register_evidence(model: type, *, describes_material: Optional[Callable[[Mapping[str, Any]], bool]] = None) -> None:
    """The evidence model the router fills (a subclass of ``Evidence``), and how to
    tell from recorded evidence that the user supplied material."""
    if not (isinstance(model, type) and issubclass(model, Evidence)):
        raise ActRegistrationError("the evidence model must subclass Evidence")
    if _EVIDENCE_MODEL[0] is not Evidence and _EVIDENCE_MODEL[0] is not model:
        raise ActRegistrationError("an evidence model is already registered")
    if _EVIDENCE_MODEL[0] is not model:
        _EVIDENCE_MODEL[0] = model
        _bump()
    if describes_material is not None:
        _DESCRIBES_MATERIAL[:] = [describes_material]


def evidence_describes_material(evidence: Mapping[str, Any]) -> bool:
    """Whether recorded router evidence says the user supplied material."""
    if _DESCRIBES_MATERIAL:
        try:
            return bool(_DESCRIBES_MATERIAL[0](evidence))
        except Exception:  # noqa: BLE001 — a broken reader is "no material", never a guess
            return False
    return bool(evidence.get("material_present"))


def check_acts() -> None:
    """Fail fast when a registration names an act or a continue meaning nobody registered."""
    acts = set(_turn_acts())
    meanings = set(_continue_meanings())
    problems: list[str] = []
    for table in ("decision.act_agents", "decision.claimant_acts"):
        rows = _tables._rows(table)
        if table == "decision.claimant_acts":
            named = {a for per in rows.values() for a in (per or {})}
        else:
            named = set(rows)
        problems += [f"{table} names unregistered act {a!r}" for a in sorted(named - acts)]
    from conversation_control_plane.kind_spec import KIND_REGISTRY

    for spec in KIND_REGISTRY.values():
        problems += [f"kind {spec.key!r} is opened by unregistered act {a!r}"
                     for a in sorted(set(spec.opened_by_acts) - acts)]
        problems += [f"kind {spec.key!r} reads unregistered continue meaning {m!r}"
                     for m in sorted(set(spec.continue_meanings) - meanings)]
    if problems:
        raise ActRegistrationError("; ".join(problems))
    _rebuild()


def _reset_for_tests() -> None:
    """Drop every act registration (tests only)."""
    _ACT_SPECS.clear()
    _KERNEL_EXTENSIONS.clear()
    _HOST_MEANINGS.clear()
    _EVIDENCE_MODEL[:] = [Evidence]
    _DESCRIBES_MATERIAL.clear()
    _EVIDENCE_RULES.clear()
    _bump()


def act_spec(act: str) -> Optional[ActSpec]:
    """The host's spec for an act (None for a kernel act or an unknown one)."""
    return _ACT_SPECS.get(act)


def act_role(act: str) -> str:
    spec = _ACT_SPECS.get(act)
    return spec.role if spec is not None else ""


def acts_with_role(*roles: str) -> tuple[str, ...]:
    return tuple(n for n, s in _ACT_SPECS.items() if s.role in roles)


def decision_topic(act: str, slots: Mapping[str, Any]) -> str:
    """The topic an ``explain`` / ``orient`` act names (its default when unset)."""
    spec = _ACT_SPECS.get(act)
    if spec is None or not spec.topic_slot:
        return ""
    return str((slots or {}).get(spec.topic_slot) or spec.topic_default)


def act_starts_work(act: str) -> bool:
    spec = _ACT_SPECS.get(act)
    if spec is not None:
        return spec.starts_work
    return act not in _KERNEL_NOT_NEW_WORK


def act_opens_surface(act: str) -> bool:
    spec = _ACT_SPECS.get(act)
    return bool(spec and spec.opens_surface)


def act_is_consequential(act: str) -> bool:
    spec = _ACT_SPECS.get(act)
    return spec.consequential if spec is not None else act in _KERNEL_CONSEQUENTIAL


class _LiveSeq(Sequence):
    """A read-only sequence recomputed from the registry on every read, so a module
    that imported it before the host registered still sees the host's rows."""

    def __init__(self, fn: Callable[[], tuple]) -> None:
        self._fn = fn

    def __getitem__(self, i: Any) -> Any:
        return self._fn()[i]

    def __len__(self) -> int:
        return len(self._fn())

    def __iter__(self):
        return iter(self._fn())

    def __contains__(self, x: object) -> bool:
        return x in self._fn()

    def __eq__(self, other: object) -> bool:
        return tuple(self) == (tuple(other) if isinstance(other, (tuple, list, _LiveSeq)) else other)

    def __hash__(self) -> int:
        return hash(tuple(self))

    def __repr__(self) -> str:
        return repr(self._fn())


def _turn_acts() -> tuple[str, ...]:
    return ("continue",) + tuple(_ACT_SPECS) + tuple(a for a in KERNEL_ACTS if a != "continue")


def _continue_meanings() -> tuple[str, ...]:
    return KERNEL_CONTINUE_MEANINGS + tuple(_HOST_MEANINGS)


#: Every act the boundary decides: the kernel's and the host's.
TURN_ACTS: Sequence[str] = _LiveSeq(_turn_acts)
#: Every continue meaning: the kernel's and the host's.
CONTINUE_MEANINGS: Sequence[str] = _LiveSeq(_continue_meanings)
#: Acts that write, create or deploy. Low confidence on one becomes a
#: confirmation instead of execution. Reads and explanations run.
CONSEQUENTIAL_ACTS: Sequence[str] = _LiveSeq(
    lambda: tuple(a for a in _turn_acts() if act_is_consequential(a)))
#: Acts that open a product surface over whatever is in progress.
SURFACE_ACTS: Sequence[str] = _LiveSeq(lambda: tuple(n for n, s in _ACT_SPECS.items() if s.opens_surface))


# ---------------------------------------------------------------------------
# The proposal schema, built from the kernel's models and the host's.
# ---------------------------------------------------------------------------

_SCHEMA: dict[str, Any] = {"generation": -1, "models": {}, "adapter": None}


def _rebuild() -> dict[str, Any]:
    gen = _GENERATION[0]
    if _SCHEMA["generation"] == gen:
        return _SCHEMA
    acts = _turn_acts()
    ev = _EVIDENCE_MODEL[0]
    acts_lit = Literal[acts]  # type: ignore[valid-type]
    remaining = create_model("RemainingIntent", __base__=RemainingIntent, act=(acts_lit, ...))
    candidate = create_model("Candidate", __base__=Candidate, act=(acts_lit, ...))
    common: dict[str, Any] = {
        "evidence": (ev, ev()),
        "remaining": (tuple[remaining, ...], ()),  # type: ignore[valid-type]
    }
    models: dict[str, type] = {}
    for base in _KERNEL_MODELS:
        names = typing.get_args(base.model_fields["act"].annotation)
        src = _KERNEL_EXTENSIONS.get(names[0], base) if len(names) == 1 else base
        extra = dict(common)
        if base is ContinueP:
            extra["continue_meaning"] = (Literal[_continue_meanings()], "advance")  # type: ignore[valid-type]
        if base is ChoosePathP:
            extra["candidates"] = (tuple[candidate, ...], ())  # type: ignore[valid-type]
        built = create_model(src.__name__, __base__=src, **extra)
        for n in names:
            models[n] = built
    for name, spec in _ACT_SPECS.items():
        models[name] = create_model(spec.proposal.__name__, __base__=spec.proposal, **common)
    union = tuple(dict.fromkeys(models.values()))
    adapter: TypeAdapter[Any] = TypeAdapter(Annotated[Union[union], Field(discriminator="act")])  # type: ignore[valid-type]
    _SCHEMA.update(generation=gen, models=models, adapter=adapter)
    return _SCHEMA


def proposal_models() -> tuple[type, ...]:
    """Every proposal model the router may fill, as the boundary validates them."""
    return tuple(dict.fromkeys(_rebuild()["models"].values()))


def proposal_model(act: str) -> Optional[type]:
    return _rebuild()["models"].get(act)


def proposal_schema_errors(raw: Any) -> list[str]:
    """Why a router output does not fit the proposal schema: field path, error type, the offending value --
    never the user's words. Empty when it fits. The router's one retry names these, so one misplaced field
    (a value of one enum in another's slot) does not turn a whole paste into "I didn't quite follow"."""
    if isinstance(raw, BaseModel):
        return []
    try:
        _rebuild()["adapter"].validate_python(raw if isinstance(raw, Mapping) else {})
        return []
    except ValidationError as exc:
        return [f"{'.'.join(str(x) for x in e.get('loc', ()))}: {e.get('type')} (got {str(e.get('input'))[:40]!r})"
                for e in exc.errors()[:5]]


def parse_proposal(raw: Any) -> Any:
    """The router's output as a typed proposal, or ``unknown``.

    A non-conformant output is never repaired into an act: it becomes
    ``unknown``. The model's ``reason`` stays off that proposal. The boundary
    speaks its own line, and a code note in ``reason`` is not a request.
    """
    if isinstance(raw, BaseModel):
        return raw
    schema = _rebuild()
    try:
        return schema["adapter"].validate_python(raw if isinstance(raw, Mapping) else {})
    except ValidationError as exc:
        # Say WHICH field broke ("schema: 1 errors" and nothing else leaves
        # no way to tell what the router had proposed). Field paths and error types
        # only — never the user's words.
        try:
            import logging as _logging

            _logging.getLogger(__name__).warning(
                "turn proposal off-schema: act=%s errors=%s",
                (raw or {}).get("act") if isinstance(raw, Mapping) else None,
                [(".".join(str(x) for x in e.get("loc", ())), e.get("type"), str(e.get("input"))[:80]) for e in exc.errors()[:5]],
            )
        except Exception:  # noqa: BLE001
            pass
        return schema["models"]["unknown"](act="unknown", reason=f"schema: {exc.error_count()} errors")


def proposal_slots(p: Any) -> dict[str, Any]:
    """The act-specific fields of a proposal (everything but the common ones)."""
    common = {"act", "confidence", "reason", "evidence", "remaining"}
    return {k: v for k, v in p.model_dump().items() if k not in common}


# ---------------------------------------------------------------------------
# The decision — one record, minted only here.
# ---------------------------------------------------------------------------

Disposition = Literal["execute", "ask", "confirm", "refuse"]
Source = Literal["finite_fact", "cognition", "boundary"]


@dataclass(frozen=True)
class ResolvedTurnDecision:
    decision_id: str
    act: str
    slots: Mapping[str, Any]
    owner: str
    source: str
    disposition: str = "execute"
    #: For ask / refuse / confirm: what the boundary needs or says, typed.
    ask: Mapping[str, Any] = field(default_factory=dict)
    confidence: str = "medium"
    evidence: tuple[Mapping[str, Any], ...] = ()
    alternatives: tuple[Mapping[str, Any], ...] = ()
    remaining: tuple[Mapping[str, Any], ...] = ()
    #: Ledger effect by kind: begin | continue | suspend | abandon | none.
    ledger: str = "none"
    reason: str = ""
    #: The task this decision is ABOUT: the ledger's active kind when the
    #: boundary decided ("" when nothing was open). A verdict ("the user
    #: agrees") belongs to this task only — a reader acting for any other
    #: task must not take it as consent to its own step (a suspended plan
    #: advanced on another card's "use the recommended one").
    #: Read through ``finite_confirm_grammar.cognition_agrees_to_the_named_step``.
    addressed_kind: str = ""

    def trace(self) -> dict[str, Any]:
        """What ``route_data.routing.decision`` records for this turn."""
        return {
            "decision_id": self.decision_id,
            "act": self.act,
            "owner": self.owner,
            "source": self.source,
            "disposition": self.disposition,
            "slots": dict(self.slots),
            "ask": dict(self.ask),
            "confidence": self.confidence,
            "evidence": [dict(e) for e in self.evidence],
            "alternatives": [dict(a) for a in self.alternatives],
            "remaining": [dict(r) for r in self.remaining],
            "ledger": self.ledger,
            "reason": self.reason,
            "addressed_kind": self.addressed_kind,
        }


# ---------------------------------------------------------------------------
# Handlers — exactly one per act.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HandlerSpec:
    owner: str            # the handler id stamped on the decision
    agent: str            # the agent that answers (the front door, a specialist, …)
    read_only: bool       # a read-only act does not move the ledger


ACT_AGENTS = _tables.declare("decision.act_agents", _tables.MAP,
    'Decided act -> the agent that answers it, when that is not the front door.',
)


def _act_rule(act: str) -> tuple[str, bool]:
    spec = _ACT_SPECS.get(act)
    if spec is not None:
        return spec.handler or spec.name, spec.read_only
    return _KERNEL_RULES[act]


class _ActHandlers(Mapping):
    """``act -> HandlerSpec``. ``continue`` goes to the open kind's owner; an act the host
    names no agent for is answered by the front door."""

    def __getitem__(self, act: str) -> HandlerSpec:
        owner, read_only = _act_rule(act)
        if act == "continue":
            return HandlerSpec(owner, "", read_only)
        agent = ACT_AGENTS.get(act)
        if not agent:
            from conversation_control_plane.agent_spec import front_door_agent

            agent = front_door_agent()
        return HandlerSpec(owner, str(agent), read_only)

    def __iter__(self):
        return iter(_turn_acts())

    def __len__(self) -> int:
        return len(_turn_acts())


ACT_HANDLERS: Mapping[str, HandlerSpec] = _ActHandlers()

#: The boundary's own responder for ask / confirm / refuse dispositions.
BOUNDARY_OWNER = "boundary"


# ---------------------------------------------------------------------------
# The View the boundary decides against.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnView:
    """What the decision boundary knows about the turn; finite-act and evidence rules receive it."""

    #: The tenant the conversation belongs to.
    tenant_id: str = ""
    #: The ledger's active task, if any: kind, phase, awaiting.
    active_kind: str = ""
    active_phase: str = ""
    active_awaiting: str = ""
    #: The continue meanings the active kind accepts on this turn.
    accepts: frozenset[str] = frozenset()
    #: Verifiers for refs: slot name -> fn(ref) -> canonical id or "".
    verifiers: Mapping[str, Callable[[str], str]] = field(default_factory=dict)
    #: Authority checks: act -> fn() -> "" when allowed, else the refusal code.
    authority: Mapping[str, Callable[[], str]] = field(default_factory=dict)
    #: The active kind's owning agent (for `continue`).
    active_agent: str = ""
    #: Armed surfaces a reply may answer without a ledger task: a pending
    #: question, an armed pick list, an open gate. A `continue` is valid when
    #: there is an active kind OR an armed surface.
    armed: frozenset[str] = frozenset()
    #: The conversation context, read-only, for FINITE_ACTS rules that match
    #: a token against what the product just armed.
    context: Mapping[str, Any] = field(default_factory=dict)
    #: The host's record of saved work (id and name) when the last task event
    #: is a completed save and nothing is open.
    saved_work: Mapping[str, str] = field(default_factory=dict)
    #: This turn's chip act id, so a pressed Save is a save command.
    chip_act_id: str = ""


# ---------------------------------------------------------------------------
# FINITE_ACTS — facts. Exact match only.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FiniteAct:
    name: str
    #: fn(text, view) -> (act, slots) or None. Exact token, wire prefix, or a
    #: token the product generated and the same module recognises.
    match: Callable[[str, TurnView], Optional[tuple[str, dict[str, Any]]]]


_FINITE_ACTS: list[FiniteAct] = []


def register_finite_act(name: str, match: Callable[[str, TurnView], Optional[tuple[str, dict[str, Any]]]]) -> None:
    """Add an exact-match rule that decides a turn without cognition: ``match(text, view)`` returns
    ``(act, slots)`` for a token the product generated (a chip, a wire prefix), else None."""
    if any(f.name == name for f in _FINITE_ACTS):
        return
    _FINITE_ACTS.append(FiniteAct(name, match))


def finite_acts() -> tuple[FiniteAct, ...]:
    return tuple(_FINITE_ACTS)


def resolve_finite_act(text: str, view: TurnView) -> Optional[tuple[str, str, dict[str, Any]]]:
    """(rule name, act, slots) when the text is a product fact, else None."""
    raw = (text or "").strip()
    if not raw:
        return None
    for f in _FINITE_ACTS:
        try:
            hit = f.match(raw, view)
        except Exception:  # noqa: BLE001 — a broken rule is a miss, never a guess
            hit = None
        if hit:
            act, slots = hit
            if act in TURN_ACTS:
                return f.name, act, dict(slots or {})
    return None


# ---------------------------------------------------------------------------
# EVIDENCE_RULES — reconcile evidence here and only here. A rule may CONFIRM
# the proposal or ESCALATE to the user; it may never swap the destination.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvidenceRule:
    """A host rule that reconciles a proposal with its evidence: it may confirm or escalate, never swap the act."""

    #: The rule's name; registering a second rule under the same name is a no-op.
    name: str
    #: fn(proposal, view) -> None (no opinion) | "confirm" | ("choose_path", [acts])
    check: Callable[[Any, TurnView], Any]
    #: Why the rule exists, in words, recorded with the decision it shaped.
    why: str


_EVIDENCE_RULES: list[EvidenceRule] = []


def register_evidence_rule(rule: EvidenceRule) -> None:
    """Add a host rule that reconciles a proposal with its own evidence. Rules run in
    registration order; a rule may confirm or escalate to the user, never swap the act."""
    if not isinstance(rule, EvidenceRule):
        raise ActRegistrationError(f"not an EvidenceRule: {rule!r}")
    if any(r.name == rule.name for r in _EVIDENCE_RULES):
        return
    _EVIDENCE_RULES.append(rule)


#: The host's evidence rules, in order (a live view).
EVIDENCE_RULES: Sequence[EvidenceRule] = _LiveSeq(lambda: tuple(_EVIDENCE_RULES))


# ---------------------------------------------------------------------------
# The boundary.
# ---------------------------------------------------------------------------

#: Slots that are references to verify against the system of record: every
#: registered act's, in registration order (a live view).
REF_SLOTS: Sequence[str] = _LiveSeq(
    lambda: tuple(dict.fromkeys(s for spec in _ACT_SPECS.values() for s in spec.ref_slots)))

_turn_decision: contextvars.ContextVar[Optional[ResolvedTurnDecision]] = contextvars.ContextVar(
    "bot0_turn_decision", default=None,
)
_handler_log: contextvars.ContextVar[Optional[list[str]]] = contextvars.ContextVar(
    "bot0_turn_handler_log", default=None,
)


def _mint(**kw: Any) -> ResolvedTurnDecision:
    act = kw["act"]
    spec = ACT_HANDLERS[act]
    owner = kw.pop("owner", None) or (BOUNDARY_OWNER if kw.get("disposition", "execute") != "execute" else spec.owner)
    d = ResolvedTurnDecision(decision_id=uuid.uuid4().hex, owner=owner, **kw)
    _turn_decision.set(d)
    _handler_log.set([])
    return d


def clear_turn_decision() -> None:
    """Turn boundary: no decision, no handler log. Nothing may read the
    previous turn's decision as this one's."""
    _turn_decision.set(None)
    _handler_log.set(None)


def decide_turn_act(*, text: str, view: TurnView, proposal: Any = None) -> ResolvedTurnDecision:
    """THE decision. Facts first, then the proposal, validated and reconciled.

    ``proposal`` is the router's raw or typed output. When ``text`` is a
    product fact the router is not consulted (the caller need not call it).

    Every decision records the task it was made against (``addressed_kind``).
    """
    return _address(_decide(text=text, view=view, proposal=proposal), view)


def _address(d: ResolvedTurnDecision, view: TurnView) -> ResolvedTurnDecision:
    """Stamp the task the decision is about, and make it the turn's decision."""
    import dataclasses

    stamped = dataclasses.replace(d, addressed_kind=str(view.active_kind or ""))
    _turn_decision.set(stamped)
    return stamped


def _decide(*, text: str, view: TurnView, proposal: Any = None) -> ResolvedTurnDecision:
    # A fact rule must never see a decision — not this turn's (it does not
    # exist yet) and not the last turn's (conv-less worker loops share context).
    clear_turn_decision()
    # A save of work already saved is answered, not re-run. Before
    # every other fact, because the Save chip is also a gate fact and an open
    # invitation must not capture it. No write, no completion, no invitation
    # consumed (``invitation_acceptance_contract``).
    if view.saved_work and not view.active_kind:
        from conversation_control_plane.invitation_acceptance_contract import (
            is_save_command,
        )

        if is_save_command(text, view.chip_act_id):
            return _mint(
                act="continue", slots={"continue_meaning": "confirm"}, source="finite_fact",
                disposition="refuse",
                ask={"refusal": "already_saved", **dict(view.saved_work)},
                confidence="high", reason="finite act: save_after_save",
            )
    fact = resolve_finite_act(text, view)
    if fact is not None:
        rule, act, slots = fact
        # The rule a proposed continue already obeys holds for a fact too: a continue needs a live task
        # (a continue chip with no open work in the conversation would be decided continue, no handler
        # exists, and the reply is the generic miss).
        if act == "continue" and not view.active_kind and not view.armed:
            return _mint(
                act="unknown", slots={"unmapped_request": ""}, source="boundary", disposition="ask",
                ask={"reason": "continue_without_task"}, confidence="high",
                alternatives=({"act": "continue", "why_lost": "no active task"},), reason=f"finite act: {rule}",
            )
        # A product fact fixes the act, not the entitlement: a chip that opens
        # a gated surface (realize, assess_risk, estimate_cost) is refused for
        # an unentitled caller exactly as a proposed act would be.
        check = view.authority.get(act)
        if check is not None:
            code = check() or ""
            if code:
                return _mint(
                    act=act, slots=slots, source="finite_fact", disposition="refuse",
                    ask={"refusal": code}, confidence="high", reason=f"finite act: {rule}",
                )
        return _mint(
            act=act, slots=slots, source="finite_fact", confidence="high",
            ledger=_ledger_effect(act, view), reason=f"finite act: {rule}",
        )

    p = parse_proposal(proposal)
    evidence = (dict(p.evidence.model_dump()) | {"from": "router"},)
    remaining = tuple({"act": r.act, "text_span": r.text_span, "disposition": "orient"} for r in p.remaining)
    slots = proposal_slots(p)

    # Product state: a continue needs a live task that accepts its meaning.
    if p.act == "continue":
        if not view.active_kind and not view.armed:
            return _mint(
                act="unknown", slots={"unmapped_request": ""}, source="boundary", disposition="ask",
                ask={"reason": "continue_without_task"}, confidence=p.confidence, evidence=evidence,
                alternatives=({"act": "continue", "why_lost": "no active task"},), reason=p.reason,
            )
        meaning = slots.get("continue_meaning", "advance")
        # With no task open, only an invitation that READS this meaning
        # may take the continue. None does → a clarification that names the
        # invitation; never a continue handed to an owner that is not there.
        if not view.active_kind:
            from conversation_control_plane.invitation_acceptance_contract import (
                accepting_surfaces,
            )

            if not accepting_surfaces(view.armed, meaning):
                return _mint(
                    act="continue", slots=slots, source="boundary", disposition="ask",
                    ask={"reason": "invitation_not_answered", "meaning": meaning,
                         "armed": sorted(view.armed)},
                    confidence=p.confidence, evidence=evidence, remaining=remaining, reason=p.reason,
                )
        if view.accepts and meaning not in view.accepts:
            return _mint(
                act="continue", slots=slots, source="boundary", disposition="ask",
                ask={"reason": "meaning_not_accepted", "kind": view.active_kind, "meaning": meaning},
                confidence=p.confidence, evidence=evidence, remaining=remaining, reason=p.reason,
            )

    # Evidence reconciliation — confirm or escalate; never swap.
    for rule in EVIDENCE_RULES:
        verdict = rule.check(p, view)
        if isinstance(verdict, tuple) and verdict and verdict[0] == "choose_path":
            return _mint(
                act="choose_path",
                slots={"candidates": [{"act": a, "label": ""} for a in verdict[1]], "clarify_topic": ""},
                source="boundary", confidence=p.confidence, evidence=evidence,
                alternatives=({"act": p.act, "why_lost": f"escalated by {rule.name}: {rule.why}"},),
                remaining=remaining, ledger="none", reason=p.reason,
            )

    # Authority — refuse for this act; never reroute.
    check = view.authority.get(p.act)
    if check is not None:
        code = check() or ""
        if code:
            return _mint(
                act=p.act, slots=slots, source="boundary", disposition="refuse",
                ask={"refusal": code}, confidence=p.confidence, evidence=evidence,
                remaining=remaining, reason=p.reason,
            )

    # Slot verification — a miss asks about the slot; never another act.
    verified = dict(slots)
    _spec = _ACT_SPECS.get(p.act)
    for name in (_spec.ref_slots if _spec is not None else ()):
        ref = str(verified.get(name) or "").strip()
        if not ref:
            continue
        fn = view.verifiers.get(name)
        if fn is None:
            continue
        found = fn(ref) or ""
        if not found:
            return _mint(
                act=p.act, slots=verified, source="boundary", disposition="ask",
                ask={"slot": name, "value": ref, "reason": "not_found"}, confidence=p.confidence,
                evidence=evidence, remaining=remaining, reason=p.reason,
            )
        verified[f"{name}_id"] = found

    # Confidence — a low-confidence consequential act is confirmed first.
    if p.confidence == "low" and act_is_consequential(p.act):
        return _mint(
            act=p.act, slots=verified, source="boundary", disposition="confirm",
            ask={"reason": "low_confidence"}, confidence=p.confidence, evidence=evidence,
            remaining=remaining, reason=p.reason,
        )

    return _mint(
        act=p.act, slots=verified, source="cognition", confidence=p.confidence,
        evidence=evidence, remaining=remaining, ledger=_ledger_effect(p.act, view), reason=p.reason,
        owner=(view.active_agent or ACT_HANDLERS["continue"].owner) if p.act == "continue" else None,
    )


def _ledger_effect(act: str, view: TurnView) -> str:
    """What the act does to the ledger, by kind — state, not meaning."""
    spec = ACT_HANDLERS.get(act)
    if act == "continue":
        return "continue"
    if act in ("abandon", "reset"):
        return "abandon"
    if spec is None or spec.read_only:
        return "none"
    return "suspend" if view.active_kind else "begin"


def mint_finite(act: str, slots: Mapping[str, Any], *, rule: str, view: TurnView) -> ResolvedTurnDecision:
    """A product fact the caller resolved (a payload, a forced re-entry)."""
    return _address(_mint(
        act=act, slots=dict(slots or {}), source="finite_fact", confidence="high",
        ledger=_ledger_effect(act, view), reason=f"finite act: {rule}",
    ), view)


def decision_from_trace(trace: Mapping[str, Any]) -> ResolvedTurnDecision:
    """Worker re-entry: the HTTP turn's decision, re-established, not re-made.

    The worker executes what the HTTP turn decided; it never decides again
    (a second decision would be a second authority for the same turn).

    The WHOLE decision crosses — evidence, ask and alternatives too. Readers
    act on the evidence (the committer's entry check reads the router's
    ``material_present`` / ``seed_kind``); dropping it here made the worker
    read a different decision than the HTTP turn made: a description with
    material present reached the committer as "no material".
    """
    act = str(trace.get("act") or "unknown")
    if act not in TURN_ACTS:
        act = "unknown"
    d = ResolvedTurnDecision(
        decision_id=str(trace.get("decision_id") or uuid.uuid4().hex),
        act=act,
        slots=dict(trace.get("slots") or {}),
        owner=str(trace.get("owner") or ACT_HANDLERS[act].owner),
        source=str(trace.get("source") or "cognition"),
        # As decided — a queued "ask" stays an ask; only a missing or unknown
        # value means execute (the worker was handed work to do).
        disposition=(
            str(trace.get("disposition"))
            if trace.get("disposition") in ("execute", "ask", "confirm", "refuse")
            else "execute"
        ),
        confidence=str(trace.get("confidence") or "medium"),
        ask=dict(trace.get("ask") or {}),
        evidence=tuple(dict(e) for e in (trace.get("evidence") or ()) if isinstance(e, Mapping)),
        alternatives=tuple(dict(e) for e in (trace.get("alternatives") or ()) if isinstance(e, Mapping)),
        remaining=tuple(trace.get("remaining") or ()),
        ledger=str(trace.get("ledger") or "none"),
        reason="re-established on worker re-entry",
        addressed_kind=str(trace.get("addressed_kind") or ""),
    )
    _turn_decision.set(d)
    _handler_log.set([])
    return d


# ---------------------------------------------------------------------------
# Claimants — the leaves that used to claim a turn on free text. Each may run
# only for the acts it serves (one table).
# Entry: claimant -> {act: None (any slots) | (slot, frozenset(values))}.
# ---------------------------------------------------------------------------

CLAIMANT_ACTS = _tables.declare("decision.claimant_acts", _tables.MAP,
    'Claimant -> {act: None (any slots) | (slot, values)}: which host leaves may claim a turn, and for which acts.',
)


def claimant_serves(claimant: str, decision: Optional[ResolvedTurnDecision] = None) -> bool:
    """Whether a leaf may run for this turn: only for the acts it serves."""
    d = decision or get_turn_decision()
    if d is None:
        return False
    rows = CLAIMANT_ACTS.get(claimant) or {}
    if d.act not in rows:
        return False
    cond = rows[d.act]
    if cond is None:
        return True
    slot, values = cond
    return str((d.slots or {}).get(slot) or "") in values


def get_turn_decision() -> Optional[ResolvedTurnDecision]:
    """The turn's decision. Consumers read this — never a router field."""
    return _turn_decision.get()


def enter_handler(name: str) -> None:
    """Every handler calls this on entry; the turn asserts exactly one."""
    log = _handler_log.get()
    if log is None:
        log = []
        _handler_log.set(log)
    log.append(name)


def handlers_entered() -> tuple[str, ...]:
    return tuple(_handler_log.get() or ())


__all__ = [
    "ACT_HANDLERS", "ACT_ROLES", "ActRegistrationError", "ActSpec", "BOUNDARY_OWNER", "Candidate",
    "CLAIMANT_ACTS", "CONSEQUENTIAL_ACTS", "CONTINUE_MEANINGS", "ChoosePathP", "ContinueP", "EVIDENCE_RULES",
    "Evidence", "EvidenceRule", "HandlerSpec", "KERNEL_ACTS", "KERNEL_CONTINUE_MEANINGS", "Proposal",
    "REF_SLOTS", "RemainingIntent", "ResolvedTurnDecision", "SURFACE_ACTS", "TURN_ACTS", "TurnView",
    "act_is_consequential", "act_opens_surface", "act_role", "act_spec", "act_starts_work", "acts_with_role",
    "claimant_serves", "clear_turn_decision", "decide_turn_act", "decision_from_trace", "decision_topic",
    "enter_handler", "evidence_describes_material", "extend_kernel_act", "finite_acts", "get_turn_decision",
    "handlers_entered", "mint_finite", "parse_proposal", "proposal_model", "proposal_models",
    "proposal_schema_errors", "proposal_slots", "register_acts", "register_continue_meanings",
    "register_evidence", "register_evidence_rule", "register_finite_act", "resolve_finite_act",
]
