"""The host loop, end to end, on a real database: claim -> decide -> handle -> apply -> release.

The library help desk (``examples/library_desk``) runs four turns of one conversation:

1. "I'd like to borrow a book"       -> the lender opens a loan
2. "Moby Dick"                       -> the loan advances to confirming
3. "When do you close today?"        -> a detour: the desk answers, the loan stays open
4. "yes"                             -> the loan completes

A scripted router stands in for the model: each turn carries the proposal a model would make.
The kernel decides; the host's handlers act; the ledger is read back after every turn and
checked. Run it against any Postgres:

    REFERENCE_DATABASE_URL=postgresql+psycopg2://user:pw@host:5432/db python examples/e2e_host_loop.py
"""
from __future__ import annotations

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(__file__))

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

TURNS = [
    ("I'd like to borrow a book", {"act": "borrow", "confidence": "high"}),
    ("Moby Dick", {"act": "continue", "continue_meaning": "advance", "title": "Moby Dick", "confidence": "high"}),
    ("When do you close today?", {"act": "ask", "topic": "opening_hours", "confidence": "high"}),
    ("yes", {"act": "continue", "continue_meaning": "confirm", "confidence": "high"}),
]


def view_of(context: dict) -> TurnView:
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
        context=context,
    )


def lender(db, cid: str, decision, plan) -> str:
    """The loan: which book, then confirm.

    The kernel opened the loan when it decided the turn (the kind declares the act that opens
    it), so the handler never begins it. Every later change goes through the ledger.
    """
    task = (ledger.get_control_state(db, desk.TENANT, cid).get("active_task") or {})
    if decision.ledger == "begin":
        return "Which book would you like?"
    meaning = decision.slots.get("continue_meaning", "advance")
    if task.get("phase") == "which_book":
        title = decision.slots.get("title") or "that book"
        ledger.update_phase(db, desk.TENANT, cid, agent=desk.LENDER, kind=desk.LOAN,
                            phase="confirming", awaiting="confirm", payload={"title": title})
        return "Shall I lend it to you for three weeks?"
    if meaning == "confirm":
        ledger.complete_task(db, desk.TENANT, cid, agent=desk.LENDER, reason="complete",
                             command_id=uuid.uuid4().hex)
        title = (task.get("payload") or {}).get("title") or "it"
        return f"Done: {title} is yours for three weeks."
    return "Say yes to borrow it, or no to stop."


def front_desk(db, cid: str, decision, plan) -> str:
    return "We close at eight."


HANDLERS = {desk.LENDER: lender, desk.FRONT_DOOR: front_desk}


def run_turn(cid: str, query: str, proposal: dict) -> tuple[str, str, dict]:
    turn_id = uuid.uuid4().hex
    factory = desk.session_factory()
    claim = ledger.claim_turn(desk.TENANT, cid, turn_id=turn_id, session_factory=factory)
    assert claim == "claimed", claim
    try:
        with factory() as db:
            context = ledger.get_control_state(db, desk.TENANT, cid)
            clear_turn_decision()
            decision = decide_turn_act(text=query, view=view_of(context), proposal=proposal)
            route = ACT_HANDLERS[decision.act].agent if decision.act != "continue" else decision.owner
            plan = decide_turn(
                db=db, tenant_id=desk.TENANT, conversation_id=cid, query=query, context=context,
                live_route_intent=route or desk.FRONT_DOOR, live_route_layer="router",
            )
            if os.environ.get("REFERENCE_TRACE"):
                print("   decision:", decision.act, decision.owner, decision.ledger, decision.disposition, "| plan:", plan.agent, plan.mode, plan.reason)
            reply = HANDLERS[plan.agent](db, cid, decision, plan)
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


def main() -> None:
    desk.register()
    desk.create_schema()
    cid = "conv_" + uuid.uuid4().hex[:12]
    with desk.session_factory()() as db:
        db.execute(text("INSERT INTO conversations (conversation_id, tenant_id, agent_type) "
                        "VALUES (:c, :t, :a)"), {"c": cid, "t": desk.TENANT, "a": desk.FRONT_DOOR})
        db.commit()

    expected = [
        (desk.LENDER, desk.LOAN, "which_book"),
        (desk.LENDER, desk.LOAN, "confirming"),
        (desk.FRONT_DOOR, desk.LOAN, "confirming"),  # the detour leaves the loan open
        (desk.LENDER, None, None),                   # the loan completed
    ]
    for (query, proposal), (agent, kind, phase) in zip(TURNS, expected):
        answered_by, reply, state = run_turn(cid, query, proposal)
        task = state.get("active_task") or {}
        print(f"> {query}\n  [{answered_by}] {reply}\n  ledger: kind={task.get('kind')} phase={task.get('phase')}")
        assert answered_by == agent, (query, answered_by, agent)
        assert task.get("kind") == kind and task.get("phase") == phase, (query, task)

    events = journal(cid)
    print("journal:", ", ".join(events))
    assert events == ["task_began", "task_completed"], events
    print("ok: claim -> decide -> handle -> apply -> release held for every turn")


if __name__ == "__main__":
    main()
