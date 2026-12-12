"""Pre-decide exclusive owner — an allow-list, not a growing list of suppressions.

**Smell (dispatch order as policy):** each steal adds ``if open_X: skip_Y``
or inserts another short-circuit in call order. Correct for one incident; O(N²)
interactions across the host's early leaves.

**Seal:** project one owner for the turn, then allow only pre-decide
dispatches on that owner's allow-set. Sticky owners are **fail-closed**:
unknown / foreign leaves are denied. Greenfield ``default`` is fail-open
(all pre-decide matchers may run). Extend this table — never add
``exclusive_owner_blocks_<leaf>_early``.

Doctrine: the dispatch-order anti-pattern (call order is never policy) ·
``delivery_order_contract.turn_owner_from_decision`` (post-decide sibling).
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import HOST as _HOST
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Mapping

# ---------------------------------------------------------------------------
# Owner ids. The kernel names one: ``default`` (greenfield). Every other owner is a host
# id: a kind's exclusive owner (``pins.kind_to_exclusive_owner``), an armed ask's owner, the
# draft stream's successor kind while the committer holds a gate, or a row of the tables below.
# ---------------------------------------------------------------------------

OWNER_DEFAULT = "default"

KIND_OWNERS = _tables.declare("pre_decide.kind_owners", _tables.MAP,
    "Ledger kind -> the pre-decide owner it projects, checked before the committer's gates.",
)
KIND_PREFIX_OWNERS = _tables.declare("pre_decide.kind_prefix_owners", _tables.MAP,
    "Ledger kind prefix -> the pre-decide owner every kind starting with it projects.",
)
COMMITTER_AGENTS = _tables.declare("pre_decide.committer_agents", _tables.SET,
    "Agents besides the draft stream's committer whose open task projects the committer's owner.",
)
COMMITTER_GATE_PHASES = _tables.declare("pre_decide.committer_gate_phases", _tables.SET,
    "Phases of the committer's task that hold the turn as its gate (lower case).",
)
AMBIENT_IDENTITY_KEYS = _tables.declare("pre_decide.ambient_identity_keys", _tables.SEQUENCE,
    "Ambient context keys (last read identities) dropped while a sticky owner holds the turn.",
)
COMMITTER_AMBIENT_CACHES = _tables.declare("pre_decide.committer_ambient_caches", _tables.MAP,
    "Context container -> the target types for which it is dropped while the committer holds the turn.",
)


def _committer_owner() -> str:
    """The owner a committer gate projects: the draft stream's successor kind ("" when none)."""
    from conversation_control_plane.kind_spec import draft_stream

    return draft_stream()[1]


def _kind_owner(kind: str) -> str:
    owner = KIND_OWNERS.get(kind)
    if owner:
        return str(owner)
    for prefix, owner in KIND_PREFIX_OWNERS.items():
        if prefix and kind.startswith(prefix):
            return str(owner)
    return ""

STICKY_PRE_DECIDE_OWNERS = _tables.declare("pre_decide.sticky_owners", _tables.SET,
    'Owners that hold the turn fail-closed: under one, only allowed pre-decide dispatches run.',
)

STICKY_UNIVERSAL_OK = _tables.declare("pre_decide.universal_ok", _tables.SET,
    'Pre-decide dispatches allowed under every sticky owner.',
)

PRE_DECIDE_ALLOWED_EXTRA_BY_OWNER = _tables.declare("pre_decide.extra_by_owner", _tables.SET_MAP,
    'Sticky owner -> further pre-decide dispatches allowed under it.',
)







@dataclass(frozen=True)
class PreDecideTurnOwner:
    """Projected exclusive owner for pre-decide filtering."""

    owner_id: str
    reason: str = ""


