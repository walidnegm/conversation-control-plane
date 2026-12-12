"""Declared, not inferred: what the kernel decides from, and how far a foreign host's words reach.

Part 1 -- the decision is declared. The same words are decided differently by the state the
ledger declares, and words with no proposal decide nothing. Code never reads meaning from text.

Part 2 -- the vocabulary is the host's. The kernel ships only the acts every conversation has;
the library registers its own acts, slot values and continue meanings, and the kernel decides
with them; its pick lists keep the library's own rows. An act or a meaning nobody registered is
still refused: registration is the only way in. These are asserted so they cannot change unnoticed.

No database: the decision boundary is pure.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from conversation_control_plane.pending_question import (  # noqa: E402
    build_pending_question,
    candidate_for_pick,
)
from conversation_control_plane.turn_decision_contract import (  # noqa: E402
    KERNEL_ACTS,
    TURN_ACTS,
    TurnView,
    decide_turn_act,
)
from library_desk import host as desk  # noqa: E402

OPEN_LOAN = TurnView(
    tenant_id=desk.TENANT, active_kind=desk.LOAN, active_phase="confirming",
    accepts=frozenset({"advance", "confirm", "decline", "question", "renew"}), active_agent=desk.LENDER,
)
NOTHING_OPEN = TurnView(tenant_id=desk.TENANT)


def show(label: str, d) -> None:
    print(f"  {label:<48} -> act={d.act} disposition={d.disposition} ask={dict(d.ask) or '-'}")


def part_one() -> None:
    print("1. The decision is declared")
    yes = {"act": "continue", "continue_meaning": "confirm", "confidence": "high"}
    d = decide_turn_act(text="yes", view=OPEN_LOAN, proposal=yes)
    show('"yes" with a loan open', d)
    assert (d.act, d.disposition, d.owner) == ("continue", "execute", desk.LENDER)

    d = decide_turn_act(text="yes", view=NOTHING_OPEN, proposal=yes)
    show('"yes" with nothing open', d)
    assert d.disposition == "ask" and d.ask["reason"] == "continue_without_task"

    d = decide_turn_act(text="yes, lend it to me", view=OPEN_LOAN, proposal=None)
    show('the same words, no proposal', d)
    assert d.act == "unknown"

    d = decide_turn_act(text="hmm", view=OPEN_LOAN,
                        proposal={"act": "continue", "continue_meaning": "accept_switch", "confidence": "high"})
    show("a meaning the loan does not read", d)
    assert d.disposition == "ask" and d.ask["reason"] == "meaning_not_accepted"


def part_two() -> None:
    print("2. The vocabulary is the host's")
    generic = {"continue", "abandon", "resume", "handoff", "reset", "converse", "off_platform",
               "choose_path", "unknown"}
    print(f"  the kernel's acts:   {sorted(KERNEL_ACTS)}")
    print(f"  the library's acts:  {sorted(set(TURN_ACTS) - set(KERNEL_ACTS))}")
    assert set(KERNEL_ACTS) == generic
    assert set(TURN_ACTS) == generic | {"borrow", "ask"}

    d = decide_turn_act(text="renew it", view=OPEN_LOAN,
                        proposal={"act": "continue", "continue_meaning": "renew", "confidence": "high"})
    show("a continue meaning the host registered", d)
    assert (d.act, d.disposition, d.slots["continue_meaning"]) == ("continue", "execute", "renew")

    d = decide_turn_act(text="renew my loan", view=NOTHING_OPEN,
                        proposal={"act": "renew_loan", "confidence": "high"})
    show("an act nobody registered", d)
    assert d.act == "unknown", "the schema holds exactly the registered acts"

    d = decide_turn_act(text="I'd like to borrow a book", view=NOTHING_OPEN,
                        proposal={"act": "borrow", "title": "Moby Dick", "confidence": "high"})
    show("opening a loan, in the library's own act", d)
    assert d.act == "borrow" and d.ledger == "begin" and d.slots["title"] == "Moby Dick"

    d = decide_turn_act(text="when do you close?", view=OPEN_LOAN,
                        proposal={"act": "ask", "topic": "opening_hours", "confidence": "high"})
    show("a question about the library, loan open", d)
    assert d.act == "ask" and d.ledger == "none", "a question keeps the open loan"

    pending = build_pending_question(
        kind="pick", source_tool="branches",
        candidates=[{"branch_id": "north", "name": "North branch"},
                    {"branch_id": "south", "name": "South branch"}],
    )
    print(f"  a pick list of the host's own rows           -> {len(pending['candidates'])} candidates kept")
    assert [c["branch_id"] for c in pending["candidates"]] == ["north", "south"]

    picked = candidate_for_pick("branch 2", pending)
    print(f"  \"branch 2\", in the host's own noun          -> {picked['name']}")
    assert picked["branch_id"] == "south"


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.ERROR)  # the boundary logs each off-schema proposal; part 2 makes several
    desk.register()
    part_one()
    part_two()
    print("ok")
