"""When the ledger's open question and a turn label disagree — adjudicate.

An example::

    [assistant] Let's price the intake agent. Describe what it does…
    [user]      It reads about ten lines of text with a language model, then
                writes the result to a database running in the cloud.
    [assistant] **Systems on your saved work.** Tell me a step number and the
                system(s) to add…

The ledger at that moment::

    kind: <pricing kind>   phase: sizing   awaiting: user_confirm

The user answered the question the card had just asked. The router read the
model, the database and the cloud as system names, proposed a systems read
with ``task_intent=detour``, and an early surface read short-circuited
``decide_turn``.

**The guard was already there and already correct.** The pricing kind is a
sole-continue kind, and ``sole_continue_blocks_foreign_surface_start`` returns True for
``task_intent=continue``. It returns False for ``detour`` — so one label was
enough to release it. A guard that yields to a single label is not a guard.

## Why this is adjudication, not precedence

"The ledger wins" is as wrong as "the label wins". A user may legitimately
abandon an open question, and a system that cannot hear that traps them inside
a task — the mirror of the defect being fixed. So the disagreement is resolved
on **evidence of a named act**:

```text
ledger awaiting X   vs   cognition says not-X
  ├─ the user named a different act   → COGNITION_WINS   (a real detour)
  ├─ content carrying no act          → LEDGER_HOLDS     (it is the answer)
  └─ neither provable                 → ASK              (one finite question)
```

## What counts as "naming an act"

An **act** is a thing the user asked to *do*: price something, draft something,
open a pack, set up input state, or ask what something *is*. they are
read off the turn's one decision (``get_turn_decision().act``) — never a
router field.

``explain`` is an act for **foreign-surface** adjudication (a concept answer may
answer *this* turn). It is **not** a sticky-kind departure — asking what a term
means does not Switch/Stay to another agent.

A ``read_kind`` is a **surface**, not an act, and deliberately does not count
while a question is open. That distinction is the whole incident: describing an
agent that talks to a database names a surface without asking for it. **Topic
drift is not intent drift** — naming a thing is not asking about it.

The cost of being wrong is asymmetric, which is why ``ASK`` is the default for
the unprovable middle: a needless question costs one turn, while discarding a
pinned intake loses the user's work and strands the task.

Consumer: the host's early surface-read gate.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from dataclasses import dataclass
from enum import Enum
from typing import Any

ACT_STREAMS = _tables.declare("adjudication.act_streams", _tables.MAP,
    'Decided act -> the kind it continues; deciding it while that kind (or an alias) is open is agreement, not a departure.',
)

#: Acts that do not start a different piece of work: answering the open
#: stream, the control acts, a bounded side question, a concept question
#: (named on its own as ``explain=<kind>``), and the boundary's own acts.
#: Every other decided act — except a surface read, below — is a stated
#: departure ("new task"): ``ActSpec.starts_work`` (the kernel's control acts start none).
def _starts_work(act: str) -> bool:
    from conversation_control_plane.turn_decision_contract import act_starts_work

    return act_starts_work(act)


def _is_surface_act(act: str) -> bool:
    """A surface names a thing; it does not ask for new work (see module doc)."""
    from conversation_control_plane.turn_decision_contract import act_opens_surface

    return act_opens_surface(act)


#: The departure marker for a decided act that starts new work, and for an
#: explicit abandon. (Legacy: ``task_intent=new_task`` / ``abandon``.)
DEPARTURE_NEW_TASK = "new_task"
DEPARTURE_ABANDON = "abandon"


def _role(act: str) -> str:
    from conversation_control_plane.turn_decision_contract import act_role

    return act_role(act)


def _topic(d: Any) -> str:
    from conversation_control_plane.turn_decision_contract import decision_topic

    return decision_topic(d.act, d.slots or {})


def _decision() -> Any:
    from conversation_control_plane.turn_decision_contract import get_turn_decision

    return get_turn_decision()


_KIND_ALIASES = _tables.declare("adjudication.kind_aliases", _tables.SET_MAP,
    'Family name -> kinds treated as one stream when deciding whether an act continues the open task.',
)


def _same_stream(task_kind: str, act_kind: str) -> bool:
    task = (task_kind or "").strip().lower()
    act = (act_kind or "").strip().lower()
    if not task or not act:
        return False
    if task == act:
        return True
    for family in _KIND_ALIASES.values():
        if task in family and act in family:
            return True
    return False

STICKY_KIND_DETOUR_CONCEPTS = _tables.declare("adjudication.sticky_kind_detour_concepts", _tables.SET,
    'Explain topics that are side questions under a sticky kind: answered as a detour, never as Switch/Stay.',
)

SCOPE_ORTHOGONAL_READS = _tables.declare("adjudication.scope_orthogonal_reads", _tables.SET,
    "Surface reads that can never answer the open task's question; they are delivered and the task stays open.",
)


class Verdict(str, Enum):
    LEDGER_HOLDS = "ledger_holds"
    COGNITION_WINS = "cognition_wins"
    ASK = "ask"


@dataclass(frozen=True)
class Adjudication:
    verdict: Verdict
    reason: str
    open_question: str = ""

    @property
    def may_short_circuit(self) -> bool:
        """Only a proven departure may skip the open question."""
        return self.verdict is Verdict.COGNITION_WINS


def ledger_open_question(active_task: Any) -> str:
    """What the ledger is waiting for, or ``""``.

    Deterministic state read — the ledger is the system of record for the
    question it asked, even though it is not the authority on the answer.
    """
    if not isinstance(active_task, dict):
        return ""

    # BOTH spellings. Collectors write ``awaiting_field`` (see
    # control_payload.PAYLOAD_KEYS); this reader
    # only knew ``awaiting``, so a task that WAS tracked and WAS waiting on a
    # named field looked like it had no open question at all.
    #
    # A setup task sat collecting with ``awaiting_field`` set, the user answered
    # it, and the adjudicator — which exists to stop a foreign surface stealing
    # an open question — saw nothing to protect. The turn went to another surface
    # instead, and the setup was never finished.
    for key in ("awaiting", "awaiting_field"):
        val = str(active_task.get(key) or "").strip()
        if val:
            return val
    payload = active_task.get("payload")
    if isinstance(payload, dict):
        for key in ("awaiting", "awaiting_field"):
            val = str(payload.get(key) or "").strip()
            if val:
                return val
    return ""


def named_acts(active_task: Any = None) -> tuple[str, ...]:
    """Acts that would take the user **away** from the open question.

    Read from the turn's one decision. An act naming the stream that
    is already open is agreement, not departure — nothing is named. Surfaces
    (``SURFACE_ACTS``) are not acts — a read names a thing, it does not ask
    for it. Any other act that starts new work carries the ``new_task``
    departure marker; ``abandon`` / ``reset`` carry ``abandon``.
    """
    d = _decision()
    if d is None:
        return ()
    task_kind = ""
    if isinstance(active_task, dict):
        task_kind = str(active_task.get("kind") or "").strip().lower()
    stream = ACT_STREAMS.get(d.act)
    if stream and _same_stream(task_kind, stream):
        return ()  # agreement with the open stream, not a departure
    out: list[str] = []
    if stream:
        out.append(d.act)
    if _role(d.act) == "explain":
        out.append(f"{d.act}={_topic(d)}")
    if d.act in ("abandon", "reset"):
        out.append(DEPARTURE_ABANDON)
    elif _starts_work(d.act) and not _is_surface_act(d.act):
        out.append(DEPARTURE_NEW_TASK)
    return tuple(out)


def sticky_kind_departure_acts(active_task: Any = None) -> tuple[str, ...]:
    """Named acts that would **leave** the sticky stream.

    ``named_acts`` includes ``explain=*`` so a concept question can release
    a foreign surface (answer this turn). That is not a kind change. Filter
    those — plus the departure markers — before sticky-kind ASK.
    """
    from conversation_control_plane.turn_decision_contract import acts_with_role

    topic_markers = tuple(f"{a}=" for a in acts_with_role("explain"))
    return tuple(
        act for act in named_acts(active_task)
        if not (topic_markers and act.startswith(topic_markers))
        and act not in (DEPARTURE_NEW_TASK, DEPARTURE_ABANDON)
    )


def _sticky_kind_is_bounded_detour() -> bool:
    """Concept / side-question detour — the owner holds, not Switch/Stay."""
    d = _decision()
    if d is None:
        return False
    role = _role(d.act)
    if role == "detour":
        return True
    return role == "explain" and _topic(d) in STICKY_KIND_DETOUR_CONCEPTS


def adjudicate_foreign_surface(
    active_task: Any,
    *,
    read_kind: str = "",
) -> Adjudication:
    """Resolve "open question vs foreign surface read" on named-act evidence."""
    question = ledger_open_question(active_task)
    if not question:
        return Adjudication(
            Verdict.COGNITION_WINS, "no open ledger question", "",
        )

    acts = named_acts(active_task)
    if acts and all(a.startswith("explain=") for a in acts):
        # A question ABOUT a concept is a different speech act from an answer
        # to the open question. The ledger
        # keeps its question and re-asks it; this only decides who answers.
        concept = acts[0].split("=", 1)[1]
        return Adjudication(
            Verdict.COGNITION_WINS,
            (
                f"a {concept} question is orthogonal to '{question}' — asking "
                "about a concept is not answering it"
            ),
            question,
        )
    if acts:
        return Adjudication(
            Verdict.COGNITION_WINS,
            f"user named an act: {', '.join(acts)}",
            question,
        )

    surface = (read_kind or "").strip().lower()
    if surface in SCOPE_ORTHOGONAL_READS:
        # Different object entirely — cannot be the answer, so never contested.
        return Adjudication(
            Verdict.COGNITION_WINS,
            f"{surface} is orthogonal to '{question}' — it cannot be the answer",
            question,
        )
    # A kind's continue reader may already name these surfaces as a yield or a
    # detour. Holding them as same-scope "answers" to its open question sent the
    # turn back into that question. Not a global orthogonal row — the draft
    # stream still holds them mid-refinement.
    if surface:
        kind = ""
        if isinstance(active_task, dict):
            kind = str(active_task.get("kind") or "").strip()
        from conversation_control_plane.kind_spec import kind_yields_to_read

        if kind_yields_to_read(kind, surface):
            return Adjudication(
                Verdict.COGNITION_WINS,
                (
                    f"{surface} is a surface the open {kind} yields to — "
                    f"not the answer to '{question}'"
                ),
                question,
            )
    if surface and surface not in ("", "none"):
        # A surface in the same scope as the open question, named without an
        # act. This is the example above: the answer to "describe the
        # agent" mentioned two systems by name, and the systems surface for
        # that same work claimed the turn.
        return Adjudication(
            Verdict.ASK,
            (
                f"awaiting '{question}' and a same-scope surface ({surface}) "
                "was named without an act — unprovable from labels alone"
            ),
            question,
        )

    # The concept-question case is answered above from the decided
    # ``explain`` act; the former re-read of the concept label here was a
    # second reading of the same fact and is deleted.

    return Adjudication(
        Verdict.LEDGER_HOLDS,
        f"awaiting '{question}' and no act was named — this is the answer",
        question,
    )


def foreign_surface_may_short_circuit(
    active_task: Any,
    *,
    read_kind: str = "",
) -> bool:
    """Whether an early surface read may skip ``decide_turn``.

    ``False`` does **not** cancel the read — it removes the *short-circuit*, so
    the turn continues through the full ladder where sole-continue ownership is
    resolved properly. Nothing is trapped; a pre-decide shortcut is declined.
    """
    return adjudicate_foreign_surface(
        active_task, read_kind=read_kind,
    ).may_short_circuit


_DEPARTURE_AGENT = _tables.declare("adjudication.departure_agent", _tables.MAP,
    'Decided act -> the agent that takes the turn when the act departs from the open task.',
)


def departure_target_agent(active_task: Any = None) -> str:
    """Agent for a decided different-stream act, or ``\"\"``."""
    for act in named_acts(active_task):
        if act in _DEPARTURE_AGENT:
            return _DEPARTURE_AGENT[act]
    return ""


