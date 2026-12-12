# Integrations: one host loop, three ways to run the agent

The kernel does not run your agents. It decides who owns each turn and keeps the ledger; your
agent does the work. These examples show the seam on the library desk (`../library_desk`):

| File | The agent is | What it shows |
|------|--------------|---------------|
| `desk_loop.py` | — | The shared host loop: claim → decide → handle → apply → release. The agent gets a `Turn` (the decision's facts, never a ledger handle) and returns a reply and a `Transition`; `apply` is the host's one write path. |
| `plain_python.py` | a function | The smallest wrap. |
| `openai_tool_loop.py` | a model's tool loop | The model proposes the turn through one tool whose parameters are the registered proposal models; its arguments are checked with `proposal_schema_errors` before the boundary sees them. **The client is scripted** (it has the shape of `client.chat.completions.create`), so it runs with no key; pass `openai.OpenAI()` to use a real model. |
| `langgraph_specialist.py` | a LangGraph graph | The graph keeps its own memory in a checkpointer keyed by the conversation id; the ledger keeps only the open kind, its phase and the book's title. The graph reads the ledger's phase on every turn and never writes the ledger. |

Every example drives the same four turns — borrow, name the book, a detour question, confirm —
and asserts the ledger after each one and the journal at the end (`task_began`,
`task_completed`).

## Rules the examples hold to

- **One ledger writer.** An agent returns a transition; the host applies it. An agent that writes
  the ledger itself is a second authority over the same decision.
- **The kernel opens the task.** The kind declares the act that opens it (`opened_by_acts`), so
  an agent never begins its own task; it learns from `Turn.opened` that this turn opened it.
- **Phase is the ledger's.** A framework's own state (a graph checkpoint, a thread) may hold
  what the agent needs to do its work. It does not hold a second copy of where the task stands.
- **The model proposes.** Its output is a proposal against the registered schema, never the
  decision; a misfit is named by field, without the user's words.

## Running them

```bash
docker run -d --rm --name ccp-reference-pg -e POSTGRES_USER=reference \
  -e POSTGRES_PASSWORD=reference -e POSTGRES_DB=reference -p 55432:5432 postgres:16-alpine
pip install -e ".[dev]" psycopg2-binary langgraph
python examples/integrations/plain_python.py
python examples/integrations/openai_tool_loop.py
python examples/integrations/langgraph_specialist.py
```

`REFERENCE_DATABASE_URL` points them at another Postgres.
