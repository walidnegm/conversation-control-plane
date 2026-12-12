# Contributing to the Conversation Control Plane

Thanks for considering a contribution. The package is small on purpose: it is the authority kernel
for multi-agent conversations — who owns the turn, what act it carries, and whether that act may
run. Read the README, and run the reference host, before proposing a change to the contract
itself.

## Start here

```bash
pip install -e ".[dev]"
pytest -q
python examples/e2e_host_loop.py
```

## How a change lands

1. Branch from `main` and open a pull request into it. `main` is protected: a pull request merges
   when the required checks pass (Tests on Python 3.11 and 3.12; Package builds and installs) and a
   maintainer merges it, squashing it to one commit.
2. **A fix comes with the test that fails without it**, written against the behaviour (call the
   function, assert the outcome), not against the source text.
3. **The package stays a library.** `src/conversation_control_plane` depends on `pydantic` and
   `sqlalchemy` only. Host behaviour reaches it through the hooks a host registers, never through an
   import of the host. Nothing in `src/` imports `examples/`.
4. **A change to the contract is a decision.** A new invariant, anti-pattern or failure mode names
   the class of failure it prevents (not one incident), the layer that owns it (cognition, control
   or host delivery), and its proof. Use the *Contract change* issue template to propose one first.
5. Record user-visible changes under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).

| Level | What lives there |
|-------|------------------|
| **Package** (`src/conversation_control_plane`) | Ledger, turn claims, `decide_turn`, act and delivery contracts, deferred operations |
| **Reference host** (`examples/library_desk/`) | A host unrelated to the product the kernel came from, and the storage schema. CI runs it |
| **Examples** (`examples/*.py`) | The host loop end to end on PostgreSQL, and the vocabulary probe |

## Hosts adopt the kernel; they do not fork it

This repository is the only implementation of the kernel. A host — Bot0, which the
kernel came from, included — depends on a released version and extends it through
the host hooks; it never carries its own copy.

- **What belongs here:** mechanisms every host needs: turn claims, the ledger and its
  journal, the decision precedence, transitions, delivery, completion, deferred
  operations, the `KindSpec` type and the hook contracts.
- **What belongs to a host:** its kinds, agents, product gates and wording. It
  registers them through the hooks at start-up. A change that would name a host's
  kind, agent or product concept here is a hook the host fills instead.
- **The hooks are a plain typed interface**, documented, versioned (a breaking change
  is a new minor version before 1.0, recorded in the CHANGELOG) and tested by an
  example host in this repository. Registration is deterministic and idempotent, and
  a wrong registration fails at start-up, not on a user's turn. No plugin framework
  or discovery: this is an embedded Python library.
- **A kernel bug found in a host is fixed here**, as a pull request with the test
  that fails without it; the host then moves its pin. A security bug follows
  [SECURITY.md](SECURITY.md) first.
- **Hosts pin an immutable version:** a release tag or a full commit SHA, never a
  branch.

## Licence of contributions

The project is licensed under the [Apache License 2.0](LICENSE). By submitting a contribution you
agree that it is licensed under the same terms (section 5 of the licence).

Report a security problem privately, never in an issue: see [SECURITY.md](SECURITY.md).
