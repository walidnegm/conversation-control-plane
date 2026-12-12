"""The golden turn must describe the kernel, not an intention.

A reference that drifts from the code teaches the wrong shape confidently. Every kernel name
docs/multi-turn-golden-turn.md cites is checked to exist, and every failure mode of the trace's refusals
is checked to be what the boundary actually answers. When a name moves, this fails and the page
is corrected instead of quietly becoming fiction.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs" / "multi-turn-golden-turn.md"

# (module, attribute) for every kernel name the page cites.
CITED = [
    ("turn_decision_contract", n) for n in (
        "proposal_models", "register_finite_act", "resolve_finite_act", "decide_turn_act",
        "ResolvedTurnDecision", "get_turn_decision", "claimant_serves", "register_acts",
        "register_evidence", "EvidenceRule", "ACT_HANDLERS")
] + [
    ("decide", "decide_turn"), ("contract", "TurnPlan"), ("contract", "strip_control_keys"),
    ("ledger", "get_control_state"), ("ledger", "claim_turn"), ("ledger", "release_turn"),
    ("ledger", "update_phase"), ("ledger", "complete_task"), ("ledger", "apply_transition"),
    ("kind_spec", "WhatFollows"), ("terminal_completion_contract", "report_completion_without_next"), ("kind_spec", "register_kinds"), ("agent_spec", "register_agents"),
]
MODULES = ("pending_question", "ordinal_stream_contract", "ledger_journal", "tables", "host")


def test_the_page_exists_and_names_each_stage():
    body = DOC.read_text(encoding="utf-8")
    for stage in ("Message arrives", "Proposal", "Finite act", "Grounding", "Stream", "Decision",
                  "Delivery", "Hand-off", "Execution", "Completion"):
        assert stage in body, stage


def test_every_kernel_name_it_cites_exists():
    body = DOC.read_text(encoding="utf-8")
    for module, name in CITED:
        assert name in body, f"{name} is no longer cited: drop it from CITED"
        mod = importlib.import_module(f"conversation_control_plane.{module}")
        assert hasattr(mod, name), f"{module}.{name} is cited by the golden turn and does not exist"
    for module in MODULES:
        importlib.import_module(f"conversation_control_plane.{module}")


def test_every_backticked_module_is_a_kernel_module():
    body = DOC.read_text(encoding="utf-8")
    src = Path(__file__).resolve().parents[1] / "src" / "conversation_control_plane"
    for name in set(re.findall(r"`([a-z_]+_contract|ledger_journal|handoff_guard|armed_ask|deferred_operation)`", body)):
        assert (src / f"{name}.py").exists(), f"`{name}` is cited as a kernel module and is not one"


def test_the_refusals_it_lists_are_what_the_boundary_answers():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
    from library_desk import host as desk

    from conversation_control_plane import kind_spec
    from conversation_control_plane import turn_decision_contract as t
    desk.register()
    loan = kind_spec.get_kind_spec(desk.LOAN)

    def view(kind=""):
        return t.TurnView(tenant_id=desk.TENANT, active_kind=kind, active_phase="confirming" if kind else "",
                          active_awaiting="", accepts=loan.continue_meanings if kind else frozenset(),
                          active_agent=desk.LENDER if kind else "", context={})

    t.clear_turn_decision()
    d = t.decide_turn_act(text="yes", view=view(), proposal={"act": "continue", "continue_meaning": "confirm", "confidence": "high"})
    assert (d.act, d.disposition, d.ask.get("reason")) == ("unknown", "ask", "continue_without_task")
    t.clear_turn_decision()
    d = t.decide_turn_act(text="hm", view=view(desk.LOAN), proposal={"act": "continue", "continue_meaning": "unclear", "confidence": "high"})
    assert (d.act, d.disposition, d.ask.get("reason")) == ("continue", "ask", "meaning_not_accepted")
    t.clear_turn_decision()
    d = t.decide_turn_act(text="lend me the moon", view=view(), proposal={"act": "teleport", "confidence": "high"})
    assert d.act == "unknown"
    body = DOC.read_text(encoding="utf-8")
    for reason in ("continue_without_task", "meaning_not_accepted"):
        assert reason in body
