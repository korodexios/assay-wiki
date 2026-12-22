// The first thing a person sees: does anything need me, what is new, where is the rest.
import { call, run } from "./client.js";
import { el, icon } from "./dom.js";
import { face, folderName, plain, time } from "./parts.js";
import { slug } from "./markdown.js";
import { count, t, WORDS } from "./words.js";

const RECENT = 7;
const said = (problem) => WORDS.en[`problem.${slug(problem)}`] ? t(`problem.${slug(problem)}`) : problem;

// moves the notes agents handed in into Review, the way `kdx proposals robot` does
export function fileNotes(desk) {
  return async (event) => {
    event.target.disabled = true;
    const done = await run("proposals robot", []).catch((error) => ({ exit: 1, text: error.message }));
    if (done.exit !== 0) desk.toast(t("review.failed"), false);
    if (location.hash.startsWith("#/review")) desk.redraw(); else desk.go("review");
  };
}

// what the notes themselves need; counting it reads every note, so it comes after the page
async function problems(place) {
  const { data } = await call("/api/v1/kb/health").catch(() => ({ data: {} }));
  const items = (data.items ?? []).filter((item) => item.where !== "review");
  place.hidden = !items.length;
  place.append(el("header", {}, el("h2", {}, t("overview.problems"))),
    el("ul.plain.look", {}, items.map((item) => el("li", {}, `${said(item.problem)} (${item.count})`,
      el("details", {}, el("summary", {}, t("problem.how")), el("code", {}, item.do))))));
}

export async function overviewView(desk) {
  const [facts, { notes }] = await Promise.all([desk.refresh(), call("/api/v1/desk/notes")]);
  const waiting = facts.waiting + facts.outdated;
  const tally = (href, mark, name, n) => el("li", {}, el("a", { href }, mark, el("span", {}, name), el("span", {}, count("notes", n))));
  const look = el("section.part", { hidden: true });
  const docs = facts.folders.filter((folder) => folder.path.startsWith("wiki/corpora"));
  return {
    node: el("div.overview", {},
      waiting
        ? el("section.call.busy", {}, icon("clock"), el("div", {}, el("h1", {}, count("overview.waiting", waiting)), el("p", {}, t("overview.waiting.more"))), el("a.btn.go", { href: "#/review" }, t("overview.open")))
        : facts.unfiled
          ? el("section.call.busy", {}, icon("clock"), el("div", {}, el("h1", {}, count("overview.unfiled", facts.unfiled))), desk.mayDecide() && el("button.btn.go", { onclick: fileNotes(desk) }, t("overview.file")))
          : el("section.call", {}, icon("check"), el("div", {}, el("h1", {}, t("overview.calm")), el("p", {}, t("overview.calm.more")))),
      el("section.part", {},
        el("header", {}, el("h2", {}, t("overview.recent")), el("a", { href: "#/notes" }, t("overview.all"))),
        notes.length
          ? el("ul.plain.recent", {}, notes.slice(0, RECENT).map((note) => el("li", {},
            el("a", { href: desk.address("notes", { p: note.path }) }, face(note.agent), el("strong", {}, note.title), time(note.changed), el("p", {}, plain(note.summary))))))
          : el("p.muted", {}, t("notes.empty"))),
      el("div.side", {},
        facts.agents.length > 0 && el("section.part", {}, el("header", {}, el("h2", {}, t("overview.agents"))),
          el("ul.plain.tally", {}, facts.agents.map((agent) => tally(desk.address("notes", { in: `agent:${agent.name}` }), face(agent.name, true), agent.name, agent.notes)))),
        docs.length > 0 && el("section.part", {}, el("header", {}, el("h2", {}, t("overview.docs"))),
          el("ul.plain.tally", {}, docs.map((folder) => tally(desk.address("notes", { in: folder.path }), icon("book"), folderName(folder.path), folder.notes)))),
        look)),
    ready: () => problems(look),
  };
}