def project_pre_decide_owner(
    db: Any = None,
    *,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
    context: Mapping[str, Any] | None = None,
    query: str = "",
) -> PreDecideTurnOwner:
    """Project who owns this turn before pre-decide short-circuits run.

    Priority:
    1. The committer's open gates (``pre_decide.committer_gate_phases``)
    2. Sole-continue mid-flight (the draft stream and the host's kinds) as continue
    3. default (greenfield — all pre-decide leaves may claim)
    """
    ctx = dict(context) if isinstance(context, Mapping) else {}

    try:
        if db is not None and tenant_id and conversation_id:
            if _HOST.pending.gate_holds(
                db,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                context=ctx,
                query=query or "gate",
            ):
                return PreDecideTurnOwner(
                    _committer_owner() or OWNER_DEFAULT,
                    "open_authoring_gate",
                )
    except Exception:  # noqa: BLE001
        # Fail soft: missing pending / DB → fall through to ledger sole-continue.
        return PreDecideTurnOwner(OWNER_DEFAULT, "authoring_probe_failed")

    # A host-armed create step owns the turn — even without a ledger kind.
    try:
        from conversation_control_plane.armed_ask import PRE_DECIDE

        _ask = _HOST.asks.armed(PRE_DECIDE, context=ctx, query=query or "")
        if _ask is not None:
            return PreDecideTurnOwner(_ask.owner or _ask.agent, _ask.label)
    except Exception:  # noqa: BLE001
        pass

    active = ctx.get("active_task")
    if isinstance(active, dict):
        kind = str(active.get("kind") or "").strip()
        agent = str(active.get("agent") or "").strip()
        awaiting = str(active.get("awaiting") or "").strip()
        phase = str(active.get("phase") or "").strip().lower()
        _owner = _kind_owner(kind) if kind else ""
        if _owner:
            return PreDecideTurnOwner(_owner, f"ledger_kind={kind}")
        from conversation_control_plane.kind_spec import draft_stream

        _draft, _succ, _committer = draft_stream()
        if _succ and (kind == _succ or (agent and agent in ({_committer} | set(COMMITTER_AGENTS)))):
            if awaiting and awaiting not in ("", "in_progress"):
                return PreDecideTurnOwner(_succ, f"ledger_awaiting={awaiting}")
            if phase in COMMITTER_GATE_PHASES:
                return PreDecideTurnOwner(_succ, f"ledger_phase={phase}")

    try:
        from conversation_control_plane.multi_turn_stream_contract import (
            sole_continue_blocks_entity_resolve,
        )
        from conversation_control_plane.task_pin_contract import (
            exclusive_owner_for_active_kind,
        )

        if sole_continue_blocks_entity_resolve(ctx, task_intent="continue"):
            mapped = exclusive_owner_for_active_kind(
                ctx, task_intent="continue",
            ) or OWNER_DEFAULT
            if mapped and mapped != "default":
                return PreDecideTurnOwner(
                    str(mapped),
                    "sole_continue_mid_flight",
                )
            kind = ""
            if isinstance(active, dict):
                kind = str(active.get("kind") or "").strip()
            if kind:
                return PreDecideTurnOwner(kind, "sole_continue_kind")
    except Exception:  # noqa: BLE001
        # Fail soft: sole-continue helpers must not break owner projection.
        return PreDecideTurnOwner(OWNER_DEFAULT, "sole_continue_probe_failed")

    return PreDecideTurnOwner(OWNER_DEFAULT, "greenfield")


def pre_decide_dispatch_allowed(
    owner: PreDecideTurnOwner | str,
    dispatch: str,
) -> bool:
    """True when this pre-decide dispatch may run under the projected owner.

    * **default / greenfield** — fail-open (all dispatches may match).
    * **sticky owners** — fail-closed: only ``STICKY_UNIVERSAL_OK`` +
      ``PRE_DECIDE_ALLOWED_EXTRA_BY_OWNER[owner]``.
    """
    oid = (
        owner.owner_id if isinstance(owner, PreDecideTurnOwner) else str(owner or "")
    ).strip() or OWNER_DEFAULT
    d = (dispatch or "").strip()
    if not d:
        return False
    if oid == OWNER_DEFAULT or oid not in STICKY_PRE_DECIDE_OWNERS:
        return True
    if d in STICKY_UNIVERSAL_OK:
        return True
    extra = PRE_DECIDE_ALLOWED_EXTRA_BY_OWNER.get(oid) or frozenset()
    return d in extra


