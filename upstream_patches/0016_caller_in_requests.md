# Core proposal 16 — make the authenticated caller a public, reliable part of every request

For the one agent that owns `korodexios-core`. Self-contained: what to build, where, how to test,
what not to do. Checked against the code of chassis 0.4.1 (the installed package), not against
memory. The chassis is never edited from assay-wiki; this is a request.

Requested by: assay-wiki (a consumer). The change is generic and must stay free of anything
specific to that project.

## 1. Problem

A project that keeps an audit trail needs the **actor** of a write to be the authenticated
identity, not a string the client typed. assay-wiki records who decided (`trust attest --actor`,
`decide`, `bundle unpack`); today `--actor` is free text, so any operator or admin token can attest
"as" anyone, for example from a browser console that goes through `POST /api/v1/rpc`.

## 2. What the core already does (do not rebuild it)

- `IpcServer.identify(token)` returns `Caller(name, role, source)`; `source` is `shared`, `user`
  or `anonymous` (`kernel/ipc.py`, `identify`).
- `_ControlHandler._route` wraps the whole request in `with acting_as(caller):` (`kernel/ipc.py`,
  `_route`). `acting_as` sets the `_CALLER` context variable in `kernel/users.py`.
- `current_caller()` (`kernel/users.py`) returns it. Module route handlers and **synchronous** rpc
  commands run on the same thread inside that block, so `current_caller()` already works for them.

So the consumer can already bind `actor` to `current_caller().name` for a synchronous call. What is
missing is below.

## 3. The gaps (this is the work)

### 3.1 A background job loses the caller

`JobManager.submit` (`kernel/jobs.py`) starts `threading.Thread(target=self._run, ...)`. A new
thread does **not** inherit a `ContextVar`, so inside a job started with
`POST /api/v1/rpc {"background": true}` `current_caller()` is `None`, although the job already
stores `user=`. The same command therefore sees an identity when run synchronously and none when
run as a job. Required: the job body runs with the caller that submitted it.

Do it by capturing the context when the job is submitted and running the call in it:

```python
ctx = contextvars.copy_context()
thread = threading.Thread(
    target=ctx.run, args=(self._run, job, call), name=f"kdx-{job.id}", daemon=True
)
```

(`copy_context()` at the top of `submit`, on the submitting thread, which is inside
`acting_as(caller)`.) Check that `Job.user` and the audit entry for the job still match the caller.

### 3.2 `current_caller` is not public API

It is importable only from `korodexios_core.kernel.users`. Export `Caller`, `current_caller` (and
`acting_as` only if you want tests to be able to simulate a caller) from `korodexios_core/__init__.py`
and list them in `__all__`, with a docs sentence that a module may rely on them. Without this a
consumer is reaching into kernel internals that may move.

### 3.3 Make it explicit on the request objects (convenience, optional but preferred)

- `IpcRequest.caller: Caller | None = None`, filled in `_serve_module_route` from the `caller`
  argument it already receives. Appended last, frozen dataclass, so existing constructors keep
  working. Today assay-wiki re-derives the caller by calling `chassis.ipc.identify` on the raw
  `X-Kdx-Token` header (`retrieval/module.py`, `_token_user`); that code can then go.
- `CliRequest.caller: Caller | None = None`, set where the chassis builds the rpc `CliRequest`
  (`kernel/chassis.py`, around line 1038, which already calls `current_caller()` for the role
  check). `None` for a local terminal, where the OS user is the identity; do not invent one.

If you only do one of 3.3, do `CliRequest.caller`: that is the path that matters for `--actor`.

## 4. Non-goals

- No change to roles, to what a role may call, or to `rpc` authorization.
- No new endpoint, no new persistence, no dependency.
- Do not make the core overwrite or reject `--actor`. Which commands bind their actor to the
  identity is the consumer's decision.
- `auth=False` routes and a chassis with auth switched off keep `caller=None` or `anonymous`
  exactly as `identify` returns today.

## 5. Tests

1. Synchronous rpc as a named user (`kdx users add alice --role operator`): a test command that
   returns `current_caller().name` yields `alice`; with the shared token it yields the owner name.
2. The same command with `"background": true`: after the job finishes, its result holds `alice`
   (this fails on 0.4.1, which is the proof of 3.1). Two jobs submitted by different users in a
   row each see their own caller.
3. A module route handler sees `request.caller` equal to `current_caller()` (if 3.3 is done); a
   viewer token on a route that needs a contributor still gets 403 and the handler never runs.
4. A local `kdx` invocation: `CliRequest.caller is None`.
5. `from korodexios_core import Caller, current_caller` works; a test that imports from the
   package root.
6. Whole suite, `ruff check src tests` and the project's type checker. Routes and commands that do
   not use any of this behave byte for byte as before.

## 6. Compatibility and release

Additive. `CORE_API_VERSION` stays `"2"`. Consumers pin the chassis exactly
(`requires_core = "==0.4.1"` in every module manifest of assay-wiki), so ship under the current
version as an unreleased commit or announce the bump so every pin can move together.

## 7. What assay-wiki does afterwards

1. `trust attest`, `decide`, `bundle unpack` take the actor from `request.caller` (or
   `current_caller()`) when it is a named user, and keep `--actor` only as a display label. A
   local terminal keeps trusting `--actor`.
2. `retrieval._token_user` is replaced by `request.caller`.
3. Tests with real viewer, contributor and operator tokens, including a background job.

Until 3.1 lands the consumer can already do step 1 for synchronous calls with `current_caller()`.
The consumer will not rely on it for background jobs.

## 8. Acceptance criteria

- Tests 1 to 6 pass; the full suite is green.
- A background job started by user `alice` sees `alice`, not `None`.
- `Caller` and `current_caller` are importable from `korodexios_core`.
