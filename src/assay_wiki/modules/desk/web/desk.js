// The page: a top bar and one of three views. The address (#/notes?in=...&p=...) is the whole
// state, so Back, a reload and a copied link work.
import { begin, call, framed, signIn, signOut, whoami, Refused } from "./client.js";
import { el, icon } from "./dom.js";
import { notesView, searchView } from "./notes.js";
import { overviewView } from "./overview.js";
import { reviewView } from "./review.js";
import { count, speak, t } from "./words.js";

const REFRESH_MS = 30000;
const app = document.querySelector("#app");
const main = el("main.main", { id: "main" });
const VIEWS = { "": overviewView, notes: notesView, search: searchView, review: reviewView };
let shown = null;
let turn = 0;

export const desk = {
  me: {}, overview: null,
  go(view, values = {}) { location.hash = address(view, values); },
  mayDecide() { return desk.me.role === "operator" || desk.me.role === "admin"; },
  toast(text, good = true) {
    document.querySelector(".toast")?.remove();
    const note = el("div.toast", { role: "status" }, icon(good ? "check" : "warn"), text);
    document.body.append(note);
    setTimeout(() => note.remove(), 6000);
  },
  async refresh() {
    desk.overview = await call("/api/v1/desk/overview");
    const waiting = desk.overview.waiting + desk.overview.outdated;
    const badge = document.querySelector("#waiting");
    if (badge) { badge.textContent = waiting || ""; badge.hidden = !waiting; badge.title = waiting ? count("overview.waiting", waiting) : ""; }
    return desk.overview;
  },
  address,
};

export function address(view, values = {}) {
  const query = new URLSearchParams(Object.entries(values).filter(([, value]) => value)).toString();
  return `#/${view}${query ? `?${query}` : ""}`;
}

function where() {
  const [view, query = ""] = location.hash.replace(/^#\/?/, "").split("?");
  return { view: VIEWS[view] ? view : "", values: Object.fromEntries(new URLSearchParams(query)) };
}

export function wrong(error, again) {
  const why = error instanceof Refused
    ? (error.status === 0 ? t("error.offline") : error.status === 403 ? t("error.role") : t("error.other", { why: error.message }))
    : t("error.other", { why: String(error?.message ?? error) });
  return el("div.nothing", { role: "alert" }, icon("warn"), el("h2", {}, why), again && el("button.btn", { onclick: again }, t("error.retry")));
}

async function draw() {
  const { view, values } = where();
  document.querySelectorAll(".top nav a").forEach((link) => {
    const here = link.dataset.view === (view === "search" ? "notes" : view);
    if (here) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
  const field = document.querySelector("#search");
  if (document.activeElement !== field) field.value = view === "search" ? values.q ?? "" : "";
  if (shown?.update && shown.view === view && shown.update(values)) return;
  const mine = ++turn;
  if (shown?.view !== view) main.replaceChildren(el("p.starting", { role: "status" }, t("loading")));
  try {
    const next = await VIEWS[view](desk, values);
    if (mine !== turn) return; // the reader has moved on meanwhile
    shown = { view, ...next };
    main.replaceChildren(next.node);
    main.scrollTop = 0;
    next.ready?.();
  } catch (error) {
    if (mine !== turn) return;
    if (error instanceof Refused && error.status === 401) { gate(); return; }
    shown = null;
    main.replaceChildren(wrong(error, draw));
  }
}
desk.redraw = () => { shown = null; return draw(); };

function frame() {
  const tab = (view, key, extra) => el("a", { href: `#/${view}`, "data-view": view }, t(key), extra);
  const field = el("input", { id: "search", type: "search", placeholder: t("search.hint"), "aria-label": t("search.label"), autocomplete: "off", spellcheck: "false" });
  let timer = 0;
  const search = () => {
    clearTimeout(timer);
    const q = field.value.trim();
    if (q) { if (where().view === "search") history.replaceState(null, "", address("search", { q })), draw(); else desk.go("search", { q }); }
    else if (where().view === "search") desk.go("notes");
  };
  field.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(search, 300); });
  field.addEventListener("keydown", (event) => {
    if (event.key === "Enter") search();
    if (event.key === "Escape") { field.value = ""; search(); field.blur(); }
  });
  app.replaceChildren(
    el("header.top", {},
      el("nav", {}, tab("", "nav.overview"), tab("notes", "nav.notes"), tab("review", "nav.review", el("span.badge", { id: "waiting", hidden: true }))),
      el("form.search", { role: "search", onsubmit: (event) => event.preventDefault() }, icon("search"), field, el("kbd", { "aria-hidden": "true" }, "/")),
      // inside the console both are already around the page
      !framed() && el("div.account", {},
        desk.me.console && el("a.btn.bare", { href: "/ui/" }, t("nav.console")),
        el("button.btn.bare", { onclick: async () => { await signOut(); gate(); }, title: t("nav.as", { who: desk.me.name }) }, t("nav.out")))),
    main);
}

function gate(message = "") {
  shown = null;
  const problem = el("p.wrong", { role: "alert" }, message);
  const name = el("input", { name: "name", autocomplete: "username", required: true, autocapitalize: "none" });
  const password = el("input", { name: "password", type: "password", autocomplete: "current-password", required: true });
  const keep = el("input", { type: "checkbox", checked: true });
  const send = async (event) => {
    event.preventDefault();
    problem.textContent = "";
    try { await signIn(name.value.trim(), password.value, keep.checked); await start(); } catch (error) {
      password.value = "";
      problem.textContent = error.status === 401 || error.status === 403 ? t("sign.bad") : error.status === 0 ? t("error.offline") : error.message;
      password.focus();
    }
  };
  app.replaceChildren(el("form.gate", { onsubmit: send },
    el("h1", {}, t("sign.title")),
    el("label", {}, t("sign.name"), name), el("label", {}, t("sign.password"), password),
    el("label.row", {}, keep, t("sign.keep")), problem,
    el("button.btn.go", {}, t("sign.in")),
    !framed() && el("a", { href: "/ui/" }, t("sign.console"))));
  name.focus();
}

async function start() {
  try {
    desk.me = await whoami();
    const said = await call("/api/v1/ui/i18n").catch(() => ({}));
    speak(String(said.locale || navigator.language).slice(0, 2));
    document.title = framed() ? "Wiki" : `Wiki · ${desk.me.name || t("sign.title")}`;
    if (!desk.me.name) { gate(); return; }
    frame();
    desk.refresh().catch(() => {});
    await draw();
  } catch (error) {
    app.replaceChildren(wrong(error, start));
  }
}

addEventListener("hashchange", () => { if (document.querySelector(".top")) draw(); });
addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
  if (event.key === "/") { document.querySelector("#search")?.focus(); event.preventDefault(); return; }
  if (event.key === "j" || event.key === "k") {
    const rows = [...document.querySelectorAll(".rows a")];
    const at = rows.findIndex((row) => row.hasAttribute("aria-current"));
    const next = rows[at < 0 ? 0 : at + (event.key === "j" ? 1 : -1)];
    if (next) { next.click(); next.scrollIntoView({ block: "nearest" }); }
    return;
  }
  shown?.key?.(event);
});
const refresh = () => { if (!document.hidden && document.querySelector(".top")) desk.refresh().catch(() => {}); };
setInterval(refresh, REFRESH_MS);
document.addEventListener("visibilitychange", refresh);

speak(navigator.language.slice(0, 2));
begin().then(start);
