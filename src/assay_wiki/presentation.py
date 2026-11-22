"""One rendering shape for every assay-wiki command: a JSON envelope or tagged lines.

The envelope is the machine contract; the tagged lines are the human one. Both carry
the same verdict, the same exit band, and the same embedded reasons, so a host and a
person never read about two different answers.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from korodexios_core import CliArgument
from korodexios_core.cli.render import dump_json, print_key_values, write_line, write_status
from korodexios_core.constants import TAG_ERROR, TAG_NOTE, TAG_OK

from .contract.exitbands import band_meaning, band_range_name
from .domain.reasons import Outcome, ReasonDetail, ReasonRegistry, detail_for

_QUIET = ("info", "success")
_HARD = ("error",)


def tag_for(severity: str) -> str:
    """Return the status tag that matches a severity."""
    if severity in _QUIET:
        return TAG_OK
    if severity in _HARD:
        return TAG_ERROR
    return TAG_NOTE


def json_arg() -> tuple[CliArgument, ...]:
    """The machine-readable flag every assay-wiki command answers with."""
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def detail_or_plain(
    registry: ReasonRegistry | None, code: str, paths: tuple[str, ...] = ()
) -> ReasonDetail:
    """Render a code through the registry, or plainly when the registry is not loaded."""
    if registry is not None and registry.has(code):
        return detail_for(registry, code, paths)
    return ReasonDetail(
        code=code,
        severity="error",
        message="the registry does not know this code",
        next_action="Report it: an unregistered code is itself a contract failure.",
    )


def emit(outcome: Outcome, *, as_json: bool) -> int:
    """Render one outcome and return the exit code a host branches on."""
    if as_json:
        dump_json(outcome.as_dict())
        return outcome.exit_code
    print_key_values(
        [
            ("verdict", outcome.verdict),
            ("exit band", f"{outcome.exit_code} ({band_range_name(outcome.exit_code)})"),
            ("meaning", band_meaning(outcome.exit_code)),
        ]
    )
    for detail in outcome.details:
        where = f" [{', '.join(detail.paths)}]" if detail.paths else ""
        write_status(f"{detail.code}: {detail.message}{where}", tag=tag_for(detail.severity))
        if detail.next_action and detail.severity not in _QUIET:
            write_line(f"    next: {detail.next_action}")
    scalars: list[tuple[str, Any]] = [
        (key, value)
        for key, value in outcome.data.items()
        if not isinstance(value, (list, dict, tuple))
    ]
    if scalars:
        print_key_values(scalars)
    for line in render_rows(outcome.data):
        write_line(line)
    return outcome.exit_code


def render_rows(data: Mapping[str, Any]) -> list[str]:
    """Render the structured part of an outcome as indented lines.

    A list of records becomes one line per record with its scalar fields, so the
    human answer names the same facts the envelope carries: which limit was passed,
    which path is broken, which case awaits a human.
    """
    lines: list[str] = []
    for key, value in data.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            continue
        if isinstance(value, Mapping):
            parts = [
                f"{name}={item}"
                for name, item in value.items()
                if not isinstance(item, (list, dict, tuple))
            ]
            if parts:
                lines.append(f"    {key}: " + " ".join(parts))
            continue
        for item in value:
            if isinstance(item, Mapping):
                parts = [
                    f"{name}={field}"
                    for name, field in item.items()
                    if not isinstance(field, (list, dict, tuple))
                ]
                if parts:
                    lines.append(f"    {key}: " + " ".join(parts))
            elif not isinstance(item, (list, tuple, dict)):
                lines.append(f"    {key}: {item}")
    return lines
