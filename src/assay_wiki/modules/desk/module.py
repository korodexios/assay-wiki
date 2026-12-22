"""desk: the page people use (spec 0049).

It serves the static page at ``/app/`` and three read-only views made for it. Everything the
page changes goes through the same commands a terminal runs (``kdx review approve|reject|defer``,
``kdx proposals robot``, ``kdx review sync``); this module decides and writes nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kdx_core import IpcRequest, IpcRoute, Module
from kdx_core.kernel.ipc import IpcStaticMount

from assay_wiki.domain.layout import LAYER_RAW
from assay_wiki.domain.services import module_instance, reason_registry, vault_layout
from assay_wiki.modules.review import console
from assay_wiki.presentation import detail_or_plain

from . import views

WEB = Path(__file__).resolve().parent / "web"
MAX_SUBMISSION_HEAD = 4096
"""Bytes of a submission read to find where it came from; its header is a few lines."""


class DeskModule(Module):
    """Serves the page and answers what it shows."""

    name = "desk"
    description = "The page people use: overview, notes and Review."
    version = "0.7.0"

    def static_dirs(self) -> tuple[IpcStaticMount, ...]:
        """Mount the page. Its files hold no secret, so they need no token; every answer does."""
        return (IpcStaticMount(route_prefix="/app", directory=WEB, embeddable=True),)

    def ipc_routes(self) -> tuple[IpcRoute, ...]:
        """The views of the page, for any signed-in reader."""
        return (
            IpcRoute(
                path="/api/v1/desk/overview",
                handler=self._route_overview,
                module=self.name,
                summary="what waits for a person and how much the wiki holds, by agent",
            ),
            IpcRoute(
                path="/api/v1/desk/notes",
                handler=self._route_notes,
                module=self.name,
                summary="the agents' notes, newest first: title, first words, agent, time",
            ),
            IpcRoute(
                path="/api/v1/desk/cases",
                handler=self._route_cases,
                module=self.name,
                summary="Review as the page lists it: titles, agents, state and the answer given",
            ),
            IpcRoute(
                path="/api/v1/desk/case",
                handler=self._route_case,
                module=self.name,
                summary="one case with every proposed note whole and whether it still stands: ?id=",
            ),
        )

    # ------------------------------------------------------------------ views

    def _shelf(self) -> views.Shelf:
        retrieval = module_instance(self._context, "retrieval")
        return views.Shelf(tuple(retrieval.shelf()) if retrieval is not None else ())

    def _route_overview(self, request: IpcRequest) -> Any:
        rows = self._shelf().rows
        retrieval = module_instance(self._context, "retrieval")
        review = module_instance(self._context, "review")
        shown = review.shown_states() if review is not None else {}
        return 200, {
            "waiting": sum(1 for state in shown.values() if state == "open"),
            "outdated": sum(1 for state in shown.values() if state == "stale"),
            "unfiled": len(review.waiting_submissions()) if review is not None else 0,
            "notes": len(rows),
            "agents": views.agents(rows),
            "folders": retrieval.shelves() if retrieval is not None else [],
        }

    def _route_notes(self, request: IpcRequest) -> Any:
        rows = sorted(self._shelf().rows, key=lambda row: (-row["changed"], row["path"]))
        return 200, {"notes": rows, "count": len(rows)}

    def _route_cases(self, request: IpcRequest) -> Any:
        review = module_instance(self._context, "review")
        if review is None:
            return 503, {"error": "review is not running"}
        cases, proposals = console.by_attention(review.cases()), review.proposals()
        shown, decisions = review.shown_states(), review.decisions()
        rows = []
        for case in cases:
            state = shown[case.case_id]
            if state == "replaced":
                continue  # the newer case of the same proposal is in the list
            proposal = proposals.get(case.base.proposal_id)
            rows.append(
                {
                    "case_id": case.case_id,
                    "kind": case.kind,
                    "state": state,
                    "titles": console.titles(proposal) or [case.target],
                    "agents": views.authors(proposal),
                    "opened_at": case.opened_at,
                    "decision": views.last_decision(case, decisions),
                }
            )
        return 200, {"cases": rows, "count": len(rows)}

    def _route_case(self, request: IpcRequest) -> Any:
        review = module_instance(self._context, "review")
        case = review.case(str(request.argument("id", ""))) if review is not None else None
        if review is None or case is None:
            return 404, {"error": "no such case"}
        proposal = review.proposals().get(case.base.proposal_id)
        why = ""
        if case.reason_code:
            why = detail_or_plain(reason_registry(self._context), case.reason_code).message
        return 200, {
            "case_id": case.case_id,
            "kind": case.kind,
            "state": review.shown_states().get(case.case_id, case.state),
            "revision": case.revision,
            "etag": case.etag,
            "opened_at": case.opened_at,
            "target": case.target,
            "why": why,
            "robot": getattr(proposal, "invoker", "") == "robot",
            "notes": views.proposed_notes(proposal, self._shelf(), self._head, console.note_title),
            "decision": views.last_decision(case, review.decisions()),
        }

    def _head(self, locator: str) -> str:
        """The first lines of a submission the capture layer holds; '' when it is gone."""
        layout = vault_layout(self._context)
        if layout is None or ".." in Path(locator).parts:
            return ""
        try:
            with (layout.layer_path(LAYER_RAW) / locator).open("rb") as file:
                return file.read(MAX_SUBMISSION_HEAD).decode("utf-8", "replace")
        except OSError:
            return ""


MODULE = DeskModule()
