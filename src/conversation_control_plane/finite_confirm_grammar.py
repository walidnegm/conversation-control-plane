"""Finite exact-confirm grammar — exact tokens, not natural-language meaning.

Whole-message confirm / decline tokens used only when a code-owned gate is
open (structure confirm, commit confirm, review confirm). Exact membership only —
no substring ``any(token in free_text)``.

Shared by a host's awaiting classifier and its skip-extract path so
the sets cannot drift.

These are **control tokens at an open gate** (yes / ok / continue), not free-text
intent inference. **Freeze:** do not grow English aliases without raising
``MAX_FINITE_CONFIRM_EXACT`` in ``free_text_phrase_growth_contract`` and an
incident. New paraphrases → chip ``send_text`` or confirm classifier under
an armed gate.
"""
from __future__ import annotations

import re

from conversation_control_plane import tables as _tables

# Growth freeze ceilings. Raise only with a named reason and tests.
# Qualitative agreement (looks good / fine / sure / …)
# left this set — those turns reach classify_provision / confirm_at_open_gate
# cognition, not a growing synonym list. 44 → 36.
MAX_FINITE_CONFIRM_EXACT = 36
MAX_FINITE_DECLINE_EXACT = 5

# Exact full-message tokens (after normalize_confirm_control_text).
FINITE_CONFIRM_EXACT: frozenset[str] = frozenset({
    "yes",
    "y",
    "ok",
    "okay",
    "proceed",
    "continue",
    # Natural "advance this gate" continues — same class as bare "continue" /
    # "go ahead". Users type these at review / commit gates far more often
    # than the single token "continue" alone ("lets continue"
    # was LLM-mislabeled other and dead-ended).
    "lets continue",
    "let us continue",
    "please continue",
    "continue please",
    "continue on",
    "keep going",
    # Same class as continue — users often say "lets proceed" at review/commit gates.
    "lets proceed",
    "let us proceed",
    "please proceed",
    "proceed please",
    "go ahead",
    "go on",
    "confirm",
    "confirmed",
    "save",
    "save it",
    # Compound yes+save (same gate class as bare "yes" / "save it").
    # Chip label "Yes — save" normalizes to "yes save" via dash → space.
    "yes save it",
    "yes save",
    "yes please save",
    "yes please save it",
    "yes save now",
    "save now",
    # Free-text save family (exact whole message after normalize).
    # "please save everything" must hit save authority, not tools.
    "please save",
    "please save it",
    "please save everything",
    "save everything",
    "save everything please",
    "please save all",
    "save all",
    "save all of it",
})

FINITE_DECLINE_EXACT: frozenset[str] = frozenset({
    "no",
    "n",
    "nope",
    "cancel",
    "stop",
})

# --- Partitions of FINITE_CONFIRM_EXACT (single SoT — not parallel lists) ---
# Free-text-save / structure-chip / gate bypass all import these partitions.
CONTINUE_ADVANCE_EXACT: frozenset[str] = frozenset({
    "continue",
    "lets continue",
    "let us continue",
    "please continue",
    "continue please",
    "continue on",
    "keep going",
    "proceed",
    "lets proceed",
    "let us proceed",
    "please proceed",
    "proceed please",
    "go ahead",
    "go on",
})
SAVE_FAMILY_EXACT: frozenset[str] = frozenset(
    t for t in FINITE_CONFIRM_EXACT if "save" in t
)
assert CONTINUE_ADVANCE_EXACT <= FINITE_CONFIRM_EXACT, (
    "CONTINUE_ADVANCE_EXACT must be a subset of FINITE_CONFIRM_EXACT"
)
assert SAVE_FAMILY_EXACT <= FINITE_CONFIRM_EXACT, (
    "SAVE_FAMILY_EXACT must be a subset of FINITE_CONFIRM_EXACT"
)

# Gates where exact confirm may short-circuit without the model: the host's awaiting
# labels (``grammar.confirm_awaiting_gates``).
CONFIRM_AWAITING_GATES = _tables.declare("grammar.confirm_awaiting_gates", _tables.SET,
    "Awaiting labels of the host's confirm gates, where an exact confirm or decline answers without the model.",
)

# Apostrophes / smart quotes so "let's continue" == "lets continue".
_APOSTROPHE_RE = re.compile(r"['''′`]")
_WS_RE = re.compile(r"\s+")


# Em/en dashes appear on FE chip labels ("Yes — save") while send_text is
# often "yes". Normalize dashes so label text still matches finite grammar.
_DASH_RE = re.compile(r"[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D\-]+")

