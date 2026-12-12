"""Wrap a LangGraph specialist: the graph keeps its own state; the ledger keeps who owns the turn.

The lender is a ``StateGraph`` compiled with a checkpointer, and its ``thread_id`` is the
conversation id, so the graph's own memory (here, the transcript it has seen) survives between
turns without the ledger holding it. The ledger holds only the thin facts the kernel decides
on: the open kind, its phase and the book's title.

The graph never writes the ledger. Its last node returns a ``Transition`` and the host applies
it, as with any agent. The phase it reads is the ledger's, passed in on every turn: the graph
does not keep a second copy of where the loan stands.

    REFERENCE_DATABASE_URL=postgresql+psycopg2://user:pw@host:5432/db python examples/integrations/langgraph_specialist.py
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

import desk_loop
from desk_loop import Transition, Turn
from plain_python import propose


class LoanState(TypedDict, total=False):
    """Plain values only: everything here is written to the checkpoint."""

    seen: Annotated[list[str], operator.add]   # the graph's own memory, kept by the checkpointer
    query: str
    # This turn's facts, copied in from the Turn (the ledger's, not the graph's).
    opened: bool
    phase: str
    meaning: str
    slot_title: str
    held_title: str
    # The graph's answer; the host turns it into a Transition and applies it.
    reply: str
    transition: dict[str, Any]


def _step(state: LoanState) -> str:
    if state["opened"]:
        return "ask_title"
    if state["phase"] == "which_book":
        return "take_title"
    if state["meaning"] == "confirm":
        return "lend"
    return "reprompt"


def remember(state: LoanState) -> dict:
    return {"seen": [state["query"]]}


def ask_title(state: LoanState) -> dict:
    return {"reply": "Which book would you like?", "transition": {"to": "stay"}}


def take_title(state: LoanState) -> dict:
    title = state["slot_title"] or "that book"
    return {"reply": "Shall I lend it to you for three weeks?",
            "transition": {"to": "phase", "phase": "confirming", "awaiting": "confirm",
                           "payload": {"title": title}}}


def lend(state: LoanState) -> dict:
    title = state["held_title"] or "it"
    asked = len(state["seen"])
    return {"reply": f"Done: {title} is yours for three weeks. ({asked} messages in this loan.)",
            "transition": {"to": "complete"}}


def reprompt(state: LoanState) -> dict:
    return {"reply": "Say yes to borrow it, or no to stop.", "transition": {"to": "stay"}}


def build_graph():
    graph = StateGraph(LoanState)
    graph.add_node("remember", remember)
    for name, fn in (("ask_title", ask_title), ("take_title", take_title), ("lend", lend), ("reprompt", reprompt)):
        graph.add_node(name, fn)
        graph.add_edge(name, END)
    graph.add_edge(START, "remember")
    graph.add_conditional_edges("remember", _step)
    return graph.compile(checkpointer=MemorySaver())


GRAPH = build_graph()


def lender(query: str, turn: Turn) -> tuple[str, Transition]:
    out = GRAPH.invoke(
        {"query": query, "opened": turn.opened, "phase": turn.phase, "meaning": turn.continue_meaning,
         "slot_title": str(turn.slots.get("title") or ""), "held_title": str(turn.payload.get("title") or "")},
        config={"configurable": {"thread_id": turn.conversation_id}},
    )
    return out["reply"], Transition(**out["transition"])


if __name__ == "__main__":
    desk_loop.run_conversation("langgraph specialist", propose,
                               {desk_loop.desk.LENDER: lender, desk_loop.desk.FRONT_DOOR: desk_loop.front_desk})
