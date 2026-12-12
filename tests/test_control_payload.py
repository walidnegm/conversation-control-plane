"""The control payload keeps only what the host declares, per kind, under the kind's cap."""
from __future__ import annotations

import pytest

from conversation_control_plane import tables
from conversation_control_plane.control_payload import ControlPayloadError, sanitize_control_payload


@pytest.fixture(autouse=True)
def _clean_tables():
    tables._reset_for_tests()
    yield
    tables._reset_for_tests()


def test_with_nothing_declared_a_strict_payload_keeps_nothing():
    assert sanitize_control_payload({"title": "Dune"}, kind="loan") == {}


def test_a_kind_keeps_its_own_keys_and_not_its_forbidden_ones():
    tables.register_tables({
        "payload.allowed_keys": {"phase"},
        "payload.kind_keys": {"loan": {"title"}},
        "payload.forbidden_keys": {"scan"},
    })
    out = sanitize_control_payload({"phase": "p", "title": "Dune", "scan": "...", "other": 1}, kind="loan")
    assert out == {"phase": "p", "title": "Dune"}
    assert sanitize_control_payload({"title": "Dune"}, kind="hold") == {}


def test_a_kind_may_carry_a_forbidden_key_within_its_cap():
    tables.register_tables({
        "payload.forbidden_keys": {"draft"},
        "payload.kind_keys": {"note": {"draft"}},
        "payload.kind_may_carry": {"note": {"draft"}},
        "payload.kind_max_bytes": {"note": 64},
        "payload.keep_on_trim": {"draft"},
    })
    assert sanitize_control_payload({"draft": "short"}, kind="note") == {"draft": "short"}
    # Over the cap, a kept key is not dropped: the payload is refused.
    with pytest.raises(ControlPayloadError):
        sanitize_control_payload({"draft": "x" * 100}, kind="note")


def test_over_the_cap_the_largest_values_go_first_and_kept_keys_stay():
    tables.register_tables({
        "payload.allowed_keys": {"book_id", "notes", "blurb"},
        "payload.keep_on_trim": {"book_id"},
    })
    out = sanitize_control_payload({"book_id": "b1", "notes": "n" * 3000, "blurb": "b" * 2000})
    assert out == {"book_id": "b1", "blurb": "b" * 2000}


def test_a_kind_with_a_trim_hook_trims_itself():
    tables.register_tables({
        "payload.allowed_keys": {"text"},
        "payload.kind_trim": {"loan": "tests.test_control_payload:_keep_head"},
    })
    assert sanitize_control_payload({"text": "x" * 9000}, kind="loan") == {"text": "x" * 10}


def _keep_head(out, stripped, max_bytes):
    stripped.append("text")
    return {"text": out["text"][:10]}
