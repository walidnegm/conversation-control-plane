"""Allow-tables: the kernel declares them and keeps the rules; the host supplies the rows."""
from __future__ import annotations

import pytest

from conversation_control_plane import pre_decide_owner_contract as pre, tables
from conversation_control_plane.tables import TableRegistrationError


@pytest.fixture(autouse=True)
def _empty_tables():
    saved = dict(tables._ROWS)
    tables._reset_for_tests()
    yield
    tables._reset_for_tests()
    tables._ROWS.update(saved)


def test_an_unregistered_table_is_empty_and_the_rule_is_generic():
    assert len(pre.STICKY_PRE_DECIDE_OWNERS) == 0 and dict(pre.FREE_TEXT_CLAIMANT_SURFACES) == {}
    # With no sticky owners, every pre-decide dispatch may run.
    assert pre.pre_decide_dispatch_allowed("checkout", "anything")


def test_the_rule_reads_the_host_rows():
    tables.register_tables({
        "pre_decide.sticky_owners": {"checkout"},
        "pre_decide.universal_ok": {"reset"},
        "pre_decide.extra_by_owner": {"checkout": {"pay"}},
    })
    assert pre.pre_decide_dispatch_allowed("checkout", "reset")
    assert pre.pre_decide_dispatch_allowed("checkout", "pay")
    assert not pre.pre_decide_dispatch_allowed("checkout", "browse")
    assert pre.pre_decide_dispatch_allowed("default", "browse")
    assert pre.STICKY_PRE_DECIDE_OWNERS | {"x"} == frozenset({"checkout", "x"})
    assert pre.PRE_DECIDE_ALLOWED_EXTRA_BY_OWNER["checkout"] == frozenset({"pay"})


def test_a_registration_that_contradicts_itself_is_refused():
    tables.register_tables({"pre_decide.sticky_owners": {"checkout"}})
    tables.register_tables({"pre_decide.sticky_owners": ["checkout"]})  # same rows: idempotent
    with pytest.raises(TableRegistrationError):
        tables.register_tables({"pre_decide.sticky_owners": {"browse"}})
    with pytest.raises(TableRegistrationError):
        tables.register_tables({"no.such.table": set()})
    with pytest.raises(TableRegistrationError):
        tables.register_tables({"pre_decide.universal_ok": "reset"})
