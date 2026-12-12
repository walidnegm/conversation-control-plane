"""Single canonical registry of ledger-owned control keys.

Every component must import ``LEDGER_CONTROL_KEYS`` — do not maintain parallel sets
in ``contract.CONTROL_KEYS``, ``ledger._CONTROL_KEYS``, or docs-only lists.
"""
from __future__ import annotations

from collections.abc import Iterator, Set

from conversation_control_plane import tables as _tables

HOST_CONTROL_KEYS = _tables.declare("ledger.host_control_keys", _tables.SET,
    "Context keys the host's own flows keep beside the ledger's: agents may not set them through "
    "context updates, the ledger may write them, and it clears them when a task completes.",
)


class _WithHostKeys(Set):
    """The kernel's keys and the host's ``ledger.host_control_keys``, read live."""

    def __init__(self, kernel: frozenset[str]) -> None:
        self._kernel = kernel

    def _all(self) -> frozenset[str]:
        return self._kernel | frozenset(HOST_CONTROL_KEYS)

    def __contains__(self, key: object) -> bool:
        return key in self._kernel or key in HOST_CONTROL_KEYS

    def __iter__(self) -> Iterator[str]:
        return iter(self._all())

    def __len__(self) -> int:
        return len(self._all())

    def __hash__(self) -> int:
        return self._hash()

    def __repr__(self) -> str:
        return f"{type(self).__name__}({sorted(self._all())!r})"


# Keys the ledger may write on conversations.context (single-writer).
# Agents must never author these via context_updates (strip_control_keys).
_KERNEL_CONTROL_KEYS: frozenset[str] = frozenset({
    # Core ownership
    "active_task",
    "suspended_tasks",
    "pending_switch",
    "pending_question",
    # Orchestrator plan (ledger-owned)
    "plan",
    "shadow_plan",
    # Summary / scheduling (ledger or claim path)
    "agent_type",  # write-through projection; agents must not invent sticky ownership
    # Turn serialization + coherence (ledger-only writers)
    "_turn_claim",
    "_turn_cancel",
    "_last_completed_turn",
    "_control_revision",
})

LEDGER_CONTROL_KEYS: Set[str] = _WithHostKeys(_KERNEL_CONTROL_KEYS)

# Keys agents may never set (subset used by strip_control_keys — same set).
CONTROL_KEYS = LEDGER_CONTROL_KEYS

# Mutation surface for _set_jsonb_key allowlist (excludes meta counters written by helpers).
LEDGER_MUTABLE_PROJECTION_KEYS: Set[str] = _WithHostKeys(frozenset({
    "pending_switch",
    "pending_question",
    "active_task",
    "suspended_tasks",
    "plan",
    "shadow_plan",
}))

__all__ = [
    "CONTROL_KEYS",
    "HOST_CONTROL_KEYS",
    "LEDGER_CONTROL_KEYS",
    "LEDGER_MUTABLE_PROJECTION_KEYS",
]
