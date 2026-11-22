# 0036 — Cross-cutting rules: identifiers, files, line endings, concurrency, authority

These rules apply to every capability. Each one is enforced in code and pinned by a test named
in the right-hand column.

## Rules

| Rule | Enforced by | Test |
| --- | --- | --- |
| An identifier from outside is never a path. Every id is checked against its pattern and the result must stay under its own folder (`domain/ids.id_path`) | `ids.id_path` at every id-to-path site | `test_remediation_phase1::test_an_id_is_never_a_path` |
| A record is written atomically: temporary file in the same folder, `fsync`, `os.replace`, UTF-8 with LF line endings (`domain/fsio`) | `fsio.atomic_write_text/bytes` | `test_transactions`, `test_remediation_phase2` |
| JSON read from disk or from a host is parsed by one wrapper that turns excessive nesting into a refusal, not a traceback (`domain/jsonio`) | `jsonio.loads` | `test_remediation_phase1::test_deeply_nested_json_is_a_refusal_not_a_crash` |
| Records and contracts use LF. A user's note may arrive with CRLF: source identity treats a line-ending-only change as the same capture, never as drift (`domain/sources`, `identity`, `scan`) | `body_hash_of`, `identity.drift`, `scan.moved` | `test_remediation_phase3::test_a_line_ending_only_change_is_not_drift` |
| A move keeps the exact bytes it moves; an undo restores the exact bytes it backed up | `PlannedOperation.exact` | `test_remediation_phase3::test_undo_restores_the_exact_bytes_of_a_note_that_was_never_normalized` |
| A symbolic link is never followed out of its layer or its import root | `scan._walk`, `importer.walk_candidates`, `corpus.walk_corpus` | `test_remediation_phase3::test_a_symlink_out_of_the_layer_does_not_enter_the_scan` |
| Listings are ordered by posix text, case-sensitively, so fingerprints agree across operating systems | `fsio.sorted_posix` | `test_remediation_phase3::test_listings_are_ordered_the_same_way_on_every_os` |
| One writer at a time: the transaction spine holds a vault lock; a second writer is `blocked` (`BLOCKED_TRANSACTION`, band 12) | `fsio.exclusive_lock`, `txn.apply_operations` | `test_remediation_phase2::test_two_writers_never_run_a_transaction_at_once` |
| A plan is checked against its content, not its presence: every `--apply` recomputes the plan id from what the plan file says | `triage`, `trust`, `importer`, `gardening`, `learning`, `interchange` | `test_remediation_phase3` |
| Authority is never declared by the caller's own text. Gold needs an attestation record from a named human; the actor kind is never defaulted; only the trust layer rewrites a trust block | `trust`, `txn.plan(trust_block=)` | `test_remediation_gold` |
| Official documentation a named human places is Gold through `corpus apply --official` | `trust.mirror_official` | `test_remediation_official` |

## Reconciliation of 0006 and 0011

`BLOCKED_TRANSACTION` is the single code for "a transaction is interrupted or another writer holds
the vault". Preflight reports it as a blocker (band 12) when a journal is unreadable or
interrupted; the transaction spine returns it as `blocked` when the vault lock is held. Both are
cleared the same way: `kdx recover` for journals, waiting for (or finding the end of) the other
writer for the lock.
