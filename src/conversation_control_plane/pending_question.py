"""Ledger-tracked pending-question ownership.

When a detour surfaces a disambiguation pick-list, ``pending_question`` owns
the next finite-grammar reply (especially a bare number) so an active
specialist's session cannot intercept it. Numeric index resolution is deterministic
execution against the bounded candidate list the user was shown — not NL cognition.
"""
from __future__ import annotations

from conversation_control_plane.host import HOST as _HOST
import datetime as dt
import re
from typing import Any, Mapping

from conversation_control_plane import tables as _tables
from conversation_control_plane.host import horizons as _staleness

PICK_ID_FIELDS = _tables.declare("references.pick_id_fields", _tables.MAP,
    'Pick-list family -> the id field of its rows, in the order an untyped row is recognised (e.g. branch -> branch_id).',
)
SELECT_NOUNS = _tables.declare("references.select_nouns", _tables.SEQUENCE,
    "Further nouns a 'select <noun>: <label>' chip may name, for rows with no id field of their own.",
)


# Bounded grammar ONLY — bare ordinal picks against a numbered table the user was shown.
# Do NOT extend this to NL phrases ("the middle one", "the sales one", role names, etc.).
# Those are cognition → read-intent classifier / LLM; code resolves only after a digit pick.
_PICK_RE = re.compile(r"^#?\s*(\d+)\s*\.?\s*$")


def _nouns_alternation(nouns: Any) -> str:
    return "|".join(re.escape(n) for n in sorted({str(n) for n in nouns if n}, key=len, reverse=True))


def _typed_entity_pick_re() -> re.Pattern[str] | None:
    """Typed entity index — a registered family noun + ordinal only (dual-stream clarify invites
    this). NOT free NL: rejects "the <noun>", multi-token glosses."""
    alt = _nouns_alternation(PICK_ID_FIELDS)
    if not alt:
        return None
    return re.compile(rf"^({alt})\s*#?\s*(\d+)\s*\.?\s*$", re.IGNORECASE)


def _select_inventory_re() -> re.Pattern[str] | None:
    """Chip → transcript honesty: ``select <noun>: <label>``, not a bare "2". Finite identity
    against the armed candidate list — not free NL."""
    alt = _nouns_alternation(list(PICK_ID_FIELDS) + list(SELECT_NOUNS))
    if not alt:
        return None
    return re.compile(rf"(?is)^\s*select\s+({alt})\s*:\s*(.+?)\s*$")


def match_inventory_select(query: str) -> tuple[str, str] | None:
    """``(noun, label)`` when ``query`` is a ``select <noun>: <label>`` chip wire, else ``None``."""
    rx = _select_inventory_re()
    m = rx.match((query or "").strip()) if rx is not None else None
    if not m:
        return None
    return m.group(1).lower(), m.group(2)


# intent_clarify path chips: not bare "3" — full path label.
_SELECT_DISCOVERY_PATH_RE = re.compile(
    r"(?is)^\s*start\s+path\s*:\s*(.+?)\s*$",
)


# Explicit digit tokens embedded in a longer turn (e.g. "tell me more about #6"
# or "$1" / "row 1") — only when exactly ONE such token appears, so
# "compare 3 and 7" still falls through to the LLM.
# Left/right must not be id-continuation (letter/digit/underscore): otherwise
# ``use input state ist_…905b1`` would be read as ordinal 1.
_EXPLICIT_ORDINAL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:#|\$)?(\d{1,4})(?![A-Za-z0-9_])",
)


# Finite ordinal *words* against a numbered table (not free NL meaning):
# "the first one", "the second one", "3rd". Exactly one word → index.
# Do NOT add qualitative picks ("middle", "best", "sales one").
_ORDINAL_WORD_TO_N: dict[str, int] = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
    "ninth": 9,
    "9th": 9,
    "tenth": 10,
    "10th": 10,
}


_ORDINAL_WORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(
        _ORDINAL_WORD_TO_N.keys(), key=len, reverse=True,
    )) + r")\b",
    re.IGNORECASE,
)


def _pending_question_ttl_minutes(db: Any | None = None) -> float:
    # Reuse the pending_switch horizon — both are short-lived disambiguation state.
    _staleness.default("control_pending_switch_ttl_minutes")
    return float(_staleness.resolve_global(db, "control_pending_switch_ttl_minutes"))