# Finite typo map for *tokens* in confirm/save control messages only
# (typos seen in real conversations — not open natural-language synonyms).
_FINITE_TOKEN_TYPOS: dict[str, str] = {
    "everythign": "everything",
    "evrything": "everything",
    "everyting": "everything",
    "everythin": "everything",
    # Confirm gate typos ("confirmd" at O&V save draft)
    "confirmd": "confirmed",
    "confrmed": "confirmed",
    "confimed": "confirmed",
    "comfirmed": "confirmed",
    "confim": "confirm",
    "confrm": "confirm",
}

def normalize_confirm_control_text(text: str) -> str:
    """Lower, strip, drop trailing punct + apostrophes/commas, collapse whitespace.

    Commas: users type ``yes, save it`` at armed gates; keep exact-membership
    (not substring NL) by normalizing punctuation to spaces first.

    Dashes: chip label **Yes — save** (U+2014) must normalize to ``yes save``
    (already in FINITE_CONFIRM_EXACT) — not leave ``yes — save`` unmatched
    (a user clicked Yes — save, and got a status echo instead of a commit).

    Finite token typos: ``everythign`` → ``everything`` so
    ``please save everythign`` matches ``please save everything``.
    """
    s = (text or "").strip().lower().rstrip(".!?")
    s = _APOSTROPHE_RE.sub("", s)
    s = s.replace(",", " ")
    s = _DASH_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    if s:
        parts = [
            _FINITE_TOKEN_TYPOS.get(p, p) for p in s.split(" ") if p
        ]
        s = " ".join(parts)
    return s


#: Agreement to the step just named. ``advance`` is NOT here: it also covers
#: "supplies the requested value", and a value answer opened a save gate and
#: published a cost profile ("actually make it 20k tickets a month").
#: A write gate passes only on an explicit agreement.
_AGREE_MEANINGS = frozenset({"confirm", "accept", "accept_switch"})
_DECLINE_MEANINGS = frozenset({"decline", "reject", "decline_switch"})


