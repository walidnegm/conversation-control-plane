"""Wrap a plain Python agent: it returns a reply and a transition; the host writes the ledger.

The router is scripted (the proposal a model would make for each turn), so this runs with no
model and no key. Run it against any Postgres:

    REFERENCE_DATABASE_URL=postgresql+psycopg2://user:pw@host:5432/db python examples/integrations/plain_python.py
"""
from __future__ import annotations

import desk_loop
from desk_loop import Transition, Turn

PROPOSALS = {
    "I'd like to borrow a book": {"act": "borrow", "confidence": "high"},
    "Moby Dick": {"act": "continue", "continue_meaning": "advance", "title": "Moby Dick", "confidence": "high"},
    "When do you close today?": {"act": "ask", "topic": "opening_hours", "confidence": "high"},
    "yes": {"act": "continue", "continue_meaning": "confirm", "confidence": "high"},
}


def propose(query, view):
    return PROPOSALS[query]


def lender(query: str, turn: Turn) -> tuple[str, Transition]:
    """The loan: which book, then confirm. It reads the turn and never writes the ledger."""
    if turn.opened:
        return "Which book would you like?", Transition()
    if turn.phase == "which_book":
        title = str(turn.slots.get("title") or "that book")
        return ("Shall I lend it to you for three weeks?",
                Transition("phase", phase="confirming", awaiting="confirm", payload={"title": title}))
    if turn.continue_meaning == "confirm":
        title = turn.payload.get("title") or "it"
        return f"Done: {title} is yours for three weeks.", Transition("complete")
    return "Say yes to borrow it, or no to stop.", Transition()


if __name__ == "__main__":
    desk_loop.run_conversation("plain python", propose,
                               {desk_loop.desk.LENDER: lender, desk_loop.desk.FRONT_DOOR: desk_loop.front_desk})
