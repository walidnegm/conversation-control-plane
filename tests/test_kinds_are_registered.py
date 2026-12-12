"""The kernel ships no kinds: a host registers its own, and every table read by kind is a live
view over the registration."""
from __future__ import annotations

import pytest

from conversation_control_plane import host, kind_spec
from conversation_control_plane.kind_spec import (
    CONTINUE_PHASES_BY_KIND,
    KIND_WHAT_FOLLOWS,
    SOLE_CONTINUE_KINDS,
    KindRegistrationError,
    KindSpec,
    WhatFollows,
)


@pytest.fixture(autouse=True)
def _empty_registry():
    saved = dict(kind_spec.KIND_REGISTRY)
    kind_spec._reset_for_tests()
    yield
    kind_spec._reset_for_tests()
    kind_spec.KIND_REGISTRY.update(saved)


def _intake(**kw):
    base = dict(kind="intake", owner_agent="assistant",
                phases=frozenset({"collecting", "confirming", "complete"}),
                continue_phases=frozenset({"confirming"}))
    base.update(kw)
    return KindSpec(**base)


def test_the_kernel_ships_no_kinds():
    assert dict(kind_spec.KIND_REGISTRY) == {}
    assert len(SOLE_CONTINUE_KINDS) == 0
    with pytest.raises(KindRegistrationError):
        kind_spec.check_kinds()


def test_views_imported_before_registration_see_the_registered_kinds():
    kind_spec.register_kinds([_intake(what_follows=WhatFollows(end="The summary is the result."))])
    assert "intake" in SOLE_CONTINUE_KINDS
    assert CONTINUE_PHASES_BY_KIND["intake"] == frozenset({"confirming"})
    assert KIND_WHAT_FOLLOWS["intake"].end == "The summary is the result."
    assert kind_spec.get_kind_spec("intake").owner_agent == "assistant"


def test_a_kind_that_is_not_sticky_is_not_sole_continue():
    kind_spec.register_kinds([_intake(kind="lookup", sole_continue=False)])
    assert "lookup" not in SOLE_CONTINUE_KINDS and kind_spec.get_kind_spec("lookup")


def test_registration_is_idempotent_and_refuses_a_different_spec():
    kind_spec.register_kinds([_intake()])
    kind_spec.register_kinds([_intake()])
    with pytest.raises(KindRegistrationError):
        kind_spec.register_kinds([_intake(open_card="other:card")])
    with pytest.raises(KindRegistrationError):
        kind_spec.register_kinds([_intake(kind="x", what_follows=WhatFollows())])
    with pytest.raises(KindRegistrationError):
        kind_spec.register_kinds(["not a spec"])


def test_host_check_fails_with_no_kinds():
    with pytest.raises(host.HostError):
        host.check()
