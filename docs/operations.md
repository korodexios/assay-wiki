# Running and maintaining a vault

## Moving the vault, adding to it, and knowing when something is wrong

**Moving it.** The vault is a folder: `raw/`, `review/`, `wiki/` and `data/` (the ledger,
receipts, cases and attestations). Copy that folder to another machine (Windows to Linux, a
server, a USB stick) and it works as it is. Nothing in it depends on the drive letter or the
path it sat at: records name files by vault-relative, forward-slash paths; a corpus is
identified by its name, not by where its source folder was; and the system writes LF-only text,
so a copy keeps every hash, and every document stays Gold. `var/` is disposable (logs, locks,
staging) and `data/projections/` and `data/activity/` are derived (`kdx index rebuild`), so
you may leave all three behind. There is no index file or database to carry: search builds its
index from the notes in memory, and the first query of a process pays for that (a few seconds
at several thousand notes), later queries on a running daemon do not. Only two things are
machine-specific: the control-plane token (`kdx.local.yml`) and a corpus's `source_root`, which
is recorded for information and replaced by the next refresh.

**Adding to it.** Nothing is re-done. A new or changed file under `raw/` is picked up by the
gate (`kdx preflight`, exit `11`); an unchanged vault does nothing and writes nothing. For
official documentation, `kdx corpus refresh SOURCE --corpus NAME` compares every file with what
is held and plans only the new, changed and removed ones; unchanged pages are not captured
again. Search sees a note the moment its file is there.

**When something is wrong.** The system never repairs documents by itself and never hides a
problem; it holds the case for a person. `kdx kb health` (or `GET /api/v1/kb/health`) is the one
place to ask: it lists documentation that changed upstream and is not yet vouched for, broken
links, unreadable or empty notes, sources edited after capture, damaged records and decisions
waiting in Review, each with where it is and the command that starts the fix. It exits `0`
when nothing waits and `30` when something does, so a host scheduler can alert on it.
`kdx doctor` reports parts of this from the chassis side, and an import or refresh that
cannot be accepted is held with a named reason (`CORPUS_LINK_BROKEN`, `CORPUS_CONTENT_LOST`,
...) instead of being half-applied.

## Carrying parts of a vault: `kdx bundle`

