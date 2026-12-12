"""Post-complete pin re-entry open authority.

**Failure class:** after the draft stream's work COMPLETEs, its identity pin is
still present; the user asks about **that** work (advice on it). Code opened a
greenfield draft because a draft signal / content entry fired without a pin
open-gate.

**Law (a contract, not a phrase list):**

1. **Sole-continue** while ``active_task.kind`` lives.
2. **After complete**, pin is **pin-resume** identity — not sole-continue.
3. **A greenfield draft open** (``begin_task`` of the draft kind) when an
   identity pin is present is allowed **only** for **new process** signals
   from cognition (enums below) — never as default for “about pin.”
4. Cognition owns labels (``task_intent``, ``builder_entry``, ``read_kind``,
   the draft request). Code owns **whether open is permitted**.
5. **No phrase lists** for “advise / improve / this one.”

**Open allow table (pin present + greenfield):**

| Cognition shape | May the draft kind open? |
|-----------------|-------------------------|
| ``read_kind`` in pin-bound set | **No** (about the saved work) |
| ``task_intent=new_task`` + ``builder_entry=entry|show_example`` | **Yes** (explicit new-process entry chip) |
| ``task_intent=new_task`` + ``builder_entry=content`` + **process body** | **Yes** (paste/shape — not advice-on-pin) |
| ``task_intent=new_task`` + ``content`` without process body | **No** — LLM often mislabels "about pin" as new_task+content |
| The host released this turn (finished cycle / ``new_process``) + draft signal | **Yes** — the leftover identity is not the subject |
| draft signal alone / continue / unclear with pin | **No** — fall through to pin-bound leaves |

**Process body** = code-owned shape (the host's ``material`` answer ``spec`` or long multi-line
paste) — not a phrase list. Short advisory asks on a pin never open a draft.

**Hydration:** after COMPLETE, ``active_task`` is empty — kind is **not** on the ledger
owner. Pin + thread_posture in turn_memory are Present; cognition must label
about-pin vs new-process; code owns open permission (this table).

"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import HOST as _HOST
import logging
from typing import Any, Final, Mapping

logger = logging.getLogger(__name__)


# builder_entry values that mean the user is supplying new material to draft from.
# Public because a host's continue reader may map the same grammar to its own
# ``new_process`` meaning — two copies of this set would drift, and the whole
# point of a register is that there is one.
NEW_PROCESS_BUILDER_ENTRY: Final[frozenset[str]] = frozenset({
    "content",
    "entry",
    "show_example",
})
_NEW_PROCESS_BUILDER_ENTRY: Final[frozenset[str]] = NEW_PROCESS_BUILDER_ENTRY

# Explicit "start new process" entry (chip / show example) — no body required.
_NEW_PROCESS_ENTRY_WITHOUT_BODY: Final[frozenset[str]] = frozenset({
    "entry",
    "show_example",
})

IDENTITY_PIN_KEYS = _tables.declare("pins.identity_keys", _tables.SEQUENCE,
    'Context keys whose non-empty value binds the conversation to a saved piece of work (pin-resume).',
)
IDENTITY_PIN_NESTED_KEYS = _tables.declare("pins.identity_nested_keys", _tables.MAP,
    'Context container key -> the keys inside it whose non-empty value is an identity pin.',
)


def workflow_identity_pin_present(context: Mapping[str, Any] | None) -> bool:
    """True when the conversation binds a saved work identity (pin-resume).

    The keys are the host's: ``pins.identity_keys`` at the top of the context, and
    ``pins.identity_nested_keys`` (container key -> keys) one level down.
    """
    if not isinstance(context, dict):
        return False
    for key in IDENTITY_PIN_KEYS:
        val = context.get(key)
        if isinstance(val, str) and val.strip():
            return True
    for container, keys in IDENTITY_PIN_NESTED_KEYS.items():
        nested = context.get(container)
        if isinstance(nested, dict):
            for key in keys:
                val = nested.get(key)
                if isinstance(val, str) and val.strip():
                    return True
    return False


def process_body_supports_new_draft(query: str | None) -> bool:
    """Code-owned process-paste shape — not natural-language meaning.

    When an identity pin sits, ``builder_entry=content`` alone is insufficient:
    the model often labels advice-on-pin as content. Require a process body
    (the host's ``spec`` material, or a long multi-line paste) before opening a draft.
    """
    q = (query or "").strip()
    if not q:
        return False
    from conversation_control_plane.turn_roles import SPEC, material

    if SPEC in material(q):
        return True
    # Long multi-line freeform process description without numbered headings
    if len(q) >= 200 and ("\n" in q or q.count(".") >= 3):
        return True
    return False


def thread_posture(context: Mapping[str, Any] | None) -> str:
    """Code-owned thread posture for hydration (Present, not LLM authority).

    - ``sole_continue`` — active_task.kind owns the stream
    - ``pin_resume`` — no owner, identity pin present
    - ``greenfield`` — no owner, no pin
    """
    ctx = context if isinstance(context, Mapping) else {}
    active = ctx.get("active_task")
    if isinstance(active, dict):
        kind = str(active.get("kind") or "").strip()
        if kind:
            return "sole_continue"
    if workflow_identity_pin_present(ctx):
        return "pin_resume"
    return "greenfield"


def _decided_draft_entry() -> str:
    """The decided draft act as an entry shape; "none" for any other act.

    One decision names one act. ``show_example`` is the example entry;
    ``draft_work`` is ``content`` when cognition saw material (router evidence)
    and ``entry`` otherwise. No decision (direct callers) → "none".
    """
    try:
        from conversation_control_plane.turn_decision_contract import (
            act_role,
            evidence_describes_material,
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return "none"
    if d is None:
        return "none"
    role = act_role(d.act)
    if role == "example":
        return "show_example"
    if role != "draft":
        return "none"
    ev = next(
        (e for e in (d.evidence or ()) if isinstance(e, Mapping) and e.get("from") == "router"),
        {},
    )
    if evidence_describes_material(ev):
        return "content"
    return "entry"


def draft_advance_yields_to_question() -> bool:
    """True when the draft stream must not claim this turn.

    The question is cognition's — the decided act is ``explain``. The
    composed-concept arbitration (a concept label beside a draft label) and the ``?`` geometry read were second
    readers of the same turn; one act cannot carry both, and a question mark
    is not a meaning.
    """
    try:
        from conversation_control_plane.turn_decision_contract import (
            act_role,
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return False
    return d is not None and act_role(d.act) == "explain"


def _greenfield_open_blocked(
    *,
    context: Mapping[str, Any] | None,
    query: str | None,
    entry: str,
) -> str | None:
    """None when a greenfield draft may open for this entry shape, else why not."""
    if entry not in _NEW_PROCESS_BUILDER_ENTRY:
        return "no_draft_act"
    from conversation_control_plane.kind_spec import KIND_REGISTRY, draft_stream

    try:
        _ok, _why = _HOST.authority.may_open(draft_stream()[0], context=context, query=query or "")
        if not _ok:
            return _why or "the host refuses to open a draft here"
    except Exception:  # noqa: BLE001
        logger.debug("_greenfield_open_blocked: authority probe skipped", exc_info=True)
    _open = (context or {}).get("active_task") if isinstance(context, Mapping) else None
    _open_spec = KIND_REGISTRY.get(str((_open or {}).get("kind") or "")) if isinstance(_open, Mapping) else None
    if _open_spec is not None and _open_spec.left_by_draft_act:
        # A decided draft act leaves this kind outright.
        return None
    if not workflow_identity_pin_present(context):
        return None
    # The host already released this turn (a finished cycle or new_process).
    # Leftover identity pins are not the subject — they were the previous
    # cycle's identity.
    try:
        if _HOST.work.released_this_turn():
            return None
    except Exception:  # noqa: BLE001
        logger.debug("_greenfield_open_blocked: best-effort step skipped", exc_info=True)
    # Explicit entry chip / show example — user chose "new process" ceremony.
    if entry in _NEW_PROCESS_ENTRY_WITHOUT_BODY:
        return None
    # content requires submitted material. Without it, advice about the pinned
    # work ("for this one") stays pin-bound.
    if process_body_supports_new_draft(query):
        return None
    return (
        "pin_reentry: pin present + content without process body — "
        "treat as about-pin (not new Draft IR); class post_complete_pin_greenfield_drafting"
    )


def may_begin_greenfield_drafting(
    *,
    context: Mapping[str, Any] | None,
    query: str | None = None,
) -> bool:
    """Whether code may begin the draft kind on this turn.

    Only a decided ``draft_work`` / ``show_example`` opens a draft.
    Under an identity pin, entry/example opens; content needs a
    process body. A pin-bound read cannot reach here — it is a different act.
    """
    return _greenfield_open_blocked(
        context=context, query=query, entry=_decided_draft_entry(),
    ) is None


def drafting_open_blocked_reason(
    *,
    context: Mapping[str, Any] | None,
    query: str | None = None,
) -> str | None:
    """Human/debug reason when a draft open is refused; None if allowed or no draft act."""
    why = _greenfield_open_blocked(
        context=context, query=query, entry=_decided_draft_entry(),
    )
    return None if why == "no_draft_act" else why


# Keys that may ride on a draft open's extra payload for open authority only —
# never persisted into the draft task's ledger payload.
_KERNEL_OPEN_AUTHORITY_KEYS: Final[frozenset[str]] = frozenset({
    "live_query",
    "open_query",
    "task_intent",
    "read_kind",
    "route_intent",
})
DRAFT_OPEN_TRANSPORT_KEYS = _tables.declare("pins.draft_open_transport_keys", _tables.SET,
    "The host's extra keys that ride on a draft open for authority only and are never written to the ledger.",
)


class _OpenAuthorityKeys:
    """The kernel's open-authority keys and the host's, read live."""

    def _all(self) -> frozenset[str]:
        return _KERNEL_OPEN_AUTHORITY_KEYS | frozenset(DRAFT_OPEN_TRANSPORT_KEYS)

    def __contains__(self, key: object) -> bool:
        return key in self._all()

    def __iter__(self):
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())


DRAFTING_OPEN_AUTHORITY_KEYS = _OpenAuthorityKeys()


def strip_drafting_open_authority_keys(
    payload: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Drop open-authority transport keys before ledger write."""
    if not isinstance(payload, Mapping):
        return {}
    return {
        k: v
        for k, v in payload.items()
        if k not in DRAFTING_OPEN_AUTHORITY_KEYS
    }


def should_collapse_hollow_sticky_drafting(
    *,
    active_task: Mapping[str, Any] | None,
    context: Mapping[str, Any] | None,
    query: str | None,
) -> bool:
    """True when a sticky draft under a pin must not sole-continue this turn.

    A false open leaves a draft task without steps; a question about the
    pinned work then continued it into a greenfield draft (worse). Collapse
    so pin-resume leaves (proposal_options) can deliver.

    Keep sticky when draft has steps, live query is process body, or content-
    strength advance chip is armed.
    """
    if not isinstance(active_task, Mapping):
        return False
    from conversation_control_plane.kind_spec import draft_stream

    _draft_kind = draft_stream()[0]
    if not _draft_kind or str(active_task.get("kind") or "").strip() != _draft_kind:
        return False
    if not workflow_identity_pin_present(context):
        return False
    payload = active_task.get("payload") if isinstance(
        active_task.get("payload"), Mapping,
    ) else {}
    draft = payload.get("draft") if isinstance(payload, Mapping) else None
    if isinstance(draft, dict) and draft.get("steps"):
        # Write-time package quality: stamped hollow/force_draft still collapses
        # even when a leftover steps key exists (stale dual stamp).
        # The host says whether the stepped payload is the person's own work; a stamped
        # non-user package falls through to collapse unless the turn is a process body.
        try:
            if _HOST.work.is_users_own(payload if isinstance(payload, Mapping) else None):
                return False
        except Exception:  # noqa: BLE001
            return False
    if process_body_supports_new_draft(query):
        return False
    q = str(query or "").strip()
    from conversation_control_plane.turn_roles import ADVANCE, CONTROL, finite_act

    if finite_act(
        q, payload=dict(payload) if isinstance(payload, Mapping) else None,
    ) & {CONTROL, ADVANCE}:
        return False
    return True


def may_ensure_drafting_open(
    *,
    context: Mapping[str, Any] | None,
    live_query: str | None,
    intake_seed: str | None = None,
    domain: str | None = None,
) -> tuple[bool, str | None]:
    """Gate for the host's greenfield draft open.

    **Law:** under an identity pin,
    **this turn's live query** is the only text that may prove process body.
    Stale ``intake_seed`` (prior COMPLETE stream paste) must **not** invent a
    new-process open and pass the gate.

    The decided draft act wins. Without one (a continue on an open
    draft, or no chat turn), the sink is already the draft: under a pin it
    opens only on a live process body; with no pin it opens.

    Returns ``(allowed, block_reason|None)``.
    """
    live = str(live_query or "").strip()
    seed = str(intake_seed or domain or "").strip()
    pin = workflow_identity_pin_present(context)
    if pin and not live:
        # Fail closed without a live turn text — cannot prove new process.
        return (
            False,
            "pin_reentry: ensure_drafting open requires live_query under "
            "workflow pin (stale intake_seed alone cannot open Draft IR); "
            "class post_complete_pin_greenfield_drafting",
        )
    # Process body proof under a pin: live turn only — never seed.
    body = live if pin else (live or seed)
    entry = _decided_draft_entry()
    if entry == "none":
        if not pin:
            entry = "entry"
        elif process_body_supports_new_draft(live):
            entry = "content"
    why = _greenfield_open_blocked(context=context, query=body, entry=entry)
    if why is None:
        return True, None
    if why == "no_draft_act":
        why = (
            "pin_reentry: workflow identity pin present — refuse greenfield drafting "
            "without a decided draft act or a live process body "
            "(class post_complete_pin_greenfield_drafting)"
        )
    return False, why
