// Deciding: the proposals on the left, everything a decision needs on the right, the answer
// always in sight at the bottom. Every answer runs the same command as a terminal and is told
// plainly afterwards: what happened, and what did not.
import { call, run } from "./client.js";
import { wrong } from "./desk.js";
import { el, icon } from "./dom.js";
import { render } from "./markdown.js";
import { fileNotes } from "./overview.js";
import { bodyOf, by, facts, nothing, time } from "./parts.js";
import { count, known, t } from "./words.js";

const OPEN = ["open", "stale"];
const answered = (decision, state) => decision ? known(`done.${decision.action}`, "done.other") : t(state === "decided" ? "state.decided" : "done.other");

function status(item) {
  if (OPEN.includes(item.state)) return null;
  const good = item.decision?.action === "approve" || item.decision?.action === "modify";
  const bad = item.decision?.action === "reject";
  return el("span.state", { class: good ? "good" : bad ? "bad" : "" }, icon(good ? "check" : bad ? "cross" : "clock"), answered(item.decision, item.state));
}

const FRESH = { current: ["good", "check"], replaced: ["warn", "warn"], withdrawn: ["warn", "warn"] };

const standing = (note) => { const mark = FRESH[note.freshness]; return mark && el("span.state", { class: mark[0] }, icon(mark[1]), t(`fresh.${note.freshness}`)); };
const prose = (note) => el("div.prose", {}, render(bodyOf(note.body, note.title), () => "").nodes);
const newer = (desk, note) => note.freshness === "replaced" && el("p.see", {}, el("a", { href: desk.address("notes", { p: note.see }) }, t("fresh.see")));

function proposed(desk, note) {
  return el("details.proposed", {},
    el("summary", {}, icon("next"),
      el("span.name", {}, el("strong", {}, note.title), note.agent && el("span", {}, by(note.agent))),
      standing(note)),
    newer(desk, note), prose(note));
}

