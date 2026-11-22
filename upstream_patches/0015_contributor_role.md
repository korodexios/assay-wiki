# Core proposal 15 — a drop-box role: `contributor` and `IpcRoute(role=...)`

For the one agent that owns `korodexios-core`. This file is self-contained: it says what to
build, where, how to test it, and what not to do. A working reference diff is next to it
(`0015_contributor_role.patch`, made against core commit `0d022f6`); apply it with `git apply`
or write the change afresh from this description.

Requested by: assay-wiki (a consumer of the chassis). The change is generic and must stay
free of anything specific to that project.

## 1. Problem

A control-plane token today is one of three roles: `viewer` (reads status, logs, config, events,
jobs), `operator` (also runs every module command and job) and `admin` (also dangerous commands,
reload, stop). A module can publish its own HTTP routes (`IpcRoute`), but the chassis decides who
may call them with a fixed rule: `GET`/`HEAD` need a viewer, any other verb needs an operator.

So a client that should be able to **hand something in and nothing else** (a sensor posting
readings, a CI job uploading a report, a webhook, a form, an automated agent leaving a note) has
to be given `operator`. That also lets it run every module command: decide, apply, undo, back up,
stop services. The only alternative is an unauthenticated route, which loses the user store and
the audit log.

## 2. Goal and non-goals

Goal: a role between `viewer` and `operator` that can call exactly the module routes which say
they accept it, and nothing that needs `operator`.

Non-goals (do not do these in this change):

- No per-token scopes or permission lists (see section 9 for that alternative).
- No change to how `rpc`, jobs, `reload`, `shutdown`, the audit route or `CliCommand.role` check
  roles. A contributor must still get 403 from all of them.
- No new endpoint, no new persistence format, no new dependency.
- No change to the meaning of any existing role or to any route that does not opt in.

## 3. Design

### 3.1 The role

`ROLES` in `kernel/users.py` becomes `("viewer", "contributor", "operator", "admin")`, weakest
first. The existing helpers (`role_rank`, `role_allows`, `Caller.allows`) already compare by
position, so a contributor holds every right of a viewer and none of an operator. A contributor
therefore may read status, logs and so on (everything a viewer may) and may call routes that name
`contributor` or a weaker role.

Everything that lists roles already derives from `ROLES` (`kdx users add --role`, `kdx users
role`, `UserStore.add/set_role` validation, `CliCommand.role` validation), so those follow
without edits. Verify that claim with a search for the literal strings `"viewer"`, `"operator"`,
`"admin"` outside `kernel/users.py` before finishing; each remaining hit is either a deliberate
requirement or needs a decision.

### 3.2 The route field

`IpcRoute` (in `kernel/ipc.py`) gains one field, appended last so positional use is unaffected:

```python
role: str = ""
"""The least role allowed to call the route; empty: viewer for reads, operator for writes."""
```

Semantics:

- Empty string keeps today's behaviour exactly.
- A non-empty value must be in `ROLES`; `IpcRoute.__post_init__` raises `IpcError` (with a hint
  that says "leave role empty or name an existing role") at registration time, never at request
  time, in the same style as the existing path and method checks.
- The value applies to every verb the route accepts. A route that wants `contributor` for `POST`
  and a different role for `GET` is two routes.
- `IpcRoute.as_dict()` includes `"role"`, so route listings (and anything built on them) show it.
- `auth=False` routes stay open as before; `role` is only consulted when `auth` is true.

### 3.3 The check

In `IpcHandler._serve_module_route` the line

```python
required = "viewer" if method in ("GET", "HEAD") else "operator"
```

becomes

```python
required = route.role or ("viewer" if method in ("GET", "HEAD") else "operator")
```

The refusal path (`self._refuse(ipc, route.path, caller, required)`) and the audit entry
(`denied: needs <role>`) already take the role name from `required`, so a denied contributor
call is audited as "needs contributor" or "needs operator" with no further change. Import
`ROLES` from `.users` in `ipc.py`.

### 3.4 What must stay true (security review points)

- A contributor token cannot reach `POST /api/v1/rpc`, the job routes, `reload`, `shutdown` or the
  audit route: they require `operator` or `admin` and use their own checks.
- A contributor cannot raise its own role: `kdx users` is a terminal command that edits the file;
  there is no HTTP route for it. State this in the test as a comment, do not add a route.
- The shared `core.ipc.token` is still the built-in admin `owner`.
- Roles remain a limit on what the control plane lets a caller ask for, not on what the process
  may touch; the docs sentence to that effect stays.
