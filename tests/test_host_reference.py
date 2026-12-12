"""docs/host-reference.md is generated from the code; it is never stale and nothing in it is blank."""
from __future__ import annotations

import pytest

from conversation_control_plane import tables
from scripts import generate_host_reference as ref


def test_every_registration_spec_table_and_host_member_is_described() -> None:
    assert ref.missing() == []


def test_the_reference_matches_the_code() -> None:
    assert ref.DOC.is_file(), "run: python scripts/generate_host_reference.py"
    assert ref.DOC.read_text(encoding="utf-8") == ref.render(), (
        "docs/host-reference.md is stale: run python scripts/generate_host_reference.py"
    )


def test_a_table_needs_a_description() -> None:
    with pytest.raises(tables.TableRegistrationError):
        tables.declare("test.undescribed", tables.SET, "  ")