def foreign_pre_decide_blocked(
    owner: PreDecideTurnOwner | str,
    dispatch: str,
) -> bool:
    """Inverse of :func:`pre_decide_dispatch_allowed`."""
    return not pre_decide_dispatch_allowed(owner, dispatch)


def pre_decide_family_any_allowed(
    owner: PreDecideTurnOwner | str,
    family: frozenset[str] | set[str] | tuple[str, ...],
) -> bool:
    """True if *any* dispatch in a foreign family is allowed under owner.

    Host gauntlet: skip an entire family (e.g. catalog list/continuum NLP)
    with **one** table consult — not a suppression per leaf.
    Greenfield default → True (family may run). Sticky + no EXTRA → False.
    """
    for d in family:
        if pre_decide_dispatch_allowed(owner, str(d)):
            return True
    return False


def project_and_allow(
    db: Any = None,
    *,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
    context: Mapping[str, Any] | None = None,
    query: str = "",
    dispatch: str,
) -> tuple[PreDecideTurnOwner, bool]:
    """Convenience: project owner + whether dispatch is allowed."""
    owner = project_pre_decide_owner(
        db,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        context=context,
        query=query,
    )
    return owner, pre_decide_dispatch_allowed(owner, dispatch)


def scrub_ambient_identity_for_sticky_owner(
    context: Mapping[str, Any] | None,
    owner: PreDecideTurnOwner | str,
) -> dict[str, Any]:
    """Drop ambient last_read identity while a sticky owner holds the turn.

    After a past steal, ``last_read_workflow_*`` can still point at a foreign
    graph (Help Desk). Sticky authoring/sole-continue must not feed that into
    sim residual. Returns a shallow copy; leaves ledger ``active_task`` intact.
    """
    oid = (
        owner.owner_id if isinstance(owner, PreDecideTurnOwner) else str(owner or "")
    ).strip()
    ctx = dict(context) if isinstance(context, Mapping) else {}
    if oid not in STICKY_PRE_DECIDE_OWNERS:
        return ctx
    for k in AMBIENT_IDENTITY_KEYS:
        ctx.pop(k, None)
    # The committer mid-ladder: drop an ambient inspect cache (committed-read residue).
    if oid and oid == _committer_owner():
        for container, target_types in COMMITTER_AMBIENT_CACHES.items():
            cached = ctx.get(container)
            if isinstance(cached, dict) and str(cached.get("target_type") or "") in tuple(target_types):
                ctx.pop(container, None)
    return ctx



# ---------------------------------------------------------------------------
# Cognition-before-ambient-pin ordering law
# ---------------------------------------------------------------------------
#
# ``pre_decide_dispatch_allowed`` fails **open** on a greenfield owner, which is
# correct: with no sticky ledger owner, any leaf may match. But that leaves
# *call order* as the only tie-break, and a leaf keyed on an **ambient context
# pin** can therefore own a turn that cognition has not seen yet.
#
# For example: an ambient pin is set, a leaf keyed on it returns the turn
# before the router runs, and a plainly spelled "who am i" comes back as a
# request for the pinned input. No ledger owner existed, so no allow-table
# could intervene.
#
# **Law.** A pre-decide leaf that opens on an ambient context pin — rather than
# on a finite token, chip, or id — must not run before cognition has classified
# the turn, and must yield when cognition names a read kind that owns delivery.
# Finite/chip leaves are unaffected: they need no classification, and paying an
# LLM hop before them would be a latency regression for no authority gain.
#
# Extend the two tables below. Do **not** re-order the ladder to fix the next
# incident — call-order as policy is the anti-pattern.


