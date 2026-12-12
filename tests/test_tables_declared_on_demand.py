"""A host may register a table before importing the kernel module that declares it."""
from __future__ import annotations

import subprocess
import sys


def test_a_table_registers_whatever_the_host_imported_first() -> None:
    # A fresh interpreter: only ``tables`` is imported, so the module declaring the table has not run.
    code = (
        "from conversation_control_plane import tables\n"
        "tables.register_tables({'references.pick_id_fields': {'branch': 'branch_id'}})\n"
        "from conversation_control_plane.pending_question import PICK_ID_FIELDS\n"
        "assert dict(PICK_ID_FIELDS) == {'branch': 'branch_id'}\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_an_undeclared_table_is_still_refused() -> None:
    code = (
        "from conversation_control_plane import tables\n"
        "try:\n"
        "    tables.register_tables({'no.such_table': {}})\n"
        "except tables.TableRegistrationError:\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(1)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
