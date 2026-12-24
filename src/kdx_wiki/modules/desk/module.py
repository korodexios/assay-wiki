"""desk: the screens people use (spec 0049).

The console of the chassis draws them: an overview, readers for Review and the notes, the wiki as
pages, one search. This module answers what they show, in the reader's language, and only reads;
an answer to a case runs the command a terminal runs (``kdx review approve|reject|defer``).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from kdx_core import IpcRequest, IpcRoute, Module
from kdx_core.kernel.ui_reader import MAX_ITEMS, items_payload
from kdx_core.kernel.ui_search import find_in

from kdx_wiki.domain.cases import Case
from kdx_wiki.domain.layout import LAYER_RAW
from kdx_wiki.domain.services import module_instance, reason_registry, vault_layout
from kdx_wiki.modules.review import console
from kdx_wiki.presentation import detail_or_plain
from kdx_wiki.texts import words_for

from . import screens, views

MAX_SUBMISSION_HEAD = 4096
"""Bytes of a submission read to find where it came from; its header is a few lines."""
FOUND = 20
"""Results of one search from the notebooks, and as many from the wiki."""


class DeskModule(Module):
    """Answers what the screens of the desk show."""

    name = "desk"
    description = "What people read and answer: overview, Review, notes, library and search."
    version = "0.10.0"

    def ipc_routes(self) -> tuple[IpcRoute, ...]:
        """What the screens read, for any signed-in reader; nothing here changes anything."""
        routes = (
            ("overview", self._route_overview, "what waits for a person, what the wiki holds"),
            ("review", self._route_review, "the cases that wait, each with what its buttons need"),
            ("answered", self._route_answered, "the cases a person answered, newest answer first"),
            ("case", self._route_case, "one case with every proposed note whole: ?id="),
            ("notes", self._route_notes, "the agents' notes, newest first"),
            ("library", self._route_library, "every note of the wiki under its folder"),
            ("page", self._route_page, "one note whole, or what a folder holds: ?id="),
            ("find", self._route_find, "search in the notebooks and the wiki at once: ?q="),
            ("problems", self._route_problems, "what the notes themselves need, in words"),
            ("usage", self._route_usage, "what was asked and read, and what found nothing"),
        )
        return tuple(
            IpcRoute(
                path=f"/api/v1/desk/{name}",
                handler=handler,
                module=self.name,
                summary=text,
                role="operator" if name == "usage" else "",
            )
            for name, handler, text in routes
        )

    # ------------------------------------------------------------------ Review

    def _cases(self, *, waiting: bool) -> list[dict[str, Any]]:
        """The cases that wait, or those that are answered, as the screens describe them."""
        review = module_instance(self._context, "review")
        if review is None:
            return []
        shown = review.shown_states()
        wanted = [
            case
            for case in console.by_attention(review.cases())
            if shown[case.case_id] != "replaced"  # the newer case of the same proposal is listed
            and (shown[case.case_id] in console.NEEDS_A_PERSON) is waiting
        ]
        if not wanted:
            return []
        proposals, decisions, shelf = review.proposals(), review.decisions(), self._shelf()
        return [
            self._describe(case, shown[case.case_id], proposals, decisions, shelf)
            for case in wanted
        ]

    def _describe(
        self, case: Case, state: str, proposals: Any, decisions: Any, shelf: views.Shelf
    ) -> dict[str, Any]:
        proposal = proposals.get(case.base.proposal_id)
        why = ""
        if case.reason_code:
            why = detail_or_plain(reason_registry(self._context), case.reason_code).message
        return {
            "case_id": case.case_id,
            "kind": case.kind,
            "state": state,
            "revision": case.revision,
            "etag": case.etag,
            "opened_at": case.opened_at,
            "target": case.target,
            "why": why,
            "robot": getattr(proposal, "invoker", "") == "robot",
            "agents": views.authors(proposal),
            "notes": views.proposed_notes(proposal, shelf, self._head, console.note_title),
            "decision": views.last_decision(case, decisions),
        }

    def _unfiled(self) -> list[dict[str, str]]:
        review = module_instance(self._context, "review")
        return review.waiting_submissions() if review is not None else []

    def _route_review(self, request: IpcRequest) -> Any:
        say = words_for(self._context, request)
        rows = [screens.waiting_row(case, say) for case in self._cases(waiting=True)]
        if unfiled := self._unfiled():
            rows.insert(0, screens.unfiled_row(len(unfiled), say))
        return 200, items_payload(rows[:MAX_ITEMS])

    def _route_answered(self, request: IpcRequest) -> Any:
        say = words_for(self._context, request)
        rows = [screens.answered_row(case, say) for case in self._cases(waiting=False)]
        rows.sort(key=lambda row: str(row["at"]), reverse=True)
        return 200, items_payload(rows[:MAX_ITEMS])

    def _route_case(self, request: IpcRequest) -> Any:
        say, wanted = words_for(self._context, request), str(request.argument("id", ""))
        if wanted == screens.UNFILED:
            return 200, screens.unfiled_text(self._unfiled(), say)
        review = module_instance(self._context, "review")
        case = review.case(wanted) if review is not None else None
        if review is None or case is None:
            return 404, {"error": say.translate("This is no longer here.")}
        shelf = self._shelf()
        state = review.shown_states().get(case.case_id, case.state)
        about = self._describe(case, state, review.proposals(), review.decisions(), shelf)
        newer = {str(row["path"]): str(row["title"]) for row in shelf.rows}
        return 200, screens.case_text(about, newer, say)

    # ------------------------------------------------------------------ notes

    def _shelf(self) -> views.Shelf:
        retrieval = module_instance(self._context, "retrieval")
        return views.Shelf(tuple(retrieval.shelf()) if retrieval is not None else ())

    def _route_notes(self, request: IpcRequest) -> Any:
        return 200, screens.notes_list(self._shelf().rows)

    def _library(self) -> list[dict[str, Any]]:
        retrieval = module_instance(self._context, "retrieval")
        return retrieval.library() if retrieval is not None else []

    def _route_library(self, request: IpcRequest) -> Any:
        return 200, screens.library(self._library(), words_for(self._context, request))

    def _route_page(self, request: IpcRequest) -> Any:
        say, key = words_for(self._context, request), str(request.argument("id", ""))
        retrieval = module_instance(self._context, "retrieval")
        if retrieval is not None and key:
            path = key
            if "/" not in key:  # the short id of a very long path
                known = [str(row["path"]) for row in (*self._shelf().rows, *self._library())]
                path = screens.path_of(key, known)
            note = retrieval.whole(path)
            if note is not None:
                return 200, screens.note_text(note, views.agent_of(path), say)
            folder = screens.folder_text(path, self._library(), say)
            if folder is not None:
                return 200, folder
        return 404, {"error": say.translate("This is no longer here.")}

    def _route_find(self, request: IpcRequest) -> Any:
        say, question = words_for(self._context, request), str(request.argument("q", "") or "")
        retrieval = module_instance(self._context, "retrieval")
        hits: list[Any] = []
        if retrieval is not None and question.strip():
            for notebook in ("only", "off"):  # what the agents know first, then the wiki
                answer = retrieval.find(question, limit=FOUND, notebook=notebook)
                hits += answer.data.get("results", [])
            # half a word while a person still writes: the index knows whole words, a title does not
            titles = [
                {"id": row["path"], "title": screens.line(row["title"]) or row["path"], "text": ""}
                for row in (*self._shelf().rows, *self._library())
            ]
            hits += [
                {"path": row["id"], "title": row["title"]}
                for row in find_in(question, titles, limit=FOUND)["items"]
            ]
        return 200, screens.results(hits, views.agent_of, say)

    def _route_problems(self, request: IpcRequest) -> Any:
        retrieval = module_instance(self._context, "retrieval")
        items = retrieval.problems().data.get("items", []) if retrieval is not None else []
        return 200, screens.problems(items, words_for(self._context, request))

    def _route_usage(self, request: IpcRequest) -> Any:
        retrieval = module_instance(self._context, "retrieval")
        told = dict(retrieval.usage().data) if retrieval is not None else {}
        return 200, screens.usage(told, words_for(self._context, request))

    def _route_overview(self, request: IpcRequest) -> Any:
        say = words_for(self._context, request)
        retrieval = module_instance(self._context, "retrieval")
        review = module_instance(self._context, "review")
        shown = list(review.shown_states().values()) if review is not None else []
        answered = [case for case in self._cases(waiting=False) if case["decision"]]
        return 200, screens.front(
            waiting=shown.count("open"),
            outdated=shown.count("stale"),
            unfiled=len(self._unfiled()),
            notes=self._shelf().rows,
            folders=retrieval.shelves() if retrieval is not None else [],
            tiers=Counter(str(row["tier"]) for row in self._library()),
            answers=[
                (
                    screens.case_title(
                        [note["title"] for note in case["notes"]], case["kind"], case["target"], say
                    ),
                    case["decision"],
                )
                for case in answered
            ],
            say=say,
        )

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
