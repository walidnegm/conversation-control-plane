"""Wrap a model's tool loop: the model proposes the turn through one tool; the kernel decides.

The tool's parameters are built from the proposal models the host registered
(``proposal_models()``), so the model can only propose an act the boundary knows. The model's
arguments are checked against the same schema (``proposal_schema_errors``) before the boundary
sees them, and a misfit is named field by field, never with the user's words.

**The client here is scripted.** ``ScriptedClient`` has the shape of the OpenAI Python client's
``client.chat.completions.create(...)`` and answers each turn with the tool call a model would
make, so this runs in CI with no key. To use a real model, pass ``openai.OpenAI()`` as the
client; nothing else changes.

    REFERENCE_DATABASE_URL=postgresql+psycopg2://user:pw@host:5432/db python examples/integrations/openai_tool_loop.py
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Union

from pydantic import TypeAdapter

import desk_loop
from conversation_control_plane.turn_decision_contract import proposal_models, proposal_schema_errors
from plain_python import PROPOSALS, lender

TOOL_NAME = "propose_turn"


def propose_tool() -> dict:
    """One function tool whose argument is a proposal: any registered act, with its slots."""
    schema = TypeAdapter(Union[tuple(proposal_models())]).json_schema()  # type: ignore[misc]
    defs = schema.pop("$defs", {})
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Propose what this turn is: one act and its slots. The host decides.",
            "parameters": {"type": "object", "properties": {"proposal": schema},
                           "required": ["proposal"], "$defs": defs},
        },
    }


class ScriptedClient:
    """Stands in for ``openai.OpenAI()``: answers each user message with a scripted tool call."""

    def __init__(self, script: dict[str, dict]) -> None:
        self.script = script
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, *, model: str, messages: list[dict], tools: list[dict], tool_choice: Any) -> Any:
        assert tools[0]["function"]["name"] == TOOL_NAME
        call = SimpleNamespace(id="call_1", type="function", function=SimpleNamespace(
            name=TOOL_NAME, arguments=json.dumps({"proposal": self.script[messages[-1]["content"]]})))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])


def model_router(client: Any, model: str = "gpt-4o-mini"):
    tool = propose_tool()

    def propose(query: str, view) -> dict:
        state = f"open task: {view.active_kind or 'none'} (phase {view.active_phase or '-'})"
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": "Propose this turn with the tool. " + state},
                      {"role": "user", "content": query}],
            tools=[tool],
            tool_choice={"type": "function", "function": {"name": TOOL_NAME}},
        )
        calls = response.choices[0].message.tool_calls or []
        proposal = json.loads(calls[0].function.arguments)["proposal"] if calls else {}
        errors = proposal_schema_errors(proposal)
        if errors:
            # A real host retries once, naming these. The boundary would treat it as unknown.
            raise ValueError(f"the model's proposal does not fit the schema: {errors}")
        return proposal

    return propose


if __name__ == "__main__":
    desk_loop.desk.register()  # the tool is built from the registered acts
    desk_loop.run_conversation("model tool loop (scripted client)", model_router(ScriptedClient(PROPOSALS)),
                               {desk_loop.desk.LENDER: lender, desk_loop.desk.FRONT_DOOR: desk_loop.front_desk})
