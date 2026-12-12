"""The kernel ships no agents: a host registers its own, one of them the front door, and every
agent table the kernel reads is a view over the registration."""
from __future__ import annotations

import pytest

from conversation_control_plane import agent_spec, contract
from conversation_control_plane.agent_spec import AgentRegistrationError, AgentSpec


@pytest.fixture(autouse=True)
def _empty_registry():
    saved = dict(agent_spec.AGENTS)
    agent_spec._reset_for_tests()
    yield
    agent_spec._reset_for_tests()
    agent_spec.register_agents(saved.values())


def _host():
    agent_spec.register_agents([
        AgentSpec("assistant", front_door=True, aliases=("Help Desk",)),
        AgentSpec("planner", handler="example.Planner", owns_kind="plan", route_labels=("planner", "plan")),
        AgentSpec("reviser", handler="example.Reviser", owns_kind="plan"),
        AgentSpec("scorer", aliases=("score",)),
    ])


def test_the_kernel_ships_no_agents():
    assert agent_spec.AGENTS == {} and dict(contract.AGENT_REGISTRY) == {}
    with pytest.raises(AgentRegistrationError):
        agent_spec.check_agents()
    with pytest.raises(AgentRegistrationError):
        contract.front_door_agent()


def test_the_kernel_tables_read_the_registration():
    _host()
    agent_spec.check_agents()
    assert contract.front_door_agent() == "assistant"
    assert dict(contract.AGENT_REGISTRY) == {"planner": "example.Planner", "reviser": "example.Reviser"}
    assert contract.delegatable_agent_ids() == {"planner", "reviser"}
    assert contract.canonical_agent_ids() == {"assistant", "planner", "reviser", "scorer"}
    assert contract.canonical_agent(" help desk ") == "assistant" and contract.canonical_agent("SCORE") == "scorer"
    assert contract.canonical_agent("nobody") is None
    assert contract.registry_route_intent_labels() == {"ambiguous", "assistant", "planner", "plan", "reviser"}
    assert contract.ledger_kind_for_agent("reviser") == "plan" and contract.ledger_kind_for_agent("scorer") is None
    assert contract.agents_owning_kind("plan") == {"planner", "reviser"}


def test_a_registration_that_contradicts_itself_is_refused():
    _host()
    _host()  # the same specs again: idempotent
    with pytest.raises(AgentRegistrationError):
        agent_spec.register_agents([AgentSpec("planner", handler="other.Planner")])
    with pytest.raises(AgentRegistrationError):
        agent_spec.register_agents([AgentSpec("greeter", front_door=True)])
    with pytest.raises(AgentRegistrationError):
        agent_spec.register_agents([AgentSpec("other", aliases=("help desk",))])
    with pytest.raises(AgentRegistrationError):
        agent_spec.register_agents([AgentSpec(" spaced ")])