def adjudicate_sticky_kind_change(
    active_task: Any,
) -> Adjudication:
    """Sole-continue kind vs cognition naming a different product stream.

    Cognition proposes the act; the decision boundary decides it;
    code owns the transition. **Not** a
    per-kind suppress (a guard for one kind would miss
    the other sole-continue kinds).

    Stream-resolution labels, not a 15th dispatch veto:

    * **continue** — answers the open question of this stream. HOLD.
    * **bounded detour** (``explain`` of product knowledge, a capability
      side question) — HOLD; the owner is preserved. Not a kind change.
    * **an act that starts new work / handoff** — leave this stream for
      another. ASK Switch/Stay. Do not silent ``begin_task``.
    * **abandon / reset** — COGNITION_WINS (existing path).
    """
    kind = ""
    if isinstance(active_task, dict):
        kind = str(active_task.get("kind") or "").strip().lower()
    try:
        from conversation_control_plane.task_pin_contract import (
            SOLE_CONTINUE_KINDS,
        )
    except Exception:  # noqa: BLE001
        SOLE_CONTINUE_KINDS = frozenset()
    if not kind or kind not in SOLE_CONTINUE_KINDS:
        return Adjudication(
            Verdict.COGNITION_WINS, "no sticky sole-continue kind", kind,
        )

    # The turn's one decision. Its act is the stream-resolution label.
    d = _decision()
    act = d.act if d is not None else ""
    departures = sticky_kind_departure_acts(active_task)

    if act in ("abandon", "reset"):
        return Adjudication(Verdict.COGNITION_WINS, "cognition abandon", kind)
    # A concept thread is sticky Q&A, not a mid-flight product stream. A decided
    # draft act must complete it and open the owner once —
    # Switch/Stay then handing the turn to the front door loses the draft.
    if kind == "concept_thread" and _role(act) in ("draft", "example"):
        return Adjudication(
            Verdict.COGNITION_WINS,
            "leave concept_thread for named draft",
            kind,
        )
    if act == "continue":
        return Adjudication(
            Verdict.LEDGER_HOLDS,
            "cognition continue — this turn is the answer",
            kind,
        )
    # A bounded detour (a concept question) preserves the owner.
    if _sticky_kind_is_bounded_detour() and not departures:
        return Adjudication(
            Verdict.LEDGER_HOLDS,
            "cognition detour — preserve sticky kind",
            kind,
        )
    _stated = (
        "handoff" if act == "handoff"
        else DEPARTURE_NEW_TASK if act and _starts_work(act)
        else ""
    )
    if _stated:
        why = _stated if not departures else f"{_stated}, {', '.join(departures)}"
        return Adjudication(
            Verdict.ASK,
            (
                f"cognition named a stream change ({why}) — "
                "Switch/Stay, not silent begin_task"
            ),
            kind,
        )
    if departures:
        return Adjudication(
            Verdict.ASK,
            (
                f"cognition named a kind change ({', '.join(departures)}) — "
                "Switch/Stay, not silent begin_task"
            ),
            kind,
        )
    return Adjudication(
        Verdict.LEDGER_HOLDS,
        (
            "cognition detour — preserve sticky kind"
            if _role(act) == "detour"
            else "no cognition stream change — hold sticky kind"
        ),
        kind,
    )
