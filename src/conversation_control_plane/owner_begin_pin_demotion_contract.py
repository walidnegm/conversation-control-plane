"""Owner-begin foreign pin demotion — all sole-continue kinds.

# Law

When ledger ``begin_task`` starts (or restarts) a **sole-continue** kind that
differs from the previous ``active_task.kind``, foreign product pins that can
**steal delivery** under the new owner are demoted (set null). Conversations
stay multi-turn sticky for the **owning** stream; they do not keep leftover
**foreign identity** as authority.

# Failure class

``foreign_pin_leftover_under_new_owner`` — e.g. a catalog pin left behind
after one flow, a new kind open, and the new kind's chip answered by the
leftover pin's leaf.

# Not

* Wipe all conversation context (history, the pin the new kind still needs, …).
* A per-incident ``if <kind>: clear <pin>`` — extend **this table**.
* Cross-conversation leak (already isolated by ``conversation_id``).

# Shape

| Begin kind | Demote families |
|------------|-----------------|
| every sole-continue | ``catalog_continuum`` (default) |
| + kind extras | see ``KIND_EXTRA_DEMOTE_FAMILIES`` |

Wire: ``ledger.begin_task`` (kind change) + owner context_updates helpers for
same-turn host context before DB re-read.
"""
from __future__ import annotations

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import HOST as _HOST
from typing import Any, Final

from conversation_control_plane.task_pin_contract import SOLE_CONTINUE_KINDS

FAILURE_CLASS: Final[str] = "foreign_pin_leftover_under_new_owner"

# --- Pin families (keys nulled on demote) ------------------------------------





PIN_FAMILIES = _tables.declare("pins.demotion_families", _tables.MAP,
    'Pin family -> the context keys cleared when that family is demoted.',
)

DEFAULT_DEMOTE_FAMILIES = _tables.declare("pins.default_demote_families", _tables.SET,
    'Pin families cleared whenever a sole-continue kind begins.',
)

KIND_EXTRA_DEMOTE_FAMILIES = _tables.declare("pins.kind_extra_demote_families", _tables.SET_MAP,
    'Kind -> further pin families cleared when that kind begins.',
)


def demote_families_for_kind(kind: str | None) -> frozenset[str]:
    """Family ids to demote when beginning ``kind`` (sole-continue only)."""
    k = str(kind or "").strip()
    if k not in SOLE_CONTINUE_KINDS:
        return frozenset()
    extra = KIND_EXTRA_DEMOTE_FAMILIES.get(k, frozenset())
    return frozenset(DEFAULT_DEMOTE_FAMILIES | extra)


def demotion_context_updates_for_kind(kind: str | None) -> dict[str, Any]:
    """Context slice: foreign pin keys → None (merge into context_updates)."""
    families = demote_families_for_kind(kind)
    out: dict[str, Any] = {}
    for fam in sorted(families):
        for key in PIN_FAMILIES.get(fam, ()):
            out[key] = None
    return out


def should_demote_on_begin(
    *,
    new_kind: str | None,
    previous_kind: str | None,
) -> bool:
    """True when begin_task should apply demotion (sole-continue + kind change)."""
    nk = str(new_kind or "").strip()
    if nk not in SOLE_CONTINUE_KINDS:
        return False
    pk = str(previous_kind or "").strip()
    return nk != pk


def apply_owner_begin_pin_demotion(
    db: Any,
    tenant_id: str,
    conversation_id: str,
    *,
    new_kind: str | None,
    previous_kind: str | None,
) -> dict[str, Any]:
    """Persist demotions when kind begins. Returns updates applied (may be empty)."""
    if not should_demote_on_begin(new_kind=new_kind, previous_kind=previous_kind):
        return {}
    updates = demotion_context_updates_for_kind(new_kind)
    if not updates:
        return {}
    try:
        apply_stage1_context_updates = _HOST.storage.apply_context_updates

        apply_stage1_context_updates(
            db,
            conversation_id=conversation_id,
            tenant_id=tenant_id,
            updates=updates,
        )
    except Exception:  # noqa: BLE001
        # Fail-soft: yield gates still protect; demotion is hygiene.
        return {}
    return updates


def assert_owner_begin_pin_demotion_table() -> list[str]:
    """Every sole-continue kind has an explicit extra-row (may be empty)."""
    errs: list[str] = []
    missing = sorted(SOLE_CONTINUE_KINDS - set(KIND_EXTRA_DEMOTE_FAMILIES.keys()))
    if missing:
        errs.append(
            f"KIND_EXTRA_DEMOTE_FAMILIES missing kinds: {missing} "
            "(add empty frozenset() row — do not leave implicit)",
        )
    for fam, keys in PIN_FAMILIES.items():
        if not keys:
            errs.append(f"PIN_FAMILIES[{fam!r}] empty")
        for k in keys:
            if not str(k).strip() or str(k).startswith("_"):
                errs.append(f"invalid pin key in {fam}: {k!r}")
    return errs


__all__ = [
    "DEFAULT_DEMOTE_FAMILIES",
    "FAILURE_CLASS",
    "KIND_EXTRA_DEMOTE_FAMILIES",
    "PIN_FAMILIES",
    "apply_owner_begin_pin_demotion",
    "assert_owner_begin_pin_demotion_table",
    "demote_families_for_kind",
    "demotion_context_updates_for_kind",
    "should_demote_on_begin",
]
