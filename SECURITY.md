# Security policy

## Reporting a vulnerability

Please report security problems **privately**: on GitHub open the repository's
**Security** tab and choose **Report a vulnerability**. Do not open a public issue,
pull request or discussion for them.

Say what an attacker can do, against which version, and how to reproduce it (a failing
test is ideal). This is a one-person project: expect a first answer within a week. A
confirmed problem is fixed in a PATCH release and named in `CHANGELOG.md`; you are
credited there unless you ask not to be.

A problem in the chassis itself (`korodexios_core`: the control plane, tokens, sessions,
the vault for secrets, backups) belongs to
[korodexios-core](https://github.com/korodexios/korodexios-core); report it there the
same way.

## Supported versions

Only the latest release is supported. assay-wiki is 0.x (beta): a fix is not
back-ported to older versions.

## What counts

The promises below are the security boundary of assay-wiki; anything that breaks one is
a vulnerability:

- An agent never changes the knowledge layer (`wiki/`) on its own: every change passes a
  Review case and a person's decision, and the machine reviewer never goes above silver.
- A token acts only within its role (`viewer` reads, `contributor` writes its own notebook
  and submissions, stronger roles operate) and only as its own user.
- Text in a note, a submission or a proposal that asks for permission or changes rules is
  stored as text and never obeyed.
- Paths stay inside the vault; a note never reaches files outside it.
- An unchanged vault does no work and writes no state; a tampered note or record is
  reported, never silently accepted.

## Running it safely

- Keep the control plane on `127.0.0.1` unless other machines need it. When they do, list
  the names they use in `core.ipc.allowed_hosts` and put it behind your own firewall.
- Give every agent its own user and token with the smallest role
  (`kdx users add my-agent --role contributor`). Do not share one operator token between
  agents.
- Keep `kdx.local.yml`, `kdx.local.vault`, `.env` and `var/` out of git (the shipped
  `.gitignore` does).
- Never put a token, password or key into a note: name the file that holds it.
