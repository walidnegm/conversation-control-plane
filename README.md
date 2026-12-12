# Conversation Control Plane

**A ledger and a decision boundary for multi-agent conversations: the model proposes what a
turn means; code decides who owns it and what changes.**

Status: alpha. Extracted from a production multi-agent product, where it decides every routed
turn. Python 3.11+, PostgreSQL. Apache License 2.0.

---

## What it does

A conversation with several agents has questions no single agent can answer: *who owns this
turn? Is "yes" an answer to the open question, or the start of something new? Was that a
detour, after which the open work should resume? Did the task finish, or was it abandoned?*
When each agent answers those for itself, work gets stolen, dropped or done twice.

This package answers them once, in code, from durable state:

| Part | What it is |
|------|------------|
| **Ledger** | The conversation's control state in your database: the active task (its kind, phase and what it awaits), suspended tasks, a pending switch offer. One writer. |
| **Journal** | An append-only, ordered record of every transition: began, completed, abandoned, superseded. A completion is never confused with an abandonment. |
| **Turn claim** | One turn at a time per conversation, with a TTL, so two workers never act on the same conversation at once. |
| **Decision boundary** | `decide_turn_act` turns the model's typed proposal into one immutable decision: execute, ask, confirm or refuse. Facts (an exact chip, an armed gate) decide without the model. |
| **Dispatch** | `decide_turn` reads the decision and the ledger and returns the plan: which agent answers, and whether this turn is the open task, a detour, a resume or a switch. It performs the ledger writes for the case it decides. |

What it does not do: call a model, run your agents, render replies, or store your product
data. It composes with whatever runs your agents (LangGraph, plain functions, a worker queue).

**The rule underneath.** A model is good at saying what a message means and unreliable at
deciding what happens next. So it proposes meaning in a closed, typed vocabulary, and nothing
else; identity, state transitions and permission belong to code. A proposal that does not fit
the schema becomes `unknown`. It is never repaired into an act.

### Understanding a message is not controlling the work

A model can read a message well and the product can still do the wrong thing, because what a
message means depends on state the model does not own. Take a library desk assistant:

> **Assistant:** Your loan of *Middlemarch* is due tomorrow. Shall I renew it?
>
> **Person:** Wait, what are your opening hours on Saturday?
>
> **Assistant:** 9 to 5.
>
> **Person:** Yes.

"Yes" is perfectly understood: it agrees. What it agrees *to* is not in the message. It is in
the conversation's control state: a renewal is open, awaiting a yes or no, and the hours
question was a detour that did not close it. An agent loop that re-reads the history to decide
may renew the book, re-answer the hours, or start something new. This kernel records the open
renewal in the ledger, takes the hours question as a detour, and hands "yes" to the renewal's
owner as its answer.

**Orchestration governs execution; the control plane governs the work.** A graph or a workflow
engine decides which step runs next. This kernel decides which piece of open work a turn
belongs to, who owns it, and what may change. **A practical test:** if two parts of your
product could each answer "what is this message for?", and answer it differently, you need
one place that answers it once.

## How this differs from a typical agent loop

Most agent loops treat a turn as a loose sequence of model calls, tool calls and state
updates, and any component may re-read the user's words and decide again. This kernel makes
the turn's control explicit:

| | A typical agent loop | This kernel |
|---|---|---|
| **Who decides the act** | Often several components, each re-interpreting the message | One decider, `decide_turn_act`; every later stage reads its `ResolvedTurnDecision` |
| **State of record** | The conversation history, or a context object each agent edits | The ledger: who owns the work, its kind and phase. One writer |
| **Refusal and confirmation** | A tool error, a retry, or a prompt instruction | Recorded dispositions (`ask`, `refuse`, `confirm`) that change nothing |
| **Hand-off to another agent** | Free text, which the receiving agent parses again | A typed act with grounded ids, addressed to its owner; prose travels only as provenance. The kernel traces hand-offs and refuses ping-pong and cycles |
| **Finishing a piece of work** | Implicit: the agent stops, and so does the conversation | The kind declares what follows; the turn arms a next step or says nothing follows, and a finish that does neither is reported |
| **Concurrent turns** | Often interleaved | Refused by the turn claim |
| **Assurance** | Rare | Each stage of [the golden turn](docs/multi-turn-golden-turn.md) names the failure modes that check it |