- `GET /api/v1/whoami` must report `"role": "contributor"` for such a token (it prints whatever
  role the store holds, so confirm rather than assume).

## 4. Files to change

| File | Change |
| --- | --- |
| `src/korodexios_core/kernel/users.py` | `ROLES`; module docstring (order and a `contributor` bullet) |
| `src/korodexios_core/kernel/ipc.py` | import `ROLES`; `IpcRoute.role`, validation, `as_dict`; the `required` line |
| `docs/CLI_REFERENCE.md` | add a `contributor` row to the roles table: "also call module routes that declare `role="contributor"` (a drop-box); runs no command" |
| `docs/` (module authoring / routes section, if one exists) | document `IpcRoute(role=...)` with a three-line example |
| `CHANGELOG.md` | one "Added" entry under Unreleased |
| `tests/test_users.py` | the tests in section 5 |

Locale catalogues (`locales/*/korodexios.po`): the `--role` help text is built from `ROLES` at
run time, so no string changes are expected. After the change run the core's own i18n test; if it
reports a changed message, update the catalogues the way `docs/TRANSLATING.md` describes.

## 5. Tests (all in `tests/test_users.py`, using the existing helpers `ipc_chassis`, `http_call`, `rpc`)

1. `IpcRoute(path=..., handler=..., role="root")` raises `IpcError` mentioning "role";
   `IpcRoute(..., role="contributor").as_dict()["role"] == "contributor"`.
2. A chassis with a viewer, a contributor and an operator token and two registered `POST` routes,
   one with `role="contributor"` and one without:
   - drop-box route: viewer 403, contributor 200, operator 200;
   - plain route: contributor 403, operator 200 (the old rule still stands).
3. A contributor token: `rpc` answers 403; `GET /api/v1/status` answers 200.
4. The audit log records the denial with the required role (reuse the pattern of
   `test_roles_over_the_control_plane`).
5. `GET /api/v1/whoami` with a contributor token reports `"role": "contributor"`.
6. `kdx users add NAME --role contributor` and `kdx users role NAME contributor` succeed and
   `kdx users list` shows it.

Then run the whole suite (`pytest -q`), `ruff check src tests` and the type checker the project
uses. The reference patch passed the full suite (777 passed, 23 skipped, on Windows); the same
should hold on Linux and macOS.

## 6. Compatibility and release

- Additive: no existing route, token, user file or command changes behaviour.
- A `users.json` written by this version with a `contributor` user is rejected by an older core
  (unknown role). Say so in the changelog entry. Do not add a migration.
- Consumers pin the chassis exactly (`requires_core = "==0.4.0"` in every module manifest of
  assay-wiki). If this ships under a new version string, every such consumer must update its pin;
  prefer shipping it under the current version as an unreleased commit, or announce the bump.
- `CORE_API_VERSION` stays `"2"`: nothing existing breaks.

## 7. What the consumer does afterwards

assay-wiki already feature-detects the field (`dataclasses.fields(IpcRoute)` contains `role`) and
then declares `POST /api/v1/kb/submit` with `role="contributor"`. When the core lands, the consumer
runs `uv lock --upgrade-package korodexios-core` and adds a test with a real contributor token. No
other consumer change is needed.

## 8. Other uses (why this belongs in the core)

Sensors and scripts posting readings; CI jobs uploading reports; webhooks and forms; bots that may
leave a note or a ticket; backup or monitoring agents that report status back. In each case the
client may add material but must not operate the system.

## 9. Alternative the core owner may prefer: token scopes

Instead of one more rank, a token could carry named scopes (`"kb:submit"`, `"metrics:post"`) and a
route could declare `scope="kb:submit"`; `viewer`/`operator`/`admin` would keep their meaning and a
scope would add one narrow right. This is more flexible (two different drop-boxes with different
holders) and more work: a scope field in `users.json`, `kdx users scope add/remove`, scope
checks next to role checks, audit fields, and a decision about whether scopes combine with roles.
If the owner chooses scopes, keep the route-side declaration (`IpcRoute(scope=...)`) and the
"checked at registration time" rule from section 3.2, and let the consumer's feature detection
switch to the new field name. If both are wanted, ship the role first: it is the smaller step and
does not block scopes later.

## 10. Acceptance criteria

- Every test in section 5 passes and the full suite is green.
- With a contributor token: the drop-box route answers 200, every other write route and `rpc`
  answer 403, and the denial is in the audit log.
- Routes without `role` behave byte for byte as before.
- Docs and changelog describe the role and the route field.
