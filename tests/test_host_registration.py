"""Host registration: validated, deterministic, idempotent, read at call time."""
from __future__ import annotations

import pytest

from conversation_control_plane import host
from conversation_control_plane.host import HOST, HostError


@pytest.fixture(autouse=True)
def _clean_host():
    host._reset_for_tests()
    yield
    host._reset_for_tests()


def test_defaults_are_the_answer_with_no_product() -> None:
    assert HOST.session.holds_off(None, "yes", {}) is False
    assert HOST.references.shown({}, "branch") == []
    assert HOST.references.is_member(None, "t", "branch", "x") is False
    assert HOST.words.step_label("which_book") == "which_book"
    assert HOST.settings.resolve(None, "turn_claim_ttl_seconds") == 240
    assert HOST.agents.resolve_pending_for_agent(None, "t", "c", "a", None)["status"] == "missing"
    assert HOST.asks.armed("abandon") is None


def test_an_armed_ask_that_names_a_kind_takes_over() -> None:
    from conversation_control_plane.armed_ask import ABANDON, MOMENTS, ArmedAsk

    keeps = ArmedAsk("desk", "name ask open")
    takes = ArmedAsk("lender", "keep or new", kind="loan", awaiting="keep_or_new")
    host.register("asks", armed=lambda moment, **k: takes if moment == ABANDON else keeps)
    assert ABANDON in MOMENTS
    assert HOST.asks.armed(ABANDON).takes_over is True
    assert HOST.asks.armed("continue").takes_over is False


def test_a_required_member_fails_fast() -> None:
    with pytest.raises(HostError, match="storage.session_factory"):
        HOST.storage.session_factory()
    with pytest.raises(HostError, match="required host members not registered"):
        host.check()


def test_registration_is_read_at_call_time() -> None:
    from conversation_control_plane import session_staleness as ss

    pending = {"session_reorientation_pending": True}
    assert ss.needs_session_reorientation_surface(None, context=pending, query="pay") is True
    host.register("session", holds_off=lambda db, query, context: query == "pay")
    assert ss.needs_session_reorientation_surface(None, context=pending, query="pay") is False
    assert ss.needs_session_reorientation_surface(None, context=pending, query="hello") is True


def test_registering_the_same_object_twice_is_a_no_op() -> None:
    sink = lambda *a, **k: None  # noqa: E731
    host.register("events", log_platform_event_bg=sink)
    host.register("events", log_platform_event_bg=sink)
    assert HOST.events.log_platform_event_bg is sink


def test_a_second_different_registration_is_refused() -> None:
    host.register("events", log_platform_event_bg=lambda *a, **k: None)
    with pytest.raises(HostError, match="already registered"):
        host.register("events", log_platform_event_bg=lambda *a, **k: "other")


def test_unknown_area_and_member_are_refused() -> None:
    with pytest.raises(HostError, match="unknown host area"):
        host.register("billing", charge=print)
    with pytest.raises(HostError, match="not part of the host interface"):
        host.register("events", log_everything=print)


def test_a_function_must_accept_the_contract_parameters() -> None:
    with pytest.raises(HostError, match="must accept parameter 'family'"):
        host.register("references", shown=lambda context, other: [])
    with pytest.raises(HostError, match="must be optional"):
        host.register("words", step_label=lambda step_id, plan: step_id)


def test_a_constant_must_have_the_contract_type() -> None:
    with pytest.raises(HostError, match="must be a dict"):
        host.register("words", agent_words=["checkout"])


def test_cognition_owned_read_kinds_read_the_host_table() -> None:
    # The kinds are a declared table the host fills (tables.register_tables), read live.
    from conversation_control_plane import pre_decide_owner_contract as pdo, tables

    saved = dict(tables._ROWS)
    tables._reset_for_tests()
    try:
        assert frozenset(pdo.COGNITION_OWNED_READ_KINDS) == frozenset()
        tables.register_tables({"pre_decide.cognition_owned_read_kinds": {"account_profile"}})
        assert frozenset(pdo.COGNITION_OWNED_READ_KINDS) == frozenset({"account_profile"})
    finally:
        tables._reset_for_tests()
        tables._ROWS.update(saved)


def test_turn_roles_are_clipped_to_the_closed_sets() -> None:
    from conversation_control_plane import turn_roles

    assert turn_roles.finite_act("anything") == frozenset()
    host.register("perception",
                  finite_act=lambda text, **k: frozenset({"commit", "rename_project"}),
                  material=lambda text: {"seed", "poem"})
    assert turn_roles.finite_act("interpret") == frozenset({"commit"})
    assert turn_roles.material("a paste") == frozenset({"seed"})


def test_an_unreadable_role_answer_claims_nothing() -> None:
    from conversation_control_plane import turn_roles

    def broken(*a, **k):
        raise RuntimeError("down")

    host.register("perception", finite_act=broken, material=broken)
    assert turn_roles.finite_act("x") == frozenset()
    assert turn_roles.material("x") == frozenset()


def test_the_work_reading_defaults_to_nothing_and_is_clipped() -> None:
    from conversation_control_plane import work_turn

    assert work_turn.read_turn(None, "t", depth=work_turn.FULL, query="x") == work_turn.WorkTurn()
    assert HOST.work.answers_open_fork({}, "2") is False
    host.register("work", read_turn=lambda *a, **k: work_turn.WorkTurn(role="rewrite_all", label="x"))
    assert work_turn.read_turn(None, "t", depth=work_turn.FULL, query="x").role == work_turn.NONE


def test_the_draft_payload_and_done_defaults_change_nothing() -> None:
    assert HOST.work.open_topic("anything", seed_kind="label") == ("none", None)
    assert HOST.work.keep_stepped_draft({"steps": [1]}, None, None) == {"steps": [1]}
    assert HOST.work.stamp_payload({"a": 1}, extra={"x": 1}, has_steps=False) == {"a": 1}
    assert HOST.work.is_users_own({"draft": {"steps": [1]}}) is True
    assert HOST.work.release_if_done(None, "t", "c", {}, {"agent": "a"}) is False


def test_the_pending_defaults_claim_nothing() -> None:
    assert HOST.pending.review_phase(None, "t", "c") == ""
    assert HOST.pending.clear(None, "t", "c") is None
    assert HOST.pending.phase_from_delivery([{"type": "card"}]) == (None, None)
    assert HOST.pending.delivered_card([{"type": "card"}]) == ""