AMBIENT_PIN_PRE_DECIDE_DISPATCHES = _tables.declare("pre_decide.ambient_pin_dispatches", _tables.SET,
    'Pre-decide dispatches that open on an ambient context pin rather than a chip or id; they run after cognition.',
)

AMBIENT_PIN_DISPATCH_SURFACES = _tables.declare("pre_decide.ambient_pin_dispatch_surfaces", _tables.SET_MAP,
    'Ambient-pin dispatch -> the owners it serves; it yields when cognition named an owner outside them.',
)

COGNITION_OWNED_READ_KINDS_TABLE = _tables.declare("pre_decide.cognition_owned_read_kinds", _tables.SET,
    "Read kinds that own delivery once cognition names them: the host delivers them early and an ambient-pin leaf yields to them.",
)
KIND_NAMED_OWNERS = _tables.declare("pre_decide.kind_named_owners", _tables.SET_MAP,
    'Open kind -> the owners its state names for an unlabelled continuation.',
)


def cognition_owned_read_kinds() -> frozenset[str]:
    """The host's early surface read kinds (a declared table, read live)."""
    return COGNITION_OWNED_READ_KINDS_TABLE


def __getattr__(name: str):
    if name == "COGNITION_OWNED_READ_KINDS":
        return cognition_owned_read_kinds()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def cognition_named_owners(
    *,
    read_kind: str | None = None,
    discovery_kind: str | None = None,
    product_concept_kind: str | None = None,
    exclusive_owner: str | None = None,
) -> frozenset[str]:
    """Every owner cognition named for **this** turn, across all its fields.

    "Cognition spoke" is not one field. A turn can be labelled by ``read_kind``,
    ``discovery_kind``, ``product_concept_kind`` or an exclusive owner, and a
    pin-driven leaf that only consults ``read_kind`` is blind to three of them
    — a turn named only by ``discovery_kind`` would otherwise walk past the
    ambient-pin seal.
    """
    named: set[str] = set()
    for value in (read_kind, discovery_kind, product_concept_kind, exclusive_owner):
        v = (value or "").strip().lower()
        if v and v not in ("none", "default", "unclear"):
            named.add(v)
    return frozenset(named)


def ambient_pin_dispatch_allowed(
    dispatch: str,
    *,
    read_kind: str | None = None,
    discovery_kind: str | None = None,
    product_concept_kind: str | None = None,
    exclusive_owner: str | None = None,
) -> bool:
    """False when cognition named an owner outside this leaf's own surfaces.

    Non-ambient dispatches are unaffected — this is not a second allow-table
    for the whole ladder, only the yield rule for pin-driven leaves.

    **The law:** a pin says *what we were doing*, never *what to do now*. When
    the classifier has already named an owner for this turn, an ambient pin has
    nothing left to decide.
    """
    d = (dispatch or "").strip()
    if d not in AMBIENT_PIN_PRE_DECIDE_DISPATCHES:
        return True
    named = cognition_named_owners(
        read_kind=read_kind,
        discovery_kind=discovery_kind,
        product_concept_kind=product_concept_kind,
        exclusive_owner=exclusive_owner,
    )
    if not named:
        return True
    own = AMBIENT_PIN_DISPATCH_SURFACES.get(d, frozenset())
    return bool(named <= own)


__all__ = [
    "named_acts_continue_task_kind",
    "named_acts_are_foreign_to_task_kind",
    "OWNER_DEFAULT",
    "AMBIENT_PIN_DISPATCH_SURFACES",
    "cognition_named_owners",
    "AMBIENT_PIN_PRE_DECIDE_DISPATCHES",
    "COGNITION_OWNED_READ_KINDS",  # noqa: F822 — module __getattr__ (read from the host)
    "PRE_DECIDE_ALLOWED_EXTRA_BY_OWNER",
    "PreDecideTurnOwner",
    "STICKY_PRE_DECIDE_OWNERS",
    "STICKY_UNIVERSAL_OK",
    "ambient_pin_dispatch_allowed",
    "foreign_pre_decide_blocked",
    "free_text_family_may_run",
    "pre_decide_dispatch_allowed",
    "pre_decide_family_any_allowed",
    "project_and_allow",
    "project_pre_decide_owner",
    "scrub_ambient_identity_for_sticky_owner",
]