def _decision_verdict() -> str | None:
    """The turn's one decision, read as agree / decline / abandon.

    ``None`` when no decision exists (no chat turn is running): then no
    verdict exists and every cognition predicate below answers ``False``.
    """
    try:
        from conversation_control_plane.turn_decision_contract import (
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return None
    if d is None:
        return None
    if d.act in ("abandon", "reset"):
        return "abandon"
    if d.act == "continue":
        meaning = str((d.slots or {}).get("continue_meaning") or "advance")
        if meaning in _AGREE_MEANINGS:
            return "agree"
        if meaning in _DECLINE_MEANINGS:
            return "decline"
    return "other"


#: A reader that only OBSERVES whether this turn agrees to some open step
#: (a guardrail asking "is this a reply?", a leaf deciding to yield). It takes
#: no act on the agreement, so it may read it whoever the decision is about.
ANY_OPEN_STEP = "*"


def _addressed_to(readers: tuple[str, ...]) -> bool:
    """Is the turn's decision about one of these readers' tasks?

    The decision is about the ledger's active task when one was open
    (``addressed_kind``). Then the verdict belongs to THAT task only. With
    nothing open, the agreement answers an open invitation, which the boundary
    already narrowed, so any reader may take it — unchanged.
    """
    if not readers:
        raise TypeError(
            "name the task kind(s) this reader acts for, or ANY_OPEN_STEP — "
            "an agreement belongs to the task the decision was made for",
        )
    try:
        from conversation_control_plane.turn_decision_contract import (
            get_turn_decision,
        )

        d = get_turn_decision()
    except Exception:  # noqa: BLE001
        return False
    kind = str(getattr(d, "addressed_kind", "") or "")
    return not kind or ANY_OPEN_STEP in readers or kind in readers


def cognition_agrees_to_the_named_step(*readers: str) -> bool:
    """The decision's verdict that this turn agrees to the step we named.

    ``readers``: the task kind(s) the caller acts for (e.g. ``loan``),
    or ``ANY_OPEN_STEP`` for an observer.
    Required. An agreement decided for the active task is not consent to a
    suspended plan, a pinned invitation or any other reader's step — that
    reading was a second authority for one decision.

    A ``continue`` whose meaning is ``confirm`` / ``accept`` / ``accept_switch``
    — *your previous turn named a specific next step, and this turn agrees to
    it*, including a restatement rather than only a bare token. ``advance`` is
    not agreement (see ``_AGREE_MEANINGS``).

    Read from the turn's decision rather than threaded through every
    predicate. That is not a convenience: ``get_turn_decision()`` returns
    ``None`` until the turn has been decided, so a gate consulted ABOVE the
    decision sees nothing and stays on exact tokens, while the same gate
    consulted below it gains the judgement. **Strict early, permissive late** —
    the shape ``pick_claims_turn`` / ``is_finite_grammar_pick`` already uses
    for picks — falls out of when the decision exists, with no call-site
    plumbing.
    """
    # The decision is the only verdict; the legacy-signal fallback
    # (control_act=resume) was a second reading of the same turn — deleted.
    return _decision_verdict() == "agree" and _addressed_to(readers)


def cognition_declines_the_named_step() -> bool:
    """The decision's verdict that this turn REFUSES the step we named.

    The counterpart of :func:`cognition_agrees_to_the_named_step`. The decision
    separates the two kinds of "no" that matter here::

        "do not save" / "don't save"  -> act=continue, continue_meaning=decline
        "never mind" / "abort"        -> act=abandon

    The first refuses **this step** and stays in the task; the second leaves the
    task. Both mean *do not commit*, which is what a decline gate asks, so this
    answers True for both and :func:`cognition_abandons_the_task` carries the
    stronger reading for callers that must tell them apart.

    **Asymmetry is deliberate.** A missed confirm costs a re-ask; a missed
    decline commits what the user refused. So callers keep their exact sets as
    the fast path AND check this — never the reverse — and a decline is always
    tested before an agreement.

    Bare ``"n"`` and ``"later"`` stay in the exact sets, which is why those
    sets remain the first test rather than being replaced.
    """
    # The decision is the only verdict (legacy control_act fallback deleted).
    return _decision_verdict() in ("decline", "abandon")


def cognition_abandons_the_task() -> bool:
    """Stronger than a decline: this turn leaves the task, not just the step."""
    # The decision is the only verdict (legacy control_act fallback deleted).
    return _decision_verdict() == "abandon"


def confirm_at_open_gate(text: str, *readers: str) -> bool:
    """Agreement at a gate the CALLER has already established is armed.

    Two ways to say yes, in the house order:

    * the finite exact token — free, deterministic, legal above the anchor;
    * once cognition has run, its agreement verdict — so a near-miss the frozen
      set does not contain ("go ahead and do that", "yes please") lands instead
      of falling through to a card that re-asks what the user just answered.

    The set stays the accelerator; the router is the arbiter. This does NOT
    check that a gate is open — the caller owns that state, and without it a
    bare "resume" is not a confirmation of anything.
    """
    if is_exact_confirm(text):
        return True
    return cognition_agrees_to_the_named_step(*readers)


def is_exact_confirm(text: str) -> bool:
    return normalize_confirm_control_text(text) in FINITE_CONFIRM_EXACT


def is_exact_decline(text: str) -> bool:
    return normalize_confirm_control_text(text) in FINITE_DECLINE_EXACT


def is_exact_confirm_or_decline(text: str) -> bool:
    return is_exact_confirm(text) or is_exact_decline(text)


def is_continue_advance_token(text: str | None, *readers: str) -> bool:
    """Finite continue/proceed whole messages, then cognition's verdict.

    14 restatements of "continue" cannot enumerate agreement. Above the
    decision this is unchanged; below it, the decision's agreement verdict
    (``continue`` + ``confirm``/``accept``) also advances.
    """
    if normalize_confirm_control_text(text or "") in CONTINUE_ADVANCE_EXACT:
        return True
    return cognition_agrees_to_the_named_step(*readers)


def is_save_family_token(text: str | None) -> bool:
    """True for explicit save-family whole messages (partition of confirm)."""
    return normalize_confirm_control_text(text or "") in SAVE_FAMILY_EXACT


__all__ = [
    "FINITE_CONFIRM_EXACT",
    "FINITE_DECLINE_EXACT",
    "CONTINUE_ADVANCE_EXACT",
    "SAVE_FAMILY_EXACT",
    "CONFIRM_AWAITING_GATES",
    "MAX_FINITE_CONFIRM_EXACT",
    "MAX_FINITE_DECLINE_EXACT",
    "normalize_confirm_control_text",
    "is_exact_confirm",
    "is_exact_decline",
    "is_exact_confirm_or_decline",
    "is_continue_advance_token",
    "is_save_family_token",
]
