"""Classification tags a note carries, read from its front matter.

The access model protects notes by tag (``no-ai-revision``, ``attested-corpus``,
``human-synthesis``). It only works if the tags of the note being changed are read from
the note and handed to ``access.evaluate``; this module is that reading, kept pure so
it can be tested without a vault.

Recognised, inside the leading ``---`` front-matter block only:

* ``tags: [a, b]`` or ``tags: a, b`` or a ``tags:`` key followed by ``- a`` lines,
* ``synthesis: human`` (the trust block's marker for human-authored synthesis), which
  counts as the ``human-synthesis`` tag.
"""

from __future__ import annotations

from typing import Final

EMITTED_CODES: Final[tuple[str, ...]] = ()

HUMAN_SYNTHESIS: Final[str] = "human-synthesis"


def front_matter_lines(text: str) -> list[str]:
    """Return the lines between the opening and closing ``---``; empty when there is none."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return lines[1:index]
    return []


def _clean(value: str) -> str:
    return value.split(" #", 1)[0].strip().strip("[]").strip().strip("\"'").strip().lower()


ATTESTED_CORPUS: Final[str] = "attested-corpus"


def note_tags(text: str, *, derived: bool = True) -> tuple[str, ...]:
    """Return the classification tags of a note, in order, without duplicates.

    ``derived`` adds ``attested-corpus`` for a note whose trust block says it is external
    material at Gold. The tag only ever adds protection, so a made-up block gains nothing; the
    trust layer itself reads with ``derived=False`` because it is the one writer allowed to move it.
    """
    found: list[str] = []
    lines = front_matter_lines(text)
    if derived and {"tier: gold", "origin: external"} <= {line.strip() for line in lines}:
        found.append(ATTESTED_CORPUS)
    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if stripped.lower().startswith("tags:") and not raw.startswith((" ", "\t")):
            inline = stripped[len("tags:") :].split(" #", 1)[0].strip()
            if inline:
                found.extend(_clean(part) for part in inline.strip("[]").split(","))
            else:
                while index + 1 < len(lines) and lines[index + 1].strip().startswith("- "):
                    index += 1
                    found.append(_clean(lines[index].strip()[2:]))
        elif stripped.replace(" ", "") == "synthesis:human":
            found.append(HUMAN_SYNTHESIS)
        index += 1
    return tuple(dict.fromkeys(tag for tag in found if tag))
