# 0038 — Bundle: carry chosen parts of a vault to another vault

## Purpose

A person who wants to copy something from one vault to another (a documentation corpus, a
folder of notes, an agent's findings) should not have to know which files and which durable
records belong together. `kdx bundle` packs the chosen parts into one zip and unpacks chosen
parts of a zip elsewhere. It is a migration tool for one owner's vaults; foreign knowledge
still enters through capture and Review (spec 0034 keeps `interchange` export-only).

## What a bundle holds

- `manifest.json`: the format, the kit stamps, every file and record with its SHA-256 and size,
  and the items (each item names its files and records, so a part can be unpacked alone).
- `files/<raw|wiki>/...`: the vault files, byte for byte.
- `ledger/<kind>/<id>.json`: the durable records the files rest on: source records for the
  captured raw files, the corpus registration and its refresh records, the attestations that
  name the packed notes, and the receipts those attestations cite. A corpus registration saved in
  chunks (spec 0040) travels whole, as one record; the receiving vault saves it chunked again and
  compares it by that whole form, so a second unpack still reads as unchanged.

Items are `corpus:NAME` (the corpus's `wiki/corpora/NAME` and `raw/corpora/NAME` files and its
records) and `path:wiki/FOLDER` or `path:raw/FOLDER`. `bundle list` shows what exists.

## Sharing with someone else

`pack --share --author NAME` makes a bundle of the second kind. It carries notes only (below
`wiki/`), with the trust block taken out of every note and no source, attestation or receipt of
this vault, so no tier and no judgement is shared: what you trusted stays yours. Items are
the same plus `tag:NAME`, every note whose tags, category, categories, keywords or aliases name
it, and `root:wiki`, the loose files at the top of a layer. The receiver chooses what the notes
are to them (`unpack --trust`):

- `review` (the default): the notes are copied to `raw/shared/<author>/...` and are new
  material for the ordinary gate and Review, like anything else that enters from outside;
- `bronze`: kept in `wiki/shared/<author>/...` as not yet reviewed;
- `silver`: kept there as trusted by the named human who unpacks. Each note is written through
  the transaction spine with a receipt, origin `external`, bound to its own bytes.

Gold is never an option: only an attestation made in the receiver's own vault makes Gold. A copy
bundle takes no `--trust` (it carries its own attestations and is for your own vaults).

## Rules

1. Packing reads the vault and writes one new `.zip` outside it; it never overwrites a file and
   never touches the vault. The same selection packs to the same bytes (fixed member dates).
2. Unpacking is a plan first (`new`, `already here`, `clash`, with a plan id derived from the
   bundle, the choice and the state of this vault) and an apply second.
3. Apply needs the plan id (a changed vault or choice makes it stale), a named actor of kind
   `human`, and no clash unless `--skip-clashes`. It checks every hash and every record's schema
   before it writes anything, writes only what is new, and records the apply in
   `data/bundles/bd-<16>.json`. It never overwrites, never deletes, never decides a case.
4. A note arrives Gold only because its attestation record arrived with it and still matches its
   bytes: the trust layer decides that when it reads the note, as it does for any note.
5. The manifest guards against damage, not forgery. A bundle is trusted as far as its origin.
6. Paths in a bundle are checked as hostile: only below `raw/` and `wiki/`, never absolute,
   never `..`, never hidden, never a backslash; record names must match their id pattern.
7. Re-running an apply is harmless: what is already there is `same` and skipped.

## Reason codes

| Code | Severity | Meaning |
| --- | --- | --- |
| BNDL_LISTED | success | the parts of this vault that can be packed were listed |
| BNDL_PACKED | success | the chosen parts were written to one bundle file |
| BNDL_CONTENTS | success | the bundle's contents were listed |
| BNDL_PLANNED | info | an unpack was planned; nothing was written |
| BNDL_APPLIED | success | the new files and records were added to this vault |
| BNDL_NOTHING_NEW | info | everything chosen is already here, identical |
| BNDL_EMPTY | warning | there is nothing to pack for that choice |
| BNDL_ITEM_UNKNOWN | error | that is not an item of this vault or bundle |
| BNDL_DESTINATION_INVALID | error | the bundle file cannot be written there |
| BNDL_BUNDLE_INVALID | error | that file is not a usable bundle |
| BNDL_VERIFY_FAILED | error | a member of the bundle does not match its recorded hash |
| BNDL_CONFLICT | review | some files here already exist with other content; nothing was overwritten |
| BNDL_HUMAN_REQUIRED | error | only a named human may unpack a bundle |
| BNDL_PLAN_UNKNOWN | error | that plan id does not match what unpacking would do now |
| BNDL_LIMIT_EXCEEDED | error | the bundle is larger than the contract allows |
| BNDL_RECORD_INVALID | error | a record in the bundle does not answer to the pinned schema |
| BNDL_AUTHOR_INVALID | error | a shared bundle needs an author name |
| BNDL_TRUST_UNKNOWN | error | that trust choice does not apply to this bundle |

## Exit bands

`0` listed, packed, contents, planned, applied; `10` nothing new or nothing to pack; `20`
refused; `30` held by a clash; `40` the plan id no longer matches.