### What the kernel enforces, and what it leaves to your host

Some of these rules are enforced by the kernel's API; others are contracts your host keeps,
and the kernel reports when it does not. The difference matters when you assure a product:

| Rule | Enforced by the kernel | Kept by your host |
|------|------------------------|-------------------|
| One turn at a time per conversation | The turn claim refuses a second worker | |
| A proposal names a registered act with typed slots | Anything else becomes `unknown` and is asked about | |
| One decision per turn | `decide_turn_act` returns one immutable `ResolvedTurnDecision` | Readers execute it and do not decide again. Handlers still receive the text; nothing in the API stops a reader from re-reading it |
| Ledger transitions | One writer; invalid phases and awaitings are refused; the journal records each transition | Register every phase and awaiting your kinds use, or the write is refused |
| Hand-off to another agent | `handoff_guard` traces hand-offs and refuses ping-pong, cycles and repeated detours | Carry the act as slots and ids, and take it once |
| A finished task arms its next step | `report_completion_without_next` records a warning when it does not | Call it from your completion sink, and act on the warning |

It does not replace your agent framework; it sits beside it, as the part that decides who
owns the turn and what changes (see [where it sits](#where-it-sits-beside-langgraph-agent-sdks-and-temporal)). The strictness has a cost, and it is worth stating: every act,
kind and meaning is registered before the first turn, so adding a capability means a
registration as well as a prompt; a message that fits no registered act is asked about rather
than guessed at; and the ledger is one more piece of state your product must keep correct.
The kernel is built on the bet that these costs are smaller than the cost of turns that steal,
drop or repeat work, and that they stay smaller as the product grows.

## Where it sits beside LangGraph, agent SDKs and Temporal

A graph framework encodes **topology**: which node runs next. This kernel encodes **product
authority**: what work is open in the conversation, who owns it, and what may happen to it
now. The work exists above whatever runs it:

```mermaid
flowchart TB
  msg([Person's message]) --> plane
  subgraph plane["Conversation control plane"]
    direction TB
    d["One decision per turn<br/>act · owner · disposition"] --> l["Ledger<br/>open work · kind · phase · awaiting · owner"] --> h["Hand-off<br/>a typed act, traced"]
  end
  h --> lg["LangGraph<br/>agent graph and tools"]
  h --> sdk["Agent SDK<br/>specialist"]
  h --> svc["Deterministic service<br/>or plain handler"]
  h --> wf["Temporal<br/>durable workflow"]
  h --> hum["Person approving"]
  lg -. "result" .-> plane
  sdk -. "result" .-> plane
  svc -. "result" .-> plane
  wf -. "DEFERRED, then the result on a later turn" .-> plane
  hum -. "answer, as a turn" .-> plane
```

When an agent moves from a LangGraph graph to another agent SDK, the open task does not
migrate: it keeps its kind, phase and what it awaits, and only the handler changes. That is
worth as much as your product is heterogeneous: little if everything is one graph, a great
deal once it isn't. The same PostgreSQL can hold a LangGraph checkpointer and this ledger;
they answer different questions (which step of this run, against why this turn went where it
went). [`examples/integrations`](examples/integrations) runs one agent three ways (plain
Python, a model's tool loop, a LangGraph graph) with the host as the only ledger writer.

### Beside durable execution (Temporal, Step Functions, Inngest)

They solve different problems at different layers, and fit together:

| | Durable execution (Temporal) | This kernel |
|---|---|---|
| **Primary job** | Run long-running work durably: retries, timers, versioning, exactly-once side effects | Decide what a turn means, who owns it, what may change, how work is handed off |
| **Unit of work** | A workflow and its activities | One claimed turn: message, decision, execution or hand-off, completion |
| **State of record** | Workflow state and history | The ledger of open conversational work |
| **Conversation awareness** | None; you build it on top | Native: open work survives detours, and "yes" after a detour reaches the right task |

**What they share.** Both hold that the layer they own must be deterministic. Temporal passes
typed payloads between activities; this kernel turns slots into grounded ids before an act
crosses to another agent. Temporal's history makes retries safe; the host's rule that the owner takes
handed-off work once is the same guarantee against doing it twice, kept one layer up.

**How they connect.** The kernel decides the act and its owner; the owner's handler starts or
signals the workflow and returns `OperationOutcome.DEFERRED` with an opaque `execution_ref`
(the workflow id). The task stays open while the work runs, rather than completing on
"Starting…", and a later turn reports the result (`deferred_operation`).

```mermaid
flowchart TB
  msg([Person's message]) --> s1
  subgraph plane["Conversation control plane: one turn"]
    s1["1 Message arrives (turn claimed)"] --> s2["2 Proposal"] --> s3["3 Grounding"] --> s4["4 Stream (ledger)"]
    s4 --> s5["5 Decision: act, owner, disposition"] --> s6["6 Delivery"]
    s6 -- "ask / refuse / confirm" --> ans["The boundary answers; nothing changes"]
    s6 -- "execute" --> s7["7 Execution"]
    s6 -- "owner is another agent" --> s7a["7a Hand-off: a typed act"] --> s7
    s7 --> s8["8 Completion: next step armed, or an end stated"]
  end
  s2 -. "often produced by" .-> lg["LangGraph or a similar agent graph"]
  s7 -. "the owner may run" .-> lg
  s7 -. "start / signal: OperationOutcome.DEFERRED, execution_ref" .-> wf
  subgraph durable["Durable execution (Temporal or similar)"]
    wf["Workflow and activities: timers, retries, side effects"]
  end
  wf -. "result, read on a later turn; the task stays open meanwhile" .-> msg
```

**Where Temporal is better, and it should be used.** Versioning (two versions of a workflow
running side by side), durable timers, and retries across process crashes; this kernel has
none of them. If your problem is mostly orchestration and only incidentally conversational,
use Temporal and put these rules inside it. This kernel exists for the gap between agent
frameworks, which index on model autonomy, and durable execution, which ignores fuzzy intent,
turn ownership and a person's yes or no. That gap is where conversational products break.

### When to adopt it, and when not to

**Adopt** when a conversation spans more than one execution world (several graphs, a second
agent runtime, deterministic product surfaces, async jobs, human approval) and they need one
answer to *what work is open and what may happen next*; or when you need ownership you can
audit in SQL, or keep meeting stuck sessions, double writers and stolen turns.

**Skip** it when one runtime already owns everything. If your product is one LangGraph graph,
with every agent a node, every hand-off an edge and all state in the graph, that graph is
probably a good control plane already, and this is an abstraction you don't yet need. The
same holds if Temporal already owns the orchestration you care about, or you are prototyping a
single agent. The kernel earns its keep when authority must outlive any one runtime.

## Install

```bash
pip install "conversation-control-plane @ git+https://github.com/walidnegm/conversation-control-plane@<tag-or-sha>"
```

Pin a release tag or a full commit SHA, never a branch. The host interface carries its own
version (`conversation_control_plane.host.HOST_INTERFACE_VERSION`, currently `2.2`).

### Storage

The kernel needs three tables, and reads and writes only the columns in
[`examples/library_desk/schema.sql`](examples/library_desk/schema.sql):

- `conversations`: one row per conversation; `context` (JSONB) holds the ledger
- `conversation_control_events`: the journal
- `conversation_messages`: the transcript (the kernel reads assistant `blocks` only)

Your own tables may carry more columns. The SQL is PostgreSQL's (JSONB).

## Documentation

- [Adopter guide](docs/adopter-guide.md): what you register (acts, continue meanings, kinds,
  agents, pick-list families, tables, host areas), why each is registered, what happens if you
  don't, and recipes that run in CI.
- [The golden turn](docs/multi-turn-golden-turn.md): one correct turn traced end to end, the owner of
  each stage, the rules at each seam, what a healthy turn records, and which stage slipped
  for a given symptom.
- [Host registration reference](docs/host-reference.md): every registration call, spec field,
  table and host member, with its contract and default. Generated from the code
  (`python scripts/generate_host_reference.py`); a test fails when it is stale.

## A host in one page

A host is your product. The kernel ships no agents, no kinds of work, no work acts and no
product words; you register yours once at start-up, in code. There is no discovery and no plugin framework,
and a registration that contradicts itself is refused.

```python
from typing import Literal

from conversation_control_plane import agent_spec, host, kind_spec, tables
from conversation_control_plane.agent_spec import AgentSpec
from conversation_control_plane.kind_spec import KindSpec
from conversation_control_plane.turn_decision_contract import (
    ActSpec, Proposal, register_acts, register_continue_meanings,
)

# 1. Acts: what a person can ask your product to do, and the slots the router fills.
class BorrowP(Proposal):
    act: Literal["borrow"]
    title: str = ""

register_acts([ActSpec("borrow", BorrowP)])
register_continue_meanings(["renew"])

# 2. Agents: exactly one front door.
agent_spec.register_agents([
    AgentSpec("desk", front_door=True),
    AgentSpec("lender", handler="library.Lender", owns_kind="loan", specialist=True),
])

# 3. Kinds of work: phases, and the continue meanings the owner reads.
kind_spec.register_kinds([KindSpec(
    kind="loan", owner_agent="lender",
    phases=frozenset({"which_book", "confirming", "lent"}),
    continue_phases=frozenset({"which_book", "confirming"}),
    continue_meanings=frozenset({"advance", "confirm", "decline", "question", "renew"}),
    open_phase="which_book", opened_by_acts=frozenset({"borrow"}),
)])

# 4. Tables the kernel reads: here, which agent answers which act.
tables.register_tables({"decision.act_agents": {"borrow": "lender"}})

# 5. Host areas: storage is required; every other member has a default.
host.register("storage", session_factory=my_session_factory, apply_context_updates=my_apply)
host.register("events", log_platform_event=my_log, log_platform_event_bg=my_log_bg)

agent_spec.check_agents(); kind_spec.check_kinds(); host.check()   # fail fast at start-up
```

### Acts

The kernel decides one act per turn. It ships the acts every conversation has: `continue`,
`choose_path`, `abandon`, `resume`, `handoff`, `reset`, `converse`, `off_platform` and
`unknown`, and the continue meanings every step reads (`advance`, `question`, `unclear`,
`confirm`, `decline`, `accept_switch`, `decline_switch`). Everything else is yours.

An `ActSpec` names the act, its proposal model (a subclass of `Proposal` with
`act: Literal["<name>"]`) and what the boundary needs to know: whether it is read-only, whether
a low-confidence proposal must be confirmed (`consequential`), whether it opens a surface over
the open task (`opens_surface`), whether it asks for new work (`starts_work`), which slots are
references to verify (`ref_slots`), and the generic part it plays, if any (`role`: `draft`,
`example`, `explain`, `orient`, `detour`). The kernel's rules read those facts, never an act's
name. `extend_kernel_act` adds slots to a kernel act; `register_evidence` adds the facts the
router reports; `register_evidence_rule` adds a rule that may confirm a proposal or ask the
user, never swap the act.

The proposal schema is rebuilt when a registration changes, never per turn. `host.check()`
fails start-up when a table or a kind names an act or a meaning nobody registered, so a missing
registration never surfaces as a failed turn.

### Pick lists

When the product shows a numbered list, the kernel owns the next pick (`2`, `first`,
`branch 2`, `select branch: North`). Register your families as `references.pick_id_fields`
(`{"branch": "branch_id"}`): a row carrying a family's id field, or an `id`, is kept, and the
family's noun becomes part of the typed-pick and select grammars. A host whose rows need more
than that supplies `references.shape_candidate` and `references.row_label`.

### The turn loop

```python
claim = ledger.claim_turn(tenant, conv, turn_id=turn_id, session_factory=factory)
try:
    with factory() as db:
        state = ledger.get_control_state(db, tenant, conv)
        decision = decide_turn_act(text=message, view=view_of(state), proposal=model_output)
        plan = decide_turn(db=db, tenant_id=tenant, conversation_id=conv, query=message,
                           context=state, live_route_intent=route, live_route_layer="router")
        reply = handlers[plan.agent](db, conv, decision, plan)   # writes go through the ledger
        db.commit()
finally:
    ledger.release_turn(tenant, conv, turn_id=turn_id, session_factory=factory)
```

`view_of` builds a `TurnView` from the ledger: the open kind, its phase and the meanings it
accepts. Handlers change state only through ledger calls (`update_phase`, `complete_task`,
`apply_transition`), and `strip_control_keys` removes any control key an agent tries to write
through its own context updates. A kind opened by an act is opened by the kernel when it
decides the turn, under the kind's owner; the handler never begins it a second time.

### Host areas

Where the kernel needs a product answer, it asks the host through `host.HOST.<area>`, never by
importing the host. Each member's signature is the contract; its default is what the kernel
gets when no product is present.

| Area | What the host supplies |
|------|------------------------|
| `events` | where the kernel's platform events go |
| `storage` | the session factory and context writes (**required**) |
| `settings` | time horizons: turn-claim TTL, pending and suspended-task TTLs |
| `words` | what the product calls its agents, kinds and steps |
| `perception` | product readings of the turn: intent, fast path, finite act, material |
| `agents` | resolving an agent id to the object that handles a turn |
| `work` | the host's reading of the open draft's turns |
| `pending` | the committing agent's pending store and gate phases |
| `references` | what was listed for the user; how a listed row is kept and labelled; closed-set membership |
| `authority` | whether the host lets a kind open here |
| `session` | a resumed conversation's reorientation card |
| `asks` | the ask the host armed, if any, and who owns the next turn |

## The reference host

[`examples/library_desk`](examples/library_desk) is a host with nothing in common with the
product the kernel came from: a library help desk with a front door and a lender that owns a
loan. CI runs it on every change, against PostgreSQL.

```bash
docker run -d --rm -p 55432:5432 -e POSTGRES_USER=reference -e POSTGRES_PASSWORD=reference \
  -e POSTGRES_DB=reference postgres:16-alpine
pip install psycopg2-binary
python examples/e2e_host_loop.py         # four turns: open, advance, detour, complete
python examples/declared_vs_inferred.py  # what decides a turn, and how far a host's words reach
```

[`examples/integrations`](examples/integrations) runs the same four turns with the agent written
three ways: plain Python, a model's tool loop, and a LangGraph graph. In each the agent returns a
transition and the host is the only ledger writer.

When a conversation goes wrong in production, the
[operations playbook](docs/operations-playbook.md) lists each failure shape, what to read and
where the fix belongs.

`REFERENCE_DATABASE_URL` points the loop at another database.

## Known limits

Measured by `examples/declared_vs_inferred.py`, from the reference host:

- **Storage is PostgreSQL only.**

- **Some kernel code still names the original product** (kind names, payload keys, log lines).
  It decides nothing for another host, and it is being removed.

## Repository layout

```text
src/conversation_control_plane/   the kernel: ledger, journal, decision boundary, dispatch, host hooks
docs/                             the adopter guide, the operations playbook and the generated host reference
scripts/                          the reference generator
examples/library_desk/            the reference host and the storage schema
examples/*.py                     runnable examples
examples/integrations/            one host loop, three ways to run the agent
tests/                            the kernel's own tests
```

## Contributing, security, licence

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) (report vulnerabilities
privately, not in an issue). Licensed under the Apache License 2.0; see [LICENSE](LICENSE) and
[NOTICE](NOTICE). Releases up to and including 0.1.0 remain available under the MIT License.
