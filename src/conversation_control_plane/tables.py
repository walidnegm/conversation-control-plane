"""Allow-tables: the kernel keeps their shape and the rules that read them; the host supplies the rows.

A kernel module declares each table it reads, says in one line what a row means, and keeps the
module-level name as a live view:

    STICKY_OWNERS = tables.declare("pre_decide.sticky_owners", tables.SET,
                                   "Owners that hold the turn fail-closed against pre-decide leaves.")

The host fills the tables once at start-up:

    tables.register_tables({"pre_decide.sticky_owners": {"loan", "checkout"}})

A table nobody registered is empty, and every rule reads an empty table as the generic default.
Registration is idempotent; registering a different value for a table already filled is refused.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from typing import Any

SET = "set"                  # a set of names
SET_MAP = "set_map"          # name -> set of names
SEQUENCE = "sequence"        # an ordered tuple
MAP = "map"                  # name -> value

_SHAPES: dict[str, str] = {}
_DOCS: dict[str, str] = {}
_MODULES: dict[str, str] = {}
_ROWS: dict[str, Any] = {}
_EMPTY = {SET: frozenset(), SET_MAP: {}, SEQUENCE: (), MAP: {}}


class TableRegistrationError(ValueError):
    """A table registration names an undeclared table, has the wrong shape, or contradicts one made."""


def _normalise(name: str, shape: str, value: Any) -> Any:
    try:
        if shape == SET:
            if isinstance(value, (str, bytes)):
                raise TypeError("a string is not a set of names")
            return frozenset(value)
        if shape == SET_MAP:
            return {str(k): frozenset(v) for k, v in dict(value).items()}
        if shape == SEQUENCE:
            if isinstance(value, (str, bytes)):
                raise TypeError("a string is not a sequence of rows")
            return tuple(value)
        return dict(value)
    except (TypeError, ValueError) as e:
        raise TableRegistrationError(f"table {name!r} must be a {shape}: {e}") from e


def _rows(name: str) -> Any:
    return _ROWS.get(name, _EMPTY[_SHAPES[name]])


class _LiveSet(Set):
    def __init__(self, name: str) -> None:
        self._name = name

    @classmethod
    def _from_iterable(cls, it: Iterable[Any]) -> frozenset:
        return frozenset(it)

    def __contains__(self, x: object) -> bool:
        return x in _rows(self._name)

    def __iter__(self) -> Iterator[Any]:
        return iter(_rows(self._name))

    def __len__(self) -> int:
        return len(_rows(self._name))

    def __hash__(self) -> int:
        return hash(_rows(self._name))

    def __repr__(self) -> str:
        return f"<table {self._name}: {set(_rows(self._name))!r}>"


class _LiveMap(Mapping):
    def __init__(self, name: str) -> None:
        self._name = name

    def __getitem__(self, k: Any) -> Any:
        return _rows(self._name)[k]

    def __iter__(self) -> Iterator[Any]:
        return iter(_rows(self._name))

    def __len__(self) -> int:
        return len(_rows(self._name))

    def __repr__(self) -> str:
        return f"<table {self._name}: {_rows(self._name)!r}>"


class _LiveSequence(Sequence):
    def __init__(self, name: str) -> None:
        self._name = name

    def __getitem__(self, i: Any) -> Any:
        return _rows(self._name)[i]

    def __len__(self) -> int:
        return len(_rows(self._name))

    def __eq__(self, other: object) -> bool:
        return tuple(self) == (tuple(other) if isinstance(other, Sequence) else other)

    def __hash__(self) -> int:
        return hash(_rows(self._name))

    def __repr__(self) -> str:
        return f"<table {self._name}: {_rows(self._name)!r}>"


_VIEWS = {SET: _LiveSet, SET_MAP: _LiveMap, SEQUENCE: _LiveSequence, MAP: _LiveMap}


def declare(name: str, shape: str, doc: str) -> Any:
    """Declare a table the kernel reads, with one line saying what a row means; return its live view."""
    if shape not in _VIEWS:
        raise TableRegistrationError(f"unknown table shape {shape!r}")
    if _SHAPES.get(name, shape) != shape:
        raise TableRegistrationError(f"table {name!r} is already declared as a {_SHAPES[name]}")
    if not (doc or "").strip():
        raise TableRegistrationError(f"table {name!r} needs a description")
    import sys

    _SHAPES[name] = shape
    _DOCS[name] = " ".join(doc.split())
    _MODULES.setdefault(name, sys._getframe(1).f_globals.get("__name__", ""))
    return _VIEWS[shape](name)


def declared() -> list[tuple[str, str, str, str]]:
    """Every table the kernel declares: ``(name, shape, description, module)``, sorted by name."""
    _declare_all()
    return sorted((n, _SHAPES[n], _DOCS[n], _MODULES[n]) for n in _SHAPES)


_ALL_DECLARED = [False]


def _declare_all() -> None:
    """Import every kernel module once, so every table is declared whatever the host imported first."""
    if _ALL_DECLARED[0]:
        return
    _ALL_DECLARED[0] = True
    import importlib
    import pkgutil

    import conversation_control_plane as _pkg

    for mod in pkgutil.iter_modules(_pkg.__path__):
        importlib.import_module(f"{_pkg.__name__}.{mod.name}")


def register_tables(rows: Mapping[str, Any]) -> None:
    """Fill declared tables. Idempotent per table; a different value for a filled table is refused."""
    if any(name not in _SHAPES for name in rows):
        _declare_all()
    staged: dict[str, Any] = {}
    for name, value in rows.items():
        if name not in _SHAPES:
            raise TableRegistrationError(f"no such table: {name!r}")
        norm = _normalise(name, _SHAPES[name], value)
        if name in _ROWS and _ROWS[name] != norm:
            raise TableRegistrationError(f"table {name!r} is already registered with different rows")
        staged[name] = norm
    _ROWS.update(staged)


def declared_tables() -> dict[str, str]:
    """Every declared table and its shape."""
    return dict(_SHAPES)


def registered_tables() -> frozenset[str]:
    """The tables the host has filled."""
    return frozenset(_ROWS)


def _reset_for_tests() -> None:
    _ROWS.clear()
