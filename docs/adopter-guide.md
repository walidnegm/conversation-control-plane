# Adopting the control plane: a guide for host developers

This guide is for the developer who plugs a product into the kernel. It explains what you
register and why. The recipes at the end extend the reference host, a library help desk. Every
recipe runs in CI (`tests/test_adopter_guide.py`), so the code here works as written. For the
exact signature of every call, field, table and host member, see the
[host registration reference](host-reference.md), which is generated from the code.

## Why you register anything

The kernel decides one thing per turn: what the turn means for the conversation's work, and
who answers it. It decides that from typed state, never by reading the user's words. A model
proposes what a message means, as one of a closed set of acts. Code checks the proposal
against what is true now: which task is open, in which phase, what was just listed, and what
the user may do. Then it records one decision.

For that to work, the kernel has to know your product's vocabulary before the first turn:
which acts exist, which kinds of work the ledger tracks, which agent owns each, and which
replies each step understands. It never guesses that vocabulary from text. So you declare it
once, at start-up, in code. A registration that contradicts another is refused, and
`host.check()` fails start-up when something names a word nobody registered. Mistakes
surface when the process starts, not halfway through a user's conversation.

## The concepts

| Concept | What it is | Why you register it | If you don't |
|---------|-----------|---------------------|--------------|
| **Act** (`ActSpec`, `register_acts`) | Something a person can ask your product to do (`borrow`, `search`), with the typed slots the model fills (`title`) and facts about it: read-only, consequential, starts new work, opens a surface, or plays a generic role (`explain`, `orient`, `draft`, `example`, `detour`) | The model's schema is exactly the registered acts. The kernel's rules read an act's declared facts, never its name, so your act is handled correctly without the kernel knowing your product | A proposal naming it becomes `unknown` and the user is asked what they meant. It is never repaired into a nearby act |
| **Continue meaning** (`register_continue_meanings`) | What a reply to the open task means: `advance`, `confirm`, `decline`, `question`, or one of yours, such as `renew` | Each kind declares the meanings its step reads. The kernel asks about any other, so no step silently absorbs a reply it never reads | `host.check()` fails if a kind names it. A meaning the open kind does not declare gets a clarifying question (`meaning_not_accepted`) |
| **Kind of work** (`KindSpec`, `register_kinds`) | A unit of multi-turn work the ledger tracks (`loan`): its phases, its owning agent, the phase it opens at, the acts that open it, the meanings it reads, and whether it holds the conversation until it ends (`sole_continue`) | The ledger is typed state. A kind is how "yes" reaches the right step after a detour, how a task is resumed, and how a completion is told apart from an abandonment | Nothing can be continued: "yes" with no open task is answered with a question (`continue_without_task`). With no kinds at all, `host.check()` fails |
| **Agent** (`AgentSpec`, `register_agents`) | Who answers a turn: exactly one front door, plus specialists that each own a kind | The plan names an agent, and a kind's turns go to its owner | An act with no agent row is answered by the front door. With no front door, `check_agents()` fails |
| **Pick-list family** (`references.pick_id_fields`) | A kind of row your product lists for the user (`branch`, keyed by `branch_id`) | The kernel owns the next pick (`2`, `first`, `branch 2`, `select branch: North`) and must keep each row's id, so a pick resolves to an id, never to a label | Rows of that family are dropped when the list is recorded, and a pick resolves to nothing |
| **Table** (`tables.register_tables`) | A product rule the kernel reads as data: which agent answers an act, which owners hold the turn, which reads never answer the open question | Rules stay in the kernel while the product supplies the rows, so the rules are tested once for every host | The table is empty, and every rule reads an empty table as the generic default |
| **Host area** (`host.register`) | A product answer the kernel needs at run time: storage, events, words, perception and the rest | The kernel calls your function instead of importing your code | Storage is required, and `host.check()` fails without it. Every other member has a documented default |

## The rules of registration

- **Once, at start-up, in code.** There is no discovery and no plugin framework. Register
  before the first turn and finish with `host.check()`.
- **Idempotent.** Registering the same thing twice is harmless. Registering a different spec
  under a name already registered is refused.
- **A table is registered whole.** `register_tables` takes every row of a table in one call;
  a second call with different rows for the same table is refused. Keep each table's rows in
  one place, as the reference host does in `TABLES`, and add a row there.
- **Names must agree.** A kind's `opened_by_acts` and `continue_meanings`, and the act names in
  `decision.act_agents` and `decision.claimant_acts`, must all be registered.
  `host.check()` lists every one that is not.

## Recipes

Each recipe extends the reference host in [`examples/library_desk`](../examples/library_desk).
The host keeps its registrations as data (`ACTS`, `MEANINGS`, `AGENTS`, `KINDS`, `TABLES`) and
registers them all in `register()`. A recipe adds to that data, then calls `desk.register()`
and checks the result. Each recipe runs on its own, after this setup:

```python
import sys
from typing import Literal

sys.path.insert(0, "examples")

from library_desk import host as desk
from conversation_control_plane.agent_spec import AgentSpec
from conversation_control_plane.kind_spec import KindSpec, WhatFollows
from conversation_control_plane.turn_decision_contract import (
    ACT_HANDLERS, ActSpec, Proposal, TurnView, decide_turn_act,
)

NOTHING_OPEN = TurnView(tenant_id=desk.TENANT)
```

