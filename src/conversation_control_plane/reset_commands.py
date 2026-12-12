"""Exact reset command grammar — shared across the host, the classifier, and decide.

Only unambiguous full-message discard commands are code-owned. Context-dependent
phrasing such as start-over / start-fresh / start afresh is LLM-owned.
**LLM reset_request is the arbiter** for free-text paraphrase — never a substring list.
"""
from __future__ import annotations

EXACT_RESET_COMMANDS = frozenset({
    "reset",
    "cancel this",
    "forget this",
    "scrap this",
})

# Retired substring synonyms. Free-text "start over" etc. is the model's
# ``reset_request``. Kept empty on purpose.
RESET_HINT_SUBSTRINGS: tuple[str, ...] = ()


def normalize_reset_control_text(query: str) -> str:
    return " ".join((query or "").strip().lower().split()).strip(".!?")


def is_exact_reset_command(query: str) -> bool:
    """True only for an exact discard command — not sentence-like NL."""
    return normalize_reset_control_text(query) in EXACT_RESET_COMMANDS


def has_reset_hint(query: str) -> bool:
    """True only for exact reset tokens — paraphrase is unified ``reset_request``.

    Name kept for call-site compatibility; no substring synonyms.
    """
    return is_exact_reset_command(query)