def source_ordinal_of(item: Mapping[str, Any]) -> int:
    """A row's original list position before a clarify renumbered it (0 when unset)."""
    try:
        so = int(item.get("source_ordinal") or 0)
    except (TypeError, ValueError):
        return 0
    return so if so > 0 else 0


def generic_candidate(item: Mapping[str, Any], number: int) -> dict[str, Any] | None:
    """The default pick-list row: kept when it carries an ``id`` or a registered family's id field."""
    entity_type = str(item.get("entity_type") or "").strip().lower()
    rid = str(item.get("id") or "").strip()
    id_field = ""
    for family, field in PICK_ID_FIELDS.items():
        if str(item.get(field) or "").strip() and (not entity_type or entity_type == family or not rid):
            id_field = str(field)
            entity_type = entity_type or str(family)
            rid = rid or str(item.get(field) or "").strip()
            break
    if not rid:
        return None
    entry: dict[str, Any] = {"number": int(item.get("number") or 0) or number, "id": rid,
                             "name": str(item.get("name") or "").strip()}
    if id_field:
        entry[id_field] = rid
    if entity_type:
        entry["entity_type"] = entity_type
    so = source_ordinal_of(item)
    if so:
        entry["source_ordinal"] = so
    return entry


def build_pending_question(
    *,
    kind: str,
    source_tool: str,
    read_kind: str = "",
    candidates: list[dict[str, Any]] | None = None,
    original_workflow_ref: str = "",
    original_query: str = "",
    source_message_id: str | None = None,
    requested_at: str | None = None,
    purpose: str = "",
    synthetic: bool = False,
    asked: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a pick-list ownership record.

    ``asked``: the act this question interrupted and the slot its
    answer fills, for the question's reader (``graph_edit_resume_contract``).

    ``purpose`` scopes ordinals (chat-complete multi-turn contract): e.g.
    ``list_inventory`` vs ``cost_workflow`` so ``1`` never crosses streams.

    ``synthetic=True`` stamps package quality as synthetic_pending (rebuild from
    durable list — not a user-armed package for cross-stream steal).
    """
    requested = requested_at or dt.datetime.now(dt.timezone.utc).isoformat()
    normalized_candidates: list[dict[str, Any]] = []
    for idx, item in enumerate(candidates or [], start=1):
        if not isinstance(item, dict):
            continue
        entry = _HOST.references.shape_candidate(item, idx)
        if entry:
            normalized_candidates.append(dict(entry))
    payload: dict[str, Any] = {
        "kind": kind,
        "source_tool": source_tool,
        "read_kind": read_kind,
        "candidates": normalized_candidates,
        "original_workflow_ref": (original_workflow_ref or "").strip(),
        "original_query": (original_query or "").strip(),
        "source_message_id": source_message_id,
        "requested_at": requested,
    }
    purpose_s = (purpose or "").strip()
    if purpose_s:
        payload["purpose"] = purpose_s
    if isinstance(asked, dict) and asked:
        payload["asked"] = dict(asked)
    # Write-time package quality (synthetic rebuild ≠ user-armed list package)
    try:
        _HOST.pending.stamp_question(payload, synthetic=bool(synthetic))
    except Exception:  # noqa: BLE001
        pass
    return payload


def read_pending_question(context: dict | None) -> dict[str, Any] | None:
    pending = (context or {}).get("pending_question")
    return pending if isinstance(pending, dict) else None


def pending_question_age_minutes(
    pending_question: dict | None,
    *,
    now: dt.datetime | None = None,
) -> float | None:
    if not isinstance(pending_question, dict):
        return None
    requested_at = pending_question.get("requested_at")
    if not requested_at or not isinstance(requested_at, str):
        return None
    try:
        requested = dt.datetime.fromisoformat(requested_at)
    except ValueError:
        return None
    if requested.tzinfo is None:
        requested = requested.replace(tzinfo=dt.timezone.utc)
    now = now or dt.datetime.now(dt.timezone.utc)
    return (now - requested).total_seconds() / 60.0


def pending_question_is_stale(
    pending_question: dict | None,
    *,
    now: dt.datetime | None = None,
    db: Any | None = None,
) -> bool:
    age = pending_question_age_minutes(pending_question, now=now)
    return age is not None and age > _pending_question_ttl_minutes(db)


def extract_explicit_ordinals(query: str) -> list[int]:
    """Return every explicit ``#?digits`` token in ``query`` (structural scan only)."""
    return [int(match.group(1)) for match in _EXPLICIT_ORDINAL_RE.finditer(query or "")]


def extract_ordinal_words(query: str) -> list[int]:
    """Return finite ordinal-word indices (first→1 … tenth→10) in ``query``.

    Structural only — not qualitative NL ("the best one", "the middle one").
    """
    out: list[int] = []
    for match in _ORDINAL_WORD_RE.finditer(query or ""):
        key = match.group(1).lower()
        n = _ORDINAL_WORD_TO_N.get(key)
        if n is not None:
            out.append(n)
    return out


def _ordinal_in_pending_candidates(
    n: int,
    pending_question: dict[str, Any] | None,
) -> bool:
    if not isinstance(pending_question, dict):
        return False
    candidates = pending_question.get("candidates") or []
    if not isinstance(candidates, list) or not candidates:
        return False
    return any(
        int(item.get("number") or 0) == n
        for item in candidates
        if isinstance(item, dict)
    )


def parse_list_ordinal_pick(
    query: str,
    pending_question: dict[str, Any] | None,
) -> int | None:
    """Resolve a 1-based list index from a bare or single-embedded ordinal pick.

    Digits preferred when present. Else exactly one finite ordinal word
    (``first``/``second``/…) that lands on a pending candidate.
    """
    bare = parse_finite_grammar_pick(query)
    if bare is not None:
        return bare if _ordinal_in_pending_candidates(bare, pending_question) else None
    if not isinstance(pending_question, dict):
        return None
    ordinals = extract_explicit_ordinals(query)
    if len(ordinals) == 1:
        n = ordinals[0]
        return n if _ordinal_in_pending_candidates(n, pending_question) else None
    if len(ordinals) > 1:
        return None
    # No digits — allow exactly one finite ordinal word against the armed list.
    words = extract_ordinal_words(query)
    if len(words) != 1:
        return None
    n = words[0]
    return n if _ordinal_in_pending_candidates(n, pending_question) else None


def parse_finite_grammar_pick(query: str) -> int | None:
    """Return a 1-based list index when the user reply is a bare ordinal pick.

    Accepted shapes: ``2``, ``#2``, ``  3  `` (optional trailing period),
    and bare ordinal words ``first`` / ``second`` / … / ``tenth``.
    Everything else returns ``None`` so fuzzy NL routes to the LLM layer.
    """
    q = (query or "").strip()
    if not q:
        return None
    match = _PICK_RE.match(q)
    if match:
        return int(match.group(1))
    # Bare ordinal word only (no extra tokens) — "first", "2nd".
    words = extract_ordinal_words(q)
    if len(words) == 1 and _ORDINAL_WORD_RE.fullmatch(q.strip()):
        return words[0]
    return None


def parse_typed_entity_pick(query: str) -> tuple[str, int] | None:
    """Return ``(entity_type, ordinal)`` for ``<noun> 1`` / ``<noun> #2``.

    Finite grammar only — a registered noun + single index. Used when a dual-stream
    clarify invites "say the noun plus the number" so code owns
    the entity type instead of embedding ``1`` and auto-opening the wrong list.
    """
    q = (query or "").strip()
    if not q:
        return None
    rx = _typed_entity_pick_re()
    match = rx.match(q) if rx is not None else None
    if not match:
        return None
    return match.group(1).lower(), int(match.group(2))


def is_ui_chip_send_text(query: str) -> bool:
    """True when the whole message is a chip WIRE token our own UI emitted.

    ``select <noun>: <name>`` / ``start path: <label>`` are send_text formats
    the frontend generates — not something a user types by hand and not free
    text. Recognising them is exact-wire identification (the EXACT_TOKEN class),
    which is why it may run before cognition: the string *is* the act.

    Reuses the two compiled wire regexes rather than restating their prefixes,
    so a change to the wire format cannot leave this behind.
    """
    q = (query or "").strip()
    if not q:
        return False
    return bool(match_inventory_select(q) or _SELECT_DISCOVERY_PATH_RE.match(q))


def parse_discovery_path_select(
    query: str,
    pending_question: dict | None,
) -> dict[str, Any] | None:
    """Map ``start path: <label>`` to an armed intent_clarify candidate (finite).

    Exact / casefold match on ``label`` (or humanized ``path_id``) against the
    bounded list the user was shown — not free-text NL meaning.
    """
    q = (query or "").strip()
    if not q:
        return None
    m = _SELECT_DISCOVERY_PATH_RE.match(q)
    if not m:
        return None
    want = " ".join((m.group(1) or "").strip().casefold().split())
    if not want or not isinstance(pending_question, dict):
        return None
    hits: list[dict[str, Any]] = []
    for item in pending_question.get("candidates") or []:
        if not isinstance(item, dict):
            continue
        path_id = str(item.get("path_id") or "").strip()
        if not path_id:
            continue
        label = str(item.get("label") or "").strip()
        label_cf = " ".join(label.casefold().split())
        pid_cf = " ".join(path_id.replace("_", " ").casefold().split())
        if label_cf == want or pid_cf == want:
            hits.append(dict(item))
    if not hits:
        return None
    return hits[0]


def parse_inventory_select_pick(
    query: str,
    pending_question: dict | None,
) -> dict[str, Any] | None:
    """Map ``select <noun>: Name`` to the armed candidate row (finite).

    Exact / casefold name match on the bounded list the user was shown —
    not free-text NL meaning. Ambiguous names → first ordinal match on page
    (same as bare ordinal collision).
    """
    q = (query or "").strip()
    if not q:
        return None
    sel = match_inventory_select(q)
    if sel is None:
        return None
    kind, label_text = sel
    want = " ".join((label_text or "").strip().casefold().split())
    if not want or not isinstance(pending_question, dict):
        return None
    candidates = pending_question.get("candidates") or []
    hits: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        et = str(item.get("entity_type") or "").strip().lower()
        # A row that omits its entity type may answer any noun; a typed row only its own.
        if et and et != kind:
            continue
        label = str(_HOST.references.row_label(item, kind) or "")
        if " ".join(label.casefold().split()) == want:
            hits.append(dict(item))
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0]
    # Prefer explicit entity_type match when several names collide
    typed = [h for h in hits if str(h.get("entity_type") or "").lower() == kind]
    return (typed or hits)[0]