export async function reviewView(desk, values) {
  const tab = values.tab === "done" ? "done" : "";
  const { cases } = await call("/api/v1/desk/cases");
  const listed = cases.filter((item) => OPEN.includes(item.state) !== (tab === "done"));
  if (tab) listed.sort((a, b) => (b.decision?.at ?? b.opened_at).localeCompare(a.decision?.at ?? a.opened_at));
  const keep = { tab };
  const reader = el("section.reader", {});
  const unfiled = tab ? 0 : (await desk.refresh()).unfiled;
  const rows = el("div.rows", {}, unfiled > 0 && el("p.more", {}, count("overview.unfiled", unfiled), desk.mayDecide() && el("button.btn", { onclick: fileNotes(desk) }, t("overview.file"))), listed.length
    ? listed.map((item) => el("a", { href: desk.address("review", { ...keep, id: item.case_id }), "data-id": item.case_id },
      el("strong", {}, item.titles[0]),
      item.titles.length > 1 && el("p", {}, t("act.also", { n: item.titles.length - 1 })),
      el("span.meta", {}, facts(...item.agents.map(by), time(item.decision?.at ?? item.opened_at), status(item)))))
    : el("p.more", {}, t(tab ? "review.nodone" : "review.empty")));
  const choose = (id, key) => el("button", { role: "tab", "aria-selected": String(tab === id), onclick: () => desk.go("review", { tab: id }) }, t(key));
  const root = el("div.panes.two", {}, el("section.list", {}, el("header", {}, el("div.tabs", { role: "tablist" }, choose("", "review.waiting"), choose("done", "review.done"))), rows), reader);

  let mine = 0;
  let keys = {};
  const show = async (asked, notice) => {
    const number = ++mine;
    // on a wide window the first proposal opens by itself: nothing to look for
    const id = asked || (!tab && innerWidth > 860 ? listed[0]?.case_id : "");
    keys = {};
    root.classList.toggle("reading", Boolean(id));
    for (const row of rows.querySelectorAll("a")) if (row.dataset.id === id) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
    if (!id) {
      reader.replaceChildren(listed.length || tab ? nothing("book", t("review.pick")) : nothing("check", t("review.empty"), t("review.empty.more")));
      return;
    }
    try {
      const item = await call(`/api/v1/desk/case?id=${encodeURIComponent(id)}`);
      if (number === mine) reader.replaceChildren(...caseView(item, notice));
    } catch (error) {
      if (number === mine) reader.replaceChildren(wrong(error, () => show(id)));
    }
  };

  function caseView(item, notice) {
    const notes = item.notes;
    const old = notes.filter((note) => note.freshness === "replaced" || note.freshness === "withdrawn").length;
    const waiting = OPEN.includes(item.state);
    const title = notes.length === 1 ? notes[0].title : notes.length ? count("notes", notes.length) : known(`kind.${item.kind}`, "kind.other");
    const page = el("div.page", {}, el("div.sheet.alone", {}, el("article", {},
      el("button.btn.bare.back", { onclick: () => desk.go("review", keep) }, icon("back"), t("act.back")),
      el("header.head", {}, el("h1", {}, title), el("p.facts", {}, facts(...(notes.length === 1 ? [by(notes[0].agent)] : [el("span", {}, known(`kind.${item.kind}`, "kind.other"))]), time(item.opened_at), notes.length === 1 && standing(notes[0])))),
      notice && el("p.alert.warn", { role: "alert" }, icon("warn"), el("span", {}, notice)),
      !waiting && el("div.alert", { class: item.decision?.action === "approve" ? "good" : "" }, icon(item.decision?.action === "reject" ? "cross" : "check"),
        el("div", {}, el("strong", {}, answered(item.decision, item.state)), item.decision && el("span.muted", {}, " ", facts(t("done.by", { who: item.decision.actor }), time(item.decision.at))), item.decision?.note && el("p", {}, `${t("done.reason")}: ${item.decision.note}`))),
      waiting && old > 0 && el("div.alert.warn", {}, icon("warn"), el("div", {}, el("strong", {}, count("review.old", old)), el("br"), t("review.old.more"))),
      waiting && item.robot && !old && el("p.alert", {}, icon("warn"), el("span", {}, t("review.robot"))),
      !notes.length && el("p.prose", {}, item.why, item.target && el("code", {}, item.target)),
      notes.length === 1 ? [newer(desk, notes[0]), prose(notes[0])] : notes.map((note) => proposed(desk, note)))));
    return [page, waiting && decision(item, old)].filter(Boolean);
  }

  function decision(item, old) {
    const bar = el("footer.decide", {});
    const n = item.notes.length;
    const ask = async (action, note = "") => {
      bar.querySelectorAll("button").forEach((button) => { button.disabled = true; });
      const argv = [item.case_id, `--revision=${item.revision}`, `--etag=${item.etag}`];
      if (note) argv.push(`--note=${note}`);
      const done = await run(`review ${action}`, argv).catch((error) => ({ exit: 1, text: error.message }));
      if (done.exit !== 0) { await show(item.case_id, t(done.exit === 40 ? "review.moved" : "review.failed")); return; }
      desk.toast(t({ approve: "review.approved", reject: "review.rejected", defer: "review.deferred" }[action]));
      await desk.refresh().catch(() => {});
      history.replaceState(null, "", desk.address("review", keep));
      await desk.redraw();
    };
    const start = () => {
      keys = {};
      if (!desk.mayDecide()) { bar.replaceChildren(el("div", {}, el("p.say", {}, t("review.role")))); return; }
      if (item.state === "stale") {
        const renew = async (event) => { event.target.disabled = true; await run("review sync", []).catch(() => {}); await desk.refresh().catch(() => {}); history.replaceState(null, "", desk.address("review")); await desk.redraw(); };
        bar.replaceChildren(el("div", {}, el("p.say", {}, t("review.stale")), el("button.btn.go", { onclick: renew }, t("review.renew"))));
        return;
      }
      bar.replaceChildren(el("div", {},
        el("p.say", {}, n ? count("review.what", n) : ""),
        el("button.btn.bare", { onclick: () => ask("defer") }, t("review.later")),
        el("button.btn.no", { onclick: refuse }, icon("cross"), t("review.reject")),
        el("button.btn", { class: old ? "" : "go", onclick: sure }, icon("check"), t("review.approve"))));
      keys = { a: sure, r: refuse };
    };
    const sure = () => {
      keys = { Escape: start };
      const yes = el("button.btn.go", { onclick: () => ask("approve") }, t("review.yes"));
      bar.replaceChildren(el("div", { onkeydown: (event) => event.key === "Escape" && start() }, el("p.say", {}, el("strong", {}, t("review.sure")), " ", n ? count("review.what", n) : ""), el("button.btn.bare", { onclick: start }, t("review.no")), yes));
      yes.focus();
    };
    const refuse = () => {
      keys = {};
      const why = el("textarea", { id: "why", required: true, maxlength: 2000 });
      if (old) why.value = t("review.why.old");
      const send = (event) => { event.preventDefault(); if (why.value.trim()) ask("reject", why.value.trim()); else why.focus(); };
      bar.replaceChildren(el("form", { onsubmit: send, onkeydown: (event) => event.key === "Escape" && start() }, el("label", { for: "why" }, t("review.why")), why, el("span.say", {}), el("button.btn.bare", { type: "button", onclick: start }, t("review.no")), el("button.btn.no", {}, t("review.send"))));
      why.focus();
    };
    start();
    return bar;
  }

  show(values.id);
  return {
    node: root,
    key: (event) => { if (keys[event.key]) { event.preventDefault(); keys[event.key](); } },
    update(next) { if ((next.tab === "done" ? "done" : "") !== tab) return false; show(next.id); return true; },
  };
}
