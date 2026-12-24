# Using it with Obsidian

Open **`wiki/`** (or one folder in it) as the vault, not the repository: `raw/` holds captured
sources that must not be edited and `data/` is the system's state. `wiki/corpora/` can hold
thousands of notes; add it to *Settings → Files & Links → Excluded files* (or open a subfolder) so
the graph stays readable and Obsidian stays fast.

- A note has one front matter. The system's tier label is the `kdx-wiki:` key at the end of it; leave
  it alone. If you edit the body or another property, the tier reads as *stale* and comes back to
  you as a Review case, which is the intended behaviour. Notes labelled by an older version are
  folded with `kdx trust migrate` (preview) and `kdx trust migrate --apply`.
- `#tags` in the text and `aliases` in the properties are understood by search and by link
  resolution (`[[Alias]]` finds the note that declares it).
- Notes over 512 KB are too big for Obsidian. `kdx kb health` reports them with a ready plan, and
  `kdx layout split --scan` lists them. By default (`modules.layout.split_mode: manual`) nothing is
  changed until you confirm: `kdx layout split --path wiki/…/big.md --apply-plan ID --actor YOU`, or all at
  once with `kdx layout split --scan --apply --actor YOU`. Set `split_mode: auto` in `kdx.local.yml` and the
  system splits big notes nobody has vouched for by itself; Silver and Gold notes and official
  documents are never touched without you. Parts link to each other (previous, next, parent index).
- Files the system generates itself (caches, plans, catalog, index) are split automatically and stay
  well under 512 KB.

[Back to the README](../README.md)