def pick_resolves_reference(query: str, pending_question: dict | None) -> bool:
    """Whether ``query`` names **which one** — including embedded in free text.

    The *binding* question. "price the agents in the first one"
    resolves a reference here and must keep doing so; what it must not do is
    let a pre-decide leaf answer the turn — that is ``pick_claims_turn``.
    """
    if parse_list_ordinal_pick(query, pending_question) is not None:
        return True
    # A typed "<noun> N" against entity_pick candidates (dual-stream).
    if parse_typed_entity_pick(query) is not None:
        return candidate_for_pick(query, pending_question) is not None
    # Readable inventory chip: select <noun>: <name>
    if parse_inventory_select_pick(query, pending_question) is not None:
        return True
    # Readable intent_clarify path chip: start path: <label>
    if parse_discovery_path_select(query, pending_question) is not None:
        return True
    return False


#: Historical name for reference binding. Kept because six leaves call it and
#: the *binding* semantics are what they want; the narrower claim test is
#: ``pick_claims_turn``.
is_finite_grammar_pick = pick_resolves_reference


def pick_claims_turn(query: str, pending_question: dict | None) -> bool:
    """Whether a leaf may answer **with no classifier** — strictly narrower.

    A pick resolves *which one*. It does not say *what to do*, and a leaf that
    claims a turn on an embedded ordinal answers the wrong question whenever
    the sentence also carries an act:

        [user]      i want to price the agents that are part of the first one
        [assistant] Opening your first saved item. It looks valid…

    An early pick leaf matched "first", claimed, and the trace reads
    *"Skipped decide_turn; pick short-circuit"* — the router never ran, so
    "price the agents" was never classified.

    Accepted: a bare ordinal (``1`` / ``#1`` / ``first``), a typed pick
    (``<noun> 2``), or an exact chip token — in each the whole message *is*
    the act, so there is nothing to discard.

    **Use this only where a post-cognition stage exists to catch the fallout.**
    The host's list picks resolve again
    below the cognition anchor, so a deferred turn still opens the row after
    the router has had its say.
    """
    # Exact chip tokens are finite by construction — the string *is* the act.
    if parse_inventory_select_pick(query, pending_question) is not None:
        return True
    if parse_discovery_path_select(query, pending_question) is not None:
        return True
    from conversation_control_plane.ordinal_stream_contract import (
        ordinal_pick_is_finite_grammar,
    )

    if not ordinal_pick_is_finite_grammar(query):
        return False
    return pick_resolves_reference(query, pending_question)


