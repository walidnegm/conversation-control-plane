# Security policy

## Reporting a vulnerability

Report a vulnerability privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability**. Please do not open a public issue, discussion or pull request for it.

Say what is affected (a module of the package, the reference host or an example), the version or
commit, how to reproduce it, and what an attacker gains. We acknowledge a report within five working
days and tell you what we will do about it. We credit reporters who want credit once a fix is
released.

## Supported versions

The Conversation Control Plane is pre-1.0. Security fixes are made on `main` and released in the
next version; earlier versions are not patched.

## What the design assumes

These are deliberate, and a report that one of them can be broken is in scope:

- **The model has no operational authority.** A classifier proposes enums and typed slots; it never
  selects a tool, grants itself permission or writes control state. A path where model output
  reaches an effect without passing `decide_turn` and the host's authority check is a vulnerability.
- **Turn ownership fails closed.** A turn runs only under a claim; when the claim cannot be taken or
  verified the turn is refused, not run unclaimed.
- **The ledger is the state of record and has one writer.** Control keys are written only through
  the decision boundary; a second writer, or a way to make a stale state authorize an act, is in scope.
- **An id is not a credential.** A reference the host did not mint on the current path is grounded
  against live state before it is used.
- **Execution is idempotent.** A resumed or retried turn must not run an effect twice.

The package is a library: it opens no network port and calls no model. Out of scope: the security of
the host that embeds it (its authentication, its tools, its model provider), and findings that need
an attacker who can already write the host's database.
