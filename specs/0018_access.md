# 0018 — Intent-scoped access over registered collections

Access answers one question before any content is opened: is this intent allowed over this
path, right now, under the registered collection? It fails closed: nothing registered,
nothing owned, or two owners means no.

## Inputs

- `contracts/access.json` — the registered collections (path prefix, authority mode,
  intents, protections), the intent list, and the protection list. Part of the pinned
  bundle.
- An intent: `read`, `index`, `model`, `advise`, `propose`, `apply`, `create`.
- A vault-relative path, and optionally the classification tags of the object.

## Outputs

- `AccessDecision`: allowed or refused, the collection that answered, its authority mode,
  the reason codes, and the protections that fired.
- An explanation: which rule answered, and the plain statement that an explanation never
  grants authority.

## Authority modes

| Mode | Meaning |
| --- | --- |
| `managed` | the system may act within its allowlisted intents |
| `human` | only a human decision may change it; automation may read |
| `read_only` | nothing may write, whatever else is configured |

## Protections

| Protection | Effect |
| --- | --- |
| `no_read` | evaluated before the file is opened; the content is never read |
| `protected_tags` | a protected classification tag cannot be moved by an ordinary patch |
| `human_synthesis` | human-authored synthesis cannot be authored or revised by a proposal |

## Reason codes

| Code | Severity |
| --- | --- |
| `ACCESS_ALLOWED` | success |
| `ACCESS_DENIED` | error |
| `ACCESS_UNREGISTERED` | error |
| `ACCESS_AMBIGUOUS_OWNERSHIP` | error |
| `ACCESS_NO_READ` | warning |
| `ACCESS_PROTECTED_TAG` | review |
| `ACCESS_EXPLAIN_ONLY` | info |

## Exit band

- `kdx access list [--json]`: `0` the registered collections and their modes.
- `kdx access check INTENT PATH [--tag T] [--json]`: `0` allowed, `20` refused
  (denied, unregistered, ambiguous, no-read), `30 HELD` a protection routed it to Review.
- `kdx access explain INTENT PATH [--json]`: `0` always; the answer is a rule, not a grant.

## Invariants

1. Fail closed: an unregistered path, an unknown intent, or an ambiguous owner is a
   refusal, never a default allow.
2. `no_read` is evaluated before content is opened, so a refusal provably read nothing.
3. The longest registered prefix owns a path; two collections with the same prefix are an
   ambiguous ownership stop.
4. An explanation never grants authority: `kdx access explain` cannot make a refused
   intent allowed.
5. Proposals and applies re-evaluate the current contract against the exact revision; a
   decision recorded under one bundle fingerprint is refused under another.
6. The invoker, trigger, and model identity are recorded as provenance and never appear in
   an access rule.

## Acceptance scenarios

- A-1: `kdx access check read raw/inbox/a.md` is allowed by the `raw` collection in
  `managed` mode.
- A-2: `kdx access check apply wiki/x.md` under a `read_only` collection is refused with
  `ACCESS_DENIED`; `kdx access check propose wiki/x.md` is allowed.
- A-3: a path outside every registered collection is refused with `ACCESS_UNREGISTERED`.
- A-4: two collections registered with the same prefix stop with
  `ACCESS_AMBIGUOUS_OWNERSHIP`.
- A-5: a `no_read` collection refuses `read` with `ACCESS_NO_READ` and the file is never
  opened (proven by deleting it after registration: the answer does not change).
- A-6: a protected tag on a target makes a `create`/`apply` intent hold with
  `ACCESS_PROTECTED_TAG` (30), not fail.
- A-7: `kdx access explain` names the rule and states that it grants nothing; a refused
  intent stays refused after an explain.