def candidate_entity_type(item: Mapping[str, Any]) -> str:
    """A row's entity type: stated, or the first registered family whose id field it carries."""
    et = str(item.get("entity_type") or "").strip().lower()
    if et:
        return et
    for family, field in PICK_ID_FIELDS.items():
        if item.get(field):
            return str(family)
    return ""


_candidate_entity_type = candidate_entity_type


def candidates_matching_list_ordinal(
    pending_question: dict | None,
    ordinal: int,
) -> list[dict[str, Any]]:
    """All armed rows whose list ``number`` equals ``ordinal`` (1-based)."""
    if not isinstance(pending_question, dict) or ordinal < 1:
        return []
    out: list[dict[str, Any]] = []
    for item in pending_question.get("candidates") or []:
        if not isinstance(item, dict):
            continue
        if int(item.get("number") or 0) == int(ordinal):
            out.append(dict(item))
    return out


def candidate_for_pick(
    query: str,
    pending_question: dict | None,
    *,
    prefer_entity_type: str = "",
) -> dict[str, Any] | None:
    """Map a finite-grammar pick to the full candidate row.

    Typed ``<noun> N`` picks prefer ``entity_type`` + ``source_ordinal``
    (original dual-stream index) so a clarify that renumbered short-list 1/2
    still honors the kind the user named.

    ``prefer_entity_type``: when two lists share numbers, a bare ``#7`` must
    not open the wrong stream (a row of one list mistaken for the other's).

    **Bare ordinal collision:** when the same ``number`` appears on ≥2 entity
    types and no prefer/typed kind is set, return ``None`` (never silent first
    match). Dual-stream / entity_pick must re-clarify.
    """
    if not isinstance(pending_question, dict):
        return None
    candidates = pending_question.get("candidates") or []
    prefer = (prefer_entity_type or "").strip().lower()
    sel = parse_inventory_select_pick(query, pending_question)
    if sel is not None:
        return sel
    path_sel = parse_discovery_path_select(query, pending_question)
    if path_sel is not None:
        return path_sel
    typed = parse_typed_entity_pick(query)
    if typed is not None:
        kind, n = typed
        # 1) source_ordinal + entity_type (dual-stream original list index)
        for item in candidates:
            if not isinstance(item, dict):
                continue
            if str(item.get("entity_type") or "").strip().lower() != kind:
                continue
            so = int(item.get("source_ordinal") or 0)
            if so == n:
                return dict(item)
        # 2) short-list number + entity_type
        for item in candidates:
            if not isinstance(item, dict):
                continue
            if str(item.get("entity_type") or "").strip().lower() != kind:
                continue
            if int(item.get("number") or 0) == n:
                return dict(item)
        return None

    n = parse_list_ordinal_pick(query, pending_question)
    if n is None:
        return None

    # Prefer typed stream when dual lists share ordinals.
    if prefer and prefer in PICK_ID_FIELDS:
        for item in candidates:
            if not isinstance(item, dict):
                continue
            if int(item.get("number") or 0) != n:
                continue
            if _candidate_entity_type(item) == prefer:
                return dict(item)
        # Prefer miss: do not fall through to the other stream (wrong surface).
        return None

    matches = candidates_matching_list_ordinal(pending_question, n)
    if not matches:
        return None
    # Dual-stream rule: never invent which type a bare #N meant.
    types = {_candidate_entity_type(m) for m in matches if _candidate_entity_type(m)}
    if len(types) >= 2:
        return None
    return matches[0]


__all__ = [
    "PICK_ID_FIELDS",
    "SELECT_NOUNS",
    "build_pending_question",
    "candidate_entity_type",
    "generic_candidate",
    "match_inventory_select",
    "source_ordinal_of",
    "candidate_for_pick",
    "candidates_matching_list_ordinal",
    "extract_explicit_ordinals",
    "extract_ordinal_words",
    "is_finite_grammar_pick",
    "is_ui_chip_send_text",
    "parse_discovery_path_select",
    "parse_finite_grammar_pick",
    "parse_inventory_select_pick",
    "parse_list_ordinal_pick",
    "parse_typed_entity_pick",
    "pending_question_age_minutes",
    "pending_question_is_stale",
    "pick_claims_turn",
    "pick_resolves_reference",
    "read_pending_question",
]
