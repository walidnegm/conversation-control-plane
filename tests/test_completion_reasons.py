"""Completion reasons: the kernel's own, plus the host's product outcomes from a table."""
from __future__ import annotations

from conversation_control_plane import tables
from conversation_control_plane.ledger import COMPLETION_REASON_EVENTS, _completion_event_type


def test_the_kernel_declares_only_generic_reasons() -> None:
    saved = dict(tables._ROWS)
    tables._reset_for_tests()
    try:
        assert set(COMPLETION_REASON_EVENTS) == {"complete", "abandon", "failed", "expired", "superseded", "satisfied"}
    finally:
        tables._ROWS.update(saved)


def test_a_host_reason_is_declared_through_the_table_and_cannot_rename_a_kernel_one() -> None:
    saved = dict(tables._ROWS)
    tables._reset_for_tests()
    try:
        tables.register_tables({"ledger.completion_reasons": {"loan_returned": "task_completed",
                                                              "abandon": "task_completed"}})
        assert _completion_event_type("loan_returned") == "task_completed"
        assert COMPLETION_REASON_EVENTS["abandon"] == "task_abandoned"
    finally:
        tables._reset_for_tests()
        tables._ROWS.update(saved)