### Add an act

A person can search the catalogue. A search changes no work: it is read-only, starts nothing
new, and opens a surface (the results) over whatever is open.

```python
class SearchP(Proposal):
    """Find a book in the catalogue."""

    act: Literal["search"]
    query: str = ""


desk.ACTS.append(ActSpec("search", SearchP, read_only=True, starts_work=False, opens_surface=True))
desk.register()

d = decide_turn_act(text="have you got Dune?", view=NOTHING_OPEN,
                    proposal={"act": "search", "query": "Dune", "confidence": "high"})
assert (d.act, d.disposition, d.ledger) == ("search", "execute", "none")
assert d.slots["query"] == "Dune"

# An act nobody registered never reaches a handler.
d = decide_turn_act(text="put Dune aside", view=NOTHING_OPEN,
                    proposal={"act": "hold_book", "confidence": "high"})
assert d.act == "unknown"
```

### Add a kind of work, with the agent that owns it

A person can reserve a book that is out on loan. That is multi-turn work (which book, which
branch, placed), owned by a new agent. An act opens it, and a table row routes that act to
its agent.

```python
class ReserveP(Proposal):
    """Hold a copy of a book that is out on loan."""

    act: Literal["reserve"]
    title: str = ""


desk.ACTS.append(ActSpec("reserve", ReserveP))
desk.AGENTS.append(AgentSpec("reservations", handler="library_desk.Reservations",
                             owns_kind="hold", specialist=True))
desk.KINDS.append(KindSpec(
    kind="hold",
    owner_agent="reservations",
    phases=frozenset({"which_book", "which_branch", "placed"}),
    continue_phases=frozenset({"which_book", "which_branch"}),
    # The replies the reservations step reads. It does not read "renew".
    continue_meanings=frozenset({"advance", "confirm", "decline", "question"}),
    open_phase="which_book",
    opened_by_acts=frozenset({"reserve"}),
    what_follows=WhatFollows(end="The hold is placed; the library writes when the copy is in."),
))
desk.TABLES["decision.act_agents"]["reserve"] = "reservations"
desk.register()

# Reserving opens the kind, and the reservations agent answers.
d = decide_turn_act(text="hold Dune for me", view=NOTHING_OPEN,
                    proposal={"act": "reserve", "title": "Dune", "confidence": "high"})
assert (d.act, d.ledger) == ("reserve", "begin")
assert ACT_HANDLERS["reserve"].agent == "reservations"

# With a hold open, a reply it reads goes to its owner...
HOLD_OPEN = TurnView(tenant_id=desk.TENANT, active_kind="hold", active_phase="which_branch",
                     accepts=frozenset({"advance", "confirm", "decline", "question"}),
                     active_agent="reservations")
d = decide_turn_act(text="yes", view=HOLD_OPEN,
                    proposal={"act": "continue", "continue_meaning": "confirm", "confidence": "high"})
assert (d.act, d.disposition, d.owner) == ("continue", "execute", "reservations")

# ...and a reply it does not read is a question to the user, not a guess.
d = decide_turn_act(text="renew it", view=HOLD_OPEN,
                    proposal={"act": "continue", "continue_meaning": "renew", "confidence": "high"})
assert d.disposition == "ask" and d.ask["reason"] == "meaning_not_accepted"
```

The `accepts` set in a `TurnView` is the open kind's `continue_meanings`. A host builds the
view from the ledger on each turn, as `examples/e2e_host_loop.py` does.

### Add a pick-list family

The library lists books as well as branches. A book's id is its ISBN. Register the family, and
a numbered list of books keeps each ISBN, so a pick resolves to the book.

```python
from conversation_control_plane.pending_question import build_pending_question, candidate_for_pick

desk.TABLES["references.pick_id_fields"]["book"] = "isbn"
desk.register()

listed = build_pending_question(
    kind="pick", source_tool="catalogue",
    candidates=[{"isbn": "9780441013593", "name": "Dune"},
                {"isbn": "9780553283686", "name": "Hyperion"}],
)
assert [c["isbn"] for c in listed["candidates"]] == ["9780441013593", "9780553283686"]
assert candidate_for_pick("book 2", listed)["isbn"] == "9780553283686"
assert candidate_for_pick("2", listed)["name"] == "Hyperion"
```

Without the row, the list is recorded with no candidates (the rows carry no id the kernel
knows), and `2` picks nothing.

The order of `references.pick_id_fields` matters when a row carries several id fields: the
first family whose field the row has is the row's family.

## Where to go next

- [The golden turn](multi-turn-golden-turn.md): the stages one turn passes through, who owns each, and
  where each of your registrations appears in it.
- [Host registration reference](host-reference.md): every call, spec field, table and host
  member, with its contract and default.
- [`examples/e2e_host_loop.py`](../examples/e2e_host_loop.py): a full turn loop against
  PostgreSQL. It claims the turn, decides, dispatches, writes through the ledger and releases.
- [`examples/declared_vs_inferred.py`](../examples/declared_vs_inferred.py): what decides a
  turn, and how far a host's words reach.
- [`examples/integrations`](../examples/integrations): the agent as plain Python, a model's
  tool loop, or a LangGraph graph, with the host as the only ledger writer.
- [Operations playbook](operations-playbook.md): failure shapes in production, what to read
  and where the fix belongs.
