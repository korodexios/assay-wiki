# 0047 — Who writes the proposal: agents, a robot, or agents first

## Purpose

An agent's submission (`kb submit`, `kb promote`) lands in `raw/agents/<agent>/` and the gate says
`work_required`. From there a **proposal** (spec 0008: pages with verbatim anchors) must be written
before a person sees a Review case. Until 2026-11-22 nobody wrote it: `assign` and `propose` needed
the operator role, agents are contributors, and no process proposed on its own. Review stayed empty.

This spec fills that step in two ways and lets the owner choose, without the system probing whether
an agent is running (agents are switched on when the owner feels like it, not 24/7).

- **A — agents propose.** A contributor may freeze the work contract and submit a proposal.
- **B — the robot proposes.** A deterministic, model-free proposer files each agent submission
  verbatim as one page. It never reads meaning, so a person checks the text in Review.

Neither path decides anything: every proposal becomes a Review case for a human (spec 0009/0010).

## Configuration

`modules.proposal.proposer` (string):

| value | meaning |
| --- | --- |
| `agents` (default) | Only agents (or a person) propose. The robot does nothing and nothing is scheduled. |
| `agents_then_robot` | Agents first. Work no agent has answered within `robot_wait_hours` of the contract being issued is filed by the robot. |
| `robot` | The robot files agent submissions on its next tick. Agents may still propose first. |

`modules.proposal.robot_wait_hours` (int, default `24`, `0` = no wait) applies to
`agents_then_robot` only. An unknown value of `proposer` means `agents`.

**Availability is a time, not a probe.** The wait *is* the availability signal: an agent that was on
would have answered within it. Nothing pings agents, nothing is polled outside the robot's own tick.

## Rules

- **P-1 Contributors may propose (A).** `assign issue|current|show|list` and `proposals show|list`
  are `role="viewer"` for reads and `role="contributor"` for `assign issue` and `propose`. Over the
  control plane (rpc/MCP) a contributor sends the payload with `propose --payload JSON`; reading a
  payload *file* on the daemon's host is refused for a caller below operator
  (`PROPOSAL_MALFORMED`, "send --payload"), so a remote agent cannot make the daemon read a path.
- **P-2 The robot is deterministic.** Zero model calls, zero memory calls. Same contract, same
  sources, same payload, so a repeat is `PROPOSAL_REPLAY`.
- **P-3 The robot only files agent submissions.** It acts on an open contract only when **every**
  assigned source is under `agents/` with front matter `origin: ai`. Anything else (a person's
  capture, a document, a drifted source) needs an agent or a person: `PROPOSER_NOT_ELIGIBLE`, and
  the robot leaves the contract alone.
- **P-4 One verbatim page per submission.** Target `<first creation root>/<agent>/<file name>`
  (`wiki/inbox/claude/x.md`), title from the front matter (else the file name), body = the
  submission's body without front matter, anchor = its first non-empty line, coverage `page` for
  every source, outcome `supported`, invoker `robot`, trigger `scheduler` (or `manual` for
  `proposals robot`), and one uncertainty saying no model read the text. Intake (spec 0008) judges
  it like any other proposal; `TARGET_EXISTS` and the other holds still apply.
- **P-5 When the robot acts.** On its tick (every 10 minutes, scheduled only when `proposer` is
  not `agents`): if the gate says `work_required` and no contract is open, the robot issues one
  (the issue time starts the wait); then it files the open contract when the mode allows and P-3
  holds. `kdx proposals robot` runs one pass now in any mode: a person's explicit request.
- **P-7 A settled submission rests.** When a person applies or rejects a proposal's case, every
  source of its work contract that has no record yet and still holds the bytes the contract froze
  is registered, with the origin its front matter states. The gate then reports no work for it,
  and the next submission is filed alone instead of with every submission ever settled. A
  submission edited after its contract was frozen stays unregistered: it is new work.
- **P-8 A submission waiting in Review is not filed again.** While a page of an accepted proposal
  holds a submission in a case a person has not settled (open or decided), the robot accounts for
  it as `deferred` ("already waits in Review in an earlier case") and files only the new
  submissions, so the next one gets its own case instead of merging into the older case by its
  first target. When nothing new is left, the robot files nothing (`answered`). Found by the
  console audit (spec 0048): a second note filed while the first waited vanished into the first
  case and reached no person.
- **P-9 The live world is a fresh scan.** The gate (`preflight`) and the work contract's live
  fingerprints (`assignment.fingerprints`, which staleness, "already answered", `assign current` and
  the intake of an agent's proposal read) take a scan themselves, never the scan a daemon took at
  start. A note an agent hands in over MCP to a running daemon is seen by the next gate, robot pass
  ("File them for Review") or contract without a `kdx scan` in between, also while an earlier note
  still waits in Review, and a proposal against a contract whose world moved meanwhile is refused
  as stale. Found by the console audit on core 0.11 (spec 0048).
- **P-6 Honest status.** `kdx proposals proposer` shows the mode, the wait, the open contract, its
  age, whether the robot may file it and when: `PROPOSER_WAITING` (an agent still has time),
  `PROPOSER_NOT_ELIGIBLE`, `PROPOSER_READY`, `PROPOSER_IDLE` (no open work, or mode `agents`).

## Reason codes

| code | severity | meaning |
| --- | --- | --- |
| `PROPOSER_IDLE` | info | nothing for the robot: no open work, or mode `agents` |
| `PROPOSER_WAITING` | info | the open contract waits for an agent until the wait is over |
| `PROPOSER_READY` | info | the robot may file the open contract now |
| `PROPOSER_NOT_ELIGIBLE` | review | the contract holds sources that are not agent submissions |
| `PROPOSER_FILED` | success | the robot filed a proposal; the intake codes follow |

## Exit bands

`proposals proposer`: `0`. `proposals robot`: the intake band when it filed (`0` accepted, `30` held,
`20` fatal), `10` idle, `30` not eligible.

## Not done here

- A model-backed proposer (summarising instead of filing verbatim) is a later step: it would be an
  agent like any other, using path A.
