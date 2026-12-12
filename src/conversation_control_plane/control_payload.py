"""The control payload: what a task may carry on the ledger.

The ledger carries **pins, gates and thin identity only**. Domain artifacts (a
model's structured output, a document body, a graph) live behind a
``pending_ref`` in the owning step's store, never as control authority.

:func:`sanitize_control_payload` runs at ``begin_task`` / ``update_phase``. The
host declares which keys may ride the ledger and how large a payload may be,
per kind, in tables:

* ``payload.forbidden_keys`` — keys never stored (unless a kind may carry one);
* ``payload.allowed_keys`` — keys every kind may carry;
* ``payload.kind_keys`` — the extra keys one kind may carry;
* ``payload.kind_may_carry`` — forbidden keys one kind may nonetheless carry;
* ``payload.kind_max_bytes`` — one kind's size cap (default
  :data:`CONTROL_PAYLOAD_MAX_BYTES`);
* ``payload.keep_on_trim`` — keys never dropped to meet the cap;
* ``payload.kind_trim`` — ``module:function`` that trims one kind's payload
  itself: ``trim(payload, stripped, max_bytes) -> payload``. It runs after the
  keys are filtered and owns meeting the cap for that kind.

With nothing registered, a strict sanitize keeps no keys.
"""
from __future__ import annotations

import importlib
import json
from typing import Any, Callable, Mapping, Optional

from conversation_control_plane import tables as _tables

FORBIDDEN_KEYS = _tables.declare("payload.forbidden_keys", _tables.SET,
    "Keys never stored on a task's control payload (domain artifacts), unless the task's kind may carry them.",
)
ALLOWED_KEYS = _tables.declare("payload.allowed_keys", _tables.SET,
    "Keys any task's control payload may carry (pins, gate mirrors, thin identity).",
)
KIND_KEYS = _tables.declare("payload.kind_keys", _tables.SET_MAP,
    "Kind -> the extra keys a task of that kind may carry.",
)
KIND_MAY_CARRY = _tables.declare("payload.kind_may_carry", _tables.SET_MAP,
    "Kind -> forbidden keys a task of that kind may nonetheless carry (bounded by its size cap).",
)
KIND_MAX_BYTES = _tables.declare("payload.kind_max_bytes", _tables.MAP,
    "Kind -> the serialized size cap of its control payload, in bytes.",
)
KEEP_ON_TRIM = _tables.declare("payload.keep_on_trim", _tables.SET,
    "Keys never dropped to bring a payload under its size cap.",
)
KIND_TRIM = _tables.declare("payload.kind_trim", _tables.MAP,
    "Kind -> 'module:function' that trims that kind's payload to its cap: trim(payload, stripped, max_bytes) -> payload.",
)

# Default serialized size cap for a control payload (bytes).
CONTROL_PAYLOAD_MAX_BYTES = 4096

CODE_CONTROL_PAYLOAD_INVALID = "control_payload_invalid"


class ControlPayloadError(Exception):
    """Raised when a payload cannot be sanitized to a valid control_payload."""

    def __init__(self, message: str, *, stripped: Optional[list[str]] = None) -> None:
        self.code = CODE_CONTROL_PAYLOAD_INVALID
        self.stripped = list(stripped or [])
        super().__init__(message)


def _size(out: Mapping[str, Any]) -> int:
    return len(json.dumps(out, default=str, separators=(",", ":")).encode("utf-8"))


def _trim_hook(kind: str) -> Optional[Callable[..., dict[str, Any]]]:
    ref = str(KIND_TRIM.get(kind) or "").strip()
    if not ref:
        return None
    module, _, attr = ref.partition(":")
    return getattr(importlib.import_module(module), attr)


def sanitize_control_payload(
    payload: Optional[Mapping[str, Any]],
    *,
    kind: Optional[str] = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Return a ledger-safe control payload for a task of ``kind``.

    * Drops forbidden keys, except those the kind may carry.
    * When ``strict``, drops keys neither allowed for every kind nor for this one.
    * Keeps ``gates`` a flat mapping of scalars (or small mappings).
    * Brings the payload under the kind's size cap: the kind's trim hook if it has
      one, otherwise by dropping the largest values that are not kept on trim.
      Raises :class:`ControlPayloadError` when it still does not fit.
    """
    if not payload:
        return {}
    if not isinstance(payload, Mapping):
        raise ControlPayloadError("control_payload must be a mapping")

    kind_norm = (kind or "").strip().lower()
    allowed = frozenset(ALLOWED_KEYS) | frozenset(KIND_KEYS.get(kind_norm, ()))
    forbidden = frozenset(FORBIDDEN_KEYS) - frozenset(KIND_MAY_CARRY.get(kind_norm, ()))

    stripped: list[str] = []
    out: dict[str, Any] = {}
    for key, value in payload.items():
        k = str(key or "").strip()
        if not k:
            continue
        if k in forbidden:
            stripped.append(k)
            continue
        if strict and k not in allowed:
            stripped.append(k)
            continue
        out[k] = value

    # Nested artifact sneak-path: gates must stay small values.
    gates = out.get("gates")
    if isinstance(gates, dict):
        out["gates"] = {
            str(gk): gv
            for gk, gv in gates.items()
            if isinstance(gv, (bool, int, float, str, type(None), dict))
        }

    max_bytes = int(KIND_MAX_BYTES.get(kind_norm) or CONTROL_PAYLOAD_MAX_BYTES)
    trim = _trim_hook(kind_norm)
    if trim is not None:
        out = trim(out, stripped, max_bytes)
    elif _size(out) > max_bytes:
        keep = frozenset(KEEP_ON_TRIM)
        for drop_key in sorted(
            out.keys(),
            key=lambda kk: len(json.dumps(out.get(kk), default=str)),
            reverse=True,
        ):
            if drop_key in keep:
                continue
            stripped.append(drop_key)
            out.pop(drop_key, None)
            if _size(out) <= max_bytes:
                break
    if _size(out) > max_bytes:
        raise ControlPayloadError(
            f"control_payload exceeds {max_bytes} bytes after sanitize",
            stripped=stripped,
        )
    return out


def assert_control_payload_clean(payload: Optional[Mapping[str, Any]]) -> None:
    """Raise if payload still contains forbidden keys (post-sanitize check)."""
    if not payload:
        return
    bad = sorted(set(payload.keys()) & frozenset(FORBIDDEN_KEYS))
    if bad:
        raise ControlPayloadError(
            f"control_payload contains forbidden keys: {bad}",
            stripped=bad,
        )


__all__ = [
    "ALLOWED_KEYS",
    "CODE_CONTROL_PAYLOAD_INVALID",
    "CONTROL_PAYLOAD_MAX_BYTES",
    "ControlPayloadError",
    "FORBIDDEN_KEYS",
    "KEEP_ON_TRIM",
    "KIND_KEYS",
    "KIND_MAX_BYTES",
    "KIND_MAY_CARRY",
    "KIND_TRIM",
    "assert_control_payload_clean",
    "sanitize_control_payload",
]