Copying the whole folder works, but to move only some of it (one documentation corpus, a folder
of notes, an agent's findings) you should not have to know which files and which durable records
belong together. `kdx bundle` does that, and you choose both what goes in and what comes out.

```bash
kdx bundle list                                   # what can be packed: corpus:NAME, path:wiki/FOLDER ...
kdx bundle pack ../carry.zip --item corpus:opnsense corpus:hermes-agent path:wiki/topics
kdx bundle contents ../carry.zip --verify         # what is inside; every hash checked

# on the other machine, in its vault:
kdx bundle unpack carry.zip                       # the plan: new / already here / clash, and a plan id
kdx bundle unpack carry.zip --only corpus:opnsense --apply PLAN_ID --actor alex --actor-kind human
```

A bundle holds the files byte for byte and the durable records they rest on (source records,
the corpus registration, the attestations that name the notes, their receipts), so documentation
arrives Gold only because its attestation arrived with it and still matches the bytes. Unpacking
is a plan first; the apply needs that plan id and a named human, checks every hash and every
record's schema before it writes a byte, and only ever adds: a file that exists with other
content is a clash and holds the whole apply (`--skip-clashes` adds just the rest), nothing is
overwritten or deleted, and re-running it changes nothing. The same selection always packs to the
same bytes. A bundle is trusted as far as its origin; the hashes guard against damage, not
against a forger. Foreign knowledge that is not yours still goes through capture and Review.
**Your whole vault** is just a folder: copy `raw/ review/ wiki/ data/` (a zip, `rsync`, a USB
stick) and it works as it is, which is the simplest backup and keeps every review case too.
`kdx bundle pack OUT.zip --everything` is the selective cousin: every note, document and
folder with the records they rest on, but not the open review cases or the journal.

**Sharing with someone else** is a different bundle, because your judgement is not theirs:

```bash
kdx bundle list                                    # also tag:NAME for each tag/category, root:wiki
kdx bundle pack ../for-ana.zip --share --author alex --item tag:network path:wiki/topics
# Ana, in her vault:
kdx bundle unpack for-ana.zip                      # plan; the notes would go to raw/shared/alex/ for Review
kdx bundle unpack for-ana.zip --trust silver --apply PLAN_ID --actor ana --actor-kind human
```

A share carries notes only, with their trust block taken out and none of your sources,
attestations or receipts, so no tier and no judgement leaves with it. The receiver decides what
the notes are to them: `review` (the default) copies them to `raw/shared/<author>/` as new
material for the ordinary gate and Review; `bronze` keeps them in `wiki/shared/<author>/` marked
not yet reviewed; `silver` keeps them there as trusted by the named human who unpacks (each note
written through the transaction spine with a receipt, origin `external`). Gold is never an
option: only an attestation made in the receiver's own vault makes Gold. `tag:NAME` picks every
note whose tags, category, categories, keywords or aliases name it.
Rules and codes: `specs/0038_bundle.md`.

## Official documentation: keep it current and find it first

Documentation a human declares official is mirrored into `wiki/corpora/<name>/` as gold
(`kdx corpus apply PLAN --official --actor NAME --actor-kind human`), read-only for machines, and
it **ranks first** in `kdx kb find` (and `--docs` / `--corpus NAME` search only it; `kdx kb docs`
lists what is held, its adapter version, how many notes are gold and how many are stale).

The kit makes no network call, so the operator declares a command that produces the current files
(for example your own script that downloads a site and converts it to Markdown) in
`kdx.local.yml`:

```yaml
modules:
  corpus:
    sources:
      chassis-docs:
        check:  ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--check"]
        fetch:  ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--out", "{dest}"]
        commit: ["python", "tools/docs_fetch.py", "--manifest", "docs.json", "--commit"]
```

`kdx corpus sync chassis-docs --apply` (or `--all`) asks `check` first (cheap: ETag, Last-Modified,
length; exit 10 means upstream is unchanged and nothing is downloaded), runs `fetch` into a
staging folder under `var/`, and puts the result through the ordinary refresh: classification, the
declared adapter, validation, and a classified diff. Only files whose content changed are captured
(superseding the old capture); unchanged and formatting-only files are left alone, and a content
change re-opens Review for the notes that cite it. Syncing never attests: an official corpus whose
sources moved reads **stale** until a human applies the plan with `--official` again, so gold never
describes bytes nobody saw. `tools/docs_fetch.py` is a working stdlib fetcher (manifest of pages,
HTML to Markdown without timestamps, state remembered only after the corpus took the version); a
script of your own works the same way. Run `kdx corpus sync --all --apply` from cron, a service
or the automation layer.

## Platforms and running as a server

assay-wiki runs unchanged on Windows, Linux and macOS (Python 3.11+, stdlib plus the chassis).
Everything platform-specific lives in the chassis: atomic LF-only writes (`korodexios_core.fsio`),
safe record ids that are also valid on Windows (`paths.id_path`), OS-level advisory locks that a
crashed process releases at once, and path handling through `pathlib` only. CI runs on all three.

```bash
uv sync --extra dev
uv run kdx run                 # the daemon: scheduler, control plane on 127.0.0.1, instance lock
uv run kdx service install     # start at logon/boot: Task Scheduler, systemd user unit, or launchd
uv run kdx service status
```

For an unattended server set `core.ipc.host`/`port` in `kdx.local.yml` (never in `kdx.yml`),
give every agent its own user and token (`kdx users add NAME --role contributor`), keep the vault on a local disk, and drive it from a host scheduler with
`kdx run --once` and the exit bands (`10` nothing to do, `11` work required, `12` blocked,
`30`/`31` waiting on a human). Review decisions stay with a person on every platform.

## The console in the browser: `kdx ui --shell`

```bash
uv run kdx ui --shell                 # opens /ui/shell.html on the running daemon
uv run kdx ui --shell --no-browser    # prints a sign-in link instead; it works once, within 60 s
uv run kdx users passwd NAME          # give a person a password: they sign in with name and password
```

People sign in with their name and a password (korodexios-core 0.11); an admin sets it once with
`kdx users passwd NAME` or on Settings → Users, and each person changes their own in Settings.
Tokens stay for agents. Upgrading to core 0.11 signs everyone out once.

The console is the korodexios-core shell over the control plane (spec 0045): Notes, Review,
Trust and AI agents, plus Commands, Activity, System, Settings and Help. Every action is a
`kdx` command with the same envelope as the CLI.

**Answering Review without a terminal** (spec 0048). Bubbles on the Review icon and on its two
side-list entries, and two Home cards, say what waits: cases for your decision (orange; red when
a case is out of date) and agent notes not yet filed. Review lists each
case in words (what, the proposed text, who sent it, its status) with three buttons: **Approve**
writes the notes into the wiki at once (`kdx review approve`), **Reject** opens a small form under
the list where you write why, then writes nothing (`kdx review reject --note`), **Later** puts it off. The buttons carry
the case's revision and ETag themselves; a row that changed meanwhile is refused, never applied.
**Details** shows every proposed note in full; the record with its hashes is folded under
Technical details. **Tidy up** files the waiting agent notes for Review (`kdx proposals robot`)
and refreshes the list (`kdx review sync`): after an upgrade an open case reads "out of date",
and Refresh opens it again as a new case you can answer.

The panels speak Slovak when the browser or your Settings choose it
(`src/assay_wiki/locales/sk/assay-wiki.po`); a text with no translation stays English.

[Back to the README](../README.md)
