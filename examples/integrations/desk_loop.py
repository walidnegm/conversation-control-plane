"""The host loop the three integration examples share: claim -> decide -> handle -> apply -> release.

The agent never touches the ledger. It returns a reply and a ``Transition`` (stay, move to a
phase, or complete); the host applies it, so the ledger has one writer whatever runs the agent:
plain Python, a model's tool loop, or a LangGraph graph.

The library help desk (``examples/library_desk``) is the host. Each example passes:

- ``propose(query, view)``: the router, returning the proposal a model would make;
- ``agents``: agent id -> ``handle(query, turn) -> (reply, Transition)``.

``run_conversation`` drives the four reference turns and checks the ledger after each one.
"""
from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text  # noqa: E402

from conversation_control_plane import ledger  # noqa: E402
from conversation_control_plane.decide import decide_turn  # noqa: E402
from conversation_control_plane.kind_spec import get_kind_spec  # noqa: E402
from conversation_control_plane.turn_decision_contract import (  # noqa: E402
    ACT_HANDLERS,
    TurnView,
    clear_turn_decision,
    decide_turn_act,
)
from library_desk import host as desk  # noqa: E402

QUERIES = (
    "I'd like to borrow a book",
    "Moby Dick",
    "When do you close today?",
    "yes",
)

# (answering agent, open kind, open phase) after each turn.
EXPECTED = (
    (desk.LENDER, desk.LOAN, "which_book"),
    (desk.LENDER, desk.LOAN, "confirming"),
    (desk.FRONT_DOOR, desk.LOAN, "confirming"),  # the detour leaves the loan open
    (desk.LENDER, None, None),                   # the loan completed
)


@dataclass(frozen=True)
class Transition:
    """What the agent asks the host to do with its task. The host is the only ledger writer."""

    to: Literal["stay", "phase", "complete"] = "stay"
    phase: str = ""
    awaiting: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Turn:
    """What an agent is told about the turn: the decision's facts, never a ledger handle."""

    conversation_id: str
    opened: bool                    # the kernel opened this agent's task on this turn
    phase: str                      # the open task's phase ("" when none)
    payload: Mapping[str, Any]      # the open task's payload
    continue_meaning: str           # what a continue means ("" for any other act)
    slots: Mapping[str, Any]        # the decision's slots


Agent = Callable[[str, Turn], tuple[str, Transition]]
Proposer = Callable[[str, TurnView], Mapping[str, Any]]


def view_of(context: Mapping[str, Any]) -> TurnView:
    """What the boundary decides against: the ledger's open task and what its kind accepts."""
    task = context.get("active_task") or {}
    kind = str(task.get("kind") or "")
    spec = get_kind_spec(kind) if kind else None
    return TurnView(
        tenant_id=desk.TENANT,
        active_kind=kind,
        active_phase=str(task.get("phase") or ""),
        active_awaiting=str(task.get("awaiting") or ""),
        accepts=spec.continue_meanings if spec else frozenset(),
        active_agent=str(task.get("agent") or ""),
        context=dict(context),
    )


def apply(db: Any, cid: str, agent: str, task: Mapping[str, Any], transition: Transition) -> None:
    """The host's one write path for an agent's transition."""
    if transition.to == "phase":
        ledger.update_phase(db, desk.TENANT, cid, agent=agent, kind=str(task.get("kind") or ""),
                            phase=transition.phase, awaiting=transition.awaiting or None,
                            payload=dict(transition.payload) or None)
    elif transition.to == "complete":
        ledger.complete_task(db, desk.TENANT, cid, agent=agent, reason="complete",
                             command_id=uuid.uuid4().hex)


def run_turn(cid: str, query: str, propose: Proposer,
             agents: Mapping[str, Agent]) -> tuple[str, str, dict]:
    turn_id = uuid.uuid4().hex
    factory = desk.session_factory()
    claim = ledger.claim_turn(desk.TENANT, cid, turn_id=turn_id, session_factory=factory)
    assert claim == "claimed", claim
    try:
        with factory() as db:
            context = ledger.get_control_state(db, desk.TENANT, cid)
            view = view_of(context)
            clear_turn_decision()
            decision = decide_turn_act(text=query, view=view, proposal=dict(propose(query, view)))
            route = ACT_HANDLERS[decision.act].agent if decision.act != "continue" else decision.owner
            plan = decide_turn(
                db=db, tenant_id=desk.TENANT, conversation_id=cid, query=query, context=context,
                live_route_intent=route or desk.FRONT_DOOR, live_route_layer="router",
            )
            task = ledger.get_control_state(db, desk.TENANT, cid).get("active_task") or {}
            mine = task if task.get("agent") == plan.agent else {}
            turn = Turn(
                conversation_id=cid,
                opened=decision.ledger == "begin",
                phase=str(mine.get("phase") or ""),
                payload=dict(mine.get("payload") or {}),
                continue_meaning=(str(decision.slots.get("continue_meaning") or "advance")
                                  if decision.act == "continue" else ""),
                slots=dict(decision.slots),
            )
            reply, transition = agents[plan.agent](query, turn)
            if mine:
                apply(db, cid, plan.agent, mine, transition)
            db.commit()
            return plan.agent, reply, ledger.get_control_state(db, desk.TENANT, cid)
    finally:
        ledger.release_turn(desk.TENANT, cid, turn_id=turn_id, session_factory=factory)


def journal(cid: str) -> list[str]:
    with desk.session_factory()() as db:
        return [r[0] for r in db.execute(
            text("SELECT event_type FROM conversation_control_events "
                 "WHERE tenant_id = :t AND conversation_id = :c ORDER BY seq"),
            {"t": desk.TENANT, "c": cid},
        )]


def new_conversation() -> str:
    desk.register()
    desk.create_schema()
    cid = "conv_" + uuid.uuid4().hex[:12]
    with desk.session_factory()() as db:
        db.execute(text("INSERT INTO conversations (conversation_id, tenant_id, agent_type) "
                        "VALUES (:c, :t, :a)"), {"c": cid, "t": desk.TENANT, "a": desk.FRONT_DOOR})
        db.commit()
    return cid


def run_conversation(name: str, propose: Proposer, agents: Mapping[str, Agent]) -> str:
    """Drive the four reference turns; assert the ledger after each, and the journal at the end."""
    cid = new_conversation()
    for query, (agent, kind, phase) in zip(QUERIES, EXPECTED):
        answered_by, reply, state = run_turn(cid, query, propose, agents)
        task = state.get("active_task") or {}
        print(f"> {query}\n  [{answered_by}] {reply}\n  ledger: kind={task.get('kind')} phase={task.get('phase')}")
        assert answered_by == agent, (query, answered_by, agent)
        assert task.get("kind") == kind and task.get("phase") == phase, (query, task)
    events = journal(cid)
    print("journal:", ", ".join(events))
    assert events == ["task_began", "task_completed"], events
    print(f"ok ({name}): the agent proposed transitions; the host was the only ledger writer")
    return cid


def front_desk(query: str, turn: Turn) -> tuple[str, Transition]:
    """The front door answers a question and owns no task."""
    return "We close at eight.", Transition()