# ---------------------------------------------------------------------------
# Cognition before free-text claimants
# ---------------------------------------------------------------------------

#: Kill-switch. ``0`` restores the older order (claimants decide first).
COGNITION_FIRST_ENV = "BOT0_COGNITION_BEFORE_FREE_TEXT_CLAIMANTS"

FREE_TEXT_CLAIMANT_SURFACES = _tables.declare("pre_decide.free_text_claimant_surfaces", _tables.SET_MAP,
    "Free-text claimant -> the owners it may serve when the turn's state names owners.",
)

#: Acts that name no product owner. A ``continue`` is the open task's
#: own reply, control acts move the ledger, and converse / off_platform /
#: unknown name nothing a claimant could serve. Every other act IS the named
#: owner — the decision has exactly one, so "which labels did cognition set"
#: is no longer a question. (Replaces ``named_owners_for_turn`` over legacy
#: labels and its ``AUTHORITY_UNCOUNTED_ACT_FLAGS`` debt list.)
NAMELESS_ACTS: frozenset[str] = frozenset({
    "continue", "abandon", "resume", "handoff", "reset",
    "converse", "off_platform", "unknown",
})


TASK_KIND_CONTINUING_ACTS = _tables.declare("pre_decide.task_kind_continuing_acts", _tables.SET_MAP,
    'Kind -> the decided acts that continue it rather than leave it.',
)


def _decided_act() -> str:
    """The act of the turn's one decision, or "" outside a chat turn."""
    try:
        from conversation_control_plane.turn_decision_contract import (
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return ""
    return str(d.act or "") if d is not None else ""


def named_acts_continue_task_kind(task_kind: str) -> bool:
    """True when the act the turn's decision names is the open task's own work.

    Fails **closed** (returns False) when the decision names no product act
    (``NAMELESS_ACTS``) or there is no decision, so this can only ever RESCUE a
    turn the fallthrough was about to call a side question. It never converts
    an unnamed turn into a continue -- that stays the existing continue
    logic's decision.

    Reads ``get_turn_decision()``; the ``classified=`` legacy signal
    parameter is gone.
    """
    kind = str(task_kind or "").strip()
    if not kind:
        return False
    own = TASK_KIND_CONTINUING_ACTS.get(kind)
    if not own:
        return False
    act = _decided_act()
    if not act or act in NAMELESS_ACTS:
        return False
    return act in own


def named_acts_are_foreign_to_task_kind(task_kind: str) -> bool:
    """True when the turn's decision names an act the open task does not own.

    Golden turn (I8): a named act is the canonical meaning. Process-body
    shape must not reinterpret it into the open owner's work.

    Unnamed turns (``NAMELESS_ACTS``, or no decision) return False so
    process-body salvage may still apply. Named owner acts
    return False (``named_acts_continue_task_kind`` already continues those).
    Named foreign acts return True — detour. The allow-table is
    ``TASK_KIND_CONTINUING_ACTS``, not a per-kind ``if howto``.
    """
    act = _decided_act()
    if not act or act in NAMELESS_ACTS:
        return False
    return not named_acts_continue_task_kind(task_kind)


def free_text_claimant_may_run(claimant: str) -> bool:
    """Whether a free-text claimant may still decide this turn.

    The turn's ONE decision answers this. A claimant runs only for the
    acts it serves (``turn_decision_contract.CLAIMANT_ACTS``). No decision
    means no turn is being decided here (a non-chat caller): fail open, as
    before — no classification means cognition never named an owner. The
    legacy-label branch (``classified=``) was a second reading of the turn
    and is deleted.
    """
    from conversation_control_plane.turn_decision_contract import (
        claimant_serves,
        get_turn_decision,
    )

    if get_turn_decision() is not None:
        return claimant_serves(claimant)
    return True


def state_named_owners(
    context: Any = None,
    *,
    active_task: Any = None,
) -> frozenset[str]:
    """Owners named by code-owned STATE rather than by cognition this turn.

    Cognition labels the turn it can read. A *continuation* inside an open
    thread often carries no label at all — "tell me more, give me more
    information" names nothing (a legacy-label turn with no owner), every
    free-text family gate fails open, and foreign families wake up on a turn
    that plainly belongs to the thread already running.

    For example, a product-knowledge question followed by "tell me more"
    names nothing on the second turn, and that turn paid for planning hops
    from families that could not own it.

    This is a deterministic read of the ledger's own task kind — not a guess
    about what the user meant, and not a phrase list. The open concept thread
    is a fact code wrote on the previous turn. Pass ``active_task`` when the
    HTTP context mirror lags; do not stamp the row onto a local dict.
    """
    _open_kind = (
        str(active_task.get("kind") or "").strip() if isinstance(active_task, Mapping)
        else str(((context or {}).get("active_task") or {}).get("kind") or "").strip()
        if isinstance(context, Mapping) and isinstance((context or {}).get("active_task"), Mapping) else ""
    )
    if _open_kind and KIND_NAMED_OWNERS.get(_open_kind):
        return frozenset(KIND_NAMED_OWNERS[_open_kind])
    # Unlabelled continuation on a live product sole-continue: the ledger
    # kind is the owner. Catalog param-edit / role-impact plans must not
    # fail-open.
    # The draft stream's draft and successor stay empty — the committer may still
    # consult the catalog.
    try:
        from conversation_control_plane.kind_spec import draft_stream
        from conversation_control_plane.task_pin_contract import (
            KIND_TO_EXCLUSIVE_OWNER,
            active_task_kind,
        )

        kind = active_task_kind(
            {"active_task": active_task}
            if isinstance(active_task, dict)
            else context,
        )
        if kind and kind not in set(draft_stream()[:2]):
            owner = str(KIND_TO_EXCLUSIVE_OWNER.get(kind) or "").strip()
            if owner and owner not in {"default", ""}:
                return frozenset({owner})
    except Exception:  # noqa: BLE001
        pass
    return frozenset()


def free_text_family_may_run(
    family: Iterable[str],
    *,
    context: Any = None,
    active_task: Any = None,
) -> bool:
    """Whether any claimant in a free-text family may still decide this turn.

    This is the S1a sibling of ``pre_decide_family_any_allowed``: the sticky
    owner gate skips whole foreign families before cognition; this gate skips
    the same family after the turn has been decided.

    With a decision, a family may run only when one of its claimants
    serves the decided act (``claimant_serves`` — the same table
    ``free_text_claimant_may_run`` reads). The ``classified=`` legacy-signal
    parameter is gone. Without a decision (no chat turn) the gate fails open
    unless code-owned STATE names an owner (``state_named_owners``): then a
    claimant must own every state-named surface.
    """
    import os

    if str(os.getenv(COGNITION_FIRST_ENV, "1")).strip().lower() in ("0", "false", "no"):
        return True
    from conversation_control_plane.turn_decision_contract import (
        claimant_serves,
        get_turn_decision,
    )

    if get_turn_decision() is not None:
        return any(claimant_serves(str(c)) for c in family)
    named = state_named_owners(context, active_task=active_task)
    if not named:
        return True
    for claimant in family:
        own = FREE_TEXT_CLAIMANT_SURFACES.get(str(claimant), frozenset())
        if own and named <= own:
            return True
    return False
