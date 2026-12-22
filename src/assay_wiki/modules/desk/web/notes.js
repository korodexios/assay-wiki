// Reading: where a note lives, the list, and the note itself with room to read.
import { call } from "./client.js";
import { wrong } from "./desk.js";
import { el, icon } from "./dom.js";
import { render } from "./markdown.js";
import { bodyOf, by, facts, folderName, loose, nothing, plain, time } from "./parts.js";
import { count, t } from "./words.js";

const LISTED = 500;

function current(root, path) {
  for (const row of root.querySelectorAll(".rows a")) {
    if (row.dataset.path === path) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
  }
}

// a link inside a note: another note by path, or by name for [[links]]
function opener(desk, note) {
  const folder = note.path.split("/").slice(0, -1);
  const names = new Map((note.links ?? []).map((link) => { const path = String(link.path ?? link); return [path.split("/").pop().replace(/\.md$/, ""), path]; }));
  return (target, wiki) => {
    if (wiki) { const path = names.get(target.split("/").pop().replace(/\.md$/, "")); return path ? desk.address("notes", { p: path }) : ""; }
    const clean = target.split("#")[0];
    if (!clean.endsWith(".md") || /^[a-z]+:/i.test(clean)) return "";
    const parts = clean.startsWith("raw/") || clean.startsWith("wiki/") ? [] : [...folder];
    for (const part of clean.split("/")) if (part === "..") parts.pop(); else if (part && part !== ".") parts.push(part);
    return desk.address("notes", { p: parts.join("/") });
  };
}

export async function readNote(desk, path, close) {
  const { data } = await call(`/api/v1/kb/read?path=${encodeURIComponent(path)}`);
  const agent = /^raw\/notebook\/([^/]+)\//.exec(data.path)?.[1] ?? "";
  const known = agent ? (await call("/api/v1/desk/notes")).notes.find((row) => row.path === data.path) : null;
  const { nodes, outline } = render(bodyOf(data.content, data.title), opener(desk, data));
  const titled = outline.filter((entry) => entry.level <= 3);
  const copy = async () => {
    try { await navigator.clipboard.writeText(data.path); desk.toast(t("notes.copied")); } catch { getSelection().selectAllChildren(where); }
  };
  const where = el("code", {}, data.path);
  const jump = (id) => (event) => { event.preventDefault(); document.getElementById(id)?.scrollIntoView({ behavior: "smooth" }); };
  const top = Math.min(...titled.map((entry) => entry.level));
  return el("div.page", { tabindex: -1 }, el("div.sheet", { class: titled.length > 1 ? "" : "alone" },
    el("article", {},
      el("button.btn.bare.back", { onclick: close }, icon("back"), t("act.back")),
      el("header.head", {}, el("h1", {}, data.title),
        el("p.facts", {}, facts(by(agent), known && time(known.changed), el("span", {}, t(agent ? "tier.note" : `tier.${data.tier || "bronze"}`))))),
      el("div.prose", {}, nodes),
      data.truncated && el("p.alert", {}, icon("warn"), t("notes.cut")),
      el("footer.foot", {}, t("notes.source"), where, el("button.btn.bare", { onclick: copy }, t("notes.copy")))),
    titled.length > 1 && el("nav.aside", { "aria-label": t("notes.contents") }, el("h2", {}, t("notes.contents")),
      titled.map((entry) => el("a", { href: `#${entry.id}`, class: entry.level > top ? "deep" : "", onclick: jump(entry.id) }, entry.text)))));
}

// list + reader; `rows` are {path, title, text, meta}
function panes(desk, { places, header, rows, more, view, keep, first }) {
  const reader = el("section.reader", {});
  const root = el("div.panes", { class: places ? "" : "two" }, places, el("section.list", {}, header, rows), reader);
  let mine = 0;
  const close = () => desk.go(view, keep);
  const show = async (path) => {
    const number = ++mine;
    current(root, path);
    root.classList.toggle("reading", Boolean(path));
    if (!path) { reader.replaceChildren(nothing("book", t("notes.pick"), t("notes.pick.more"))); return; }
    try {
      const page = await readNote(desk, path, close);
      if (number === mine) reader.replaceChildren(page);
    } catch (error) {
      if (number !== mine) return;
      reader.replaceChildren(error.status === 404 || error.status === 400 || error.status === 422 ? nothing("book", t("notes.gone")) : wrong(error, () => show(path)));
    }
  };
  if (more) rows.append(more);
  show(first);
  return { root, show };
}

const row = (desk, view, keep, note) => el("a", { href: desk.address(view, { ...keep, p: note.path }), "data-path": note.path },
  el("strong", {}, note.title), note.text && el("p", {}, plain(note.text)), note.meta && el("span.meta", {}, note.meta));

export async function notesView(desk, values) {
  const overview = desk.overview ?? await desk.refresh();
  const scope = values.in || (values.p?.startsWith("wiki/") ? overview.folders.map((item) => item.path).filter((path) => values.p.startsWith(`${path}/`)).sort((a, b) => b.length - a.length)[0] : "") || "agents";
  const keep = { in: scope === "agents" ? "" : scope };
  const place = (id, name, n, mark) => el("a", { href: desk.address("notes", { in: id === "agents" ? "" : id }), "aria-current": id === scope && "true" }, mark, el("span", {}, name), el("span", {}, n));
  const docs = overview.folders.filter((folder) => folder.path.startsWith("wiki/corpora/"));
  const wiki = overview.folders.filter((folder) => !folder.path.startsWith("wiki/corpora/"));
  const places = el("nav.places", { "aria-label": t("nav.notes") },
    el("h2", {}, t("notes.agents")), place("agents", t("notes.all"), overview.notes),
    overview.agents.map((agent) => place(`agent:${agent.name}`, agent.name, agent.notes)),
    wiki.length > 0 && [el("h2", {}, t("notes.wiki")), wiki.map((folder) => place(folder.path, folderName(folder.path), folder.notes))],
    docs.length > 0 && [el("h2", {}, t("notes.docs")), docs.map((folder) => place(folder.path, folderName(folder.path), folder.notes))]);

  let notes;
  let all;
  if (scope === "agents" || scope.startsWith("agent:")) {
    const name = scope.slice(6);
    notes = (await call("/api/v1/desk/notes")).notes.filter((note) => scope === "agents" || note.agent === name)
      .map((note) => ({ ...note, text: note.summary, meta: facts(scope === "agents" && by(note.agent), time(note.changed)) }));
    all = notes.length;
  } else {
    const { data } = await call(`/api/v1/kb/list?limit=${LISTED}&under=${encodeURIComponent(scope)}`);
    // a folder of the wiki that holds folders shown on their own lists only its own notes
    const own = overview.folders.map((folder) => folder.path).filter((path) => path.startsWith(`${scope}/`));
    notes = data.notes.filter((note) => !own.some((path) => note.path.startsWith(`${path}/`)))
      .map((note) => ({ ...note, group: note.path.slice(scope.length + 1).split("/").slice(0, -1).map(folderName).join(" / ") }));
    all = own.length ? notes.length : data.total;
  }
  const rows = el("div.rows", { id: "rows" });
  const more = notes.length < all && el("p.more", {}, t("notes.more", { n: notes.length, all }));
  const fill = (words) => {
    const wanted = loose(words).split(/\s+/).filter(Boolean);
    const found = notes.filter((note) => { const text = loose(`${note.title} ${note.group ?? ""} ${note.agent ?? ""}`); return wanted.every((word) => text.includes(word)); });
    let group = "";
    const nodes = [];
    for (const note of found) {
      if ((note.group ?? "") !== group) { group = note.group ?? ""; nodes.push(el("h2", {}, group)); }
      nodes.push(row(desk, "notes", keep, note));
    }
    rows.replaceChildren(...(nodes.length ? nodes : [el("p.more", {}, t(notes.length ? "notes.nofilter" : "notes.empty"))]), ...(more && !wanted.length ? [more] : []));
  };
  fill("");
  const title = scope === "agents" ? t("notes.agents") : scope.startsWith("agent:") ? scope.slice(6) : folderName(scope);
  let open = values.p;
  const filter = el("input", { type: "search", placeholder: t("notes.filter"), "aria-label": t("notes.filter"), oninput: (event) => { fill(event.target.value); current(root, open); } });
  const { root, show } = panes(desk, { places, header: el("header", {}, el("h1", {}, title), el("span.muted", {}, all), notes.length > 5 && filter), rows, view: "notes", keep, first: open });
  return {
    node: root,
    ready: () => rows.querySelector("[aria-current]")?.scrollIntoView({ block: "center" }),
    update(next) {
      const same = (next.in || (next.p && !next.in ? scope : "agents")) === scope;
      if (!same) return false;
      open = next.p; show(open); return true;
    },
  };
}

export async function searchView(desk, values) {
  const q = values.q ?? "";
  const ask = (extra) => call(`/api/v1/kb/find?limit=20&q=${encodeURIComponent(q)}&${extra}`).then((answer) => answer.data?.results ?? []).catch((error) => { if (error.status === 404) return []; throw error; });
  const [agents, wiki] = q ? await Promise.all([ask("notebook=only"), ask("notebook=off")]) : [[], []];
  const keep = { q };
  const rows = el("div.rows", { id: "rows" });
  const group = (key, found) => found.length > 0 && [el("h2", {}, t(key)), found.map((hit) => row(desk, "search", keep, {
    path: hit.path, title: hit.title, text: hit.snippet,
    meta: facts(hit.path.startsWith("raw/notebook/") ? by(hit.path.split("/")[2]) : el("span", {}, folderName(hit.path.split("/").slice(0, -1).join("/")))),
  }))];
  const nodes = [group("search.agents", agents), group("search.wiki", wiki)].filter(Boolean).flat(2);
  rows.append(...(nodes.length ? nodes : [el("p.more", {}, t("search.none", { q }))]));
  const { root, show } = panes(desk, {
    header: el("header", {}, el("h1", {}, t("search.results", { q })), el("a.btn.bare", { href: "#/notes" }, t("search.clear"))), rows, view: "search", keep, first: values.p,
  });
  return { node: root, update(next) { if (next.q !== q) return false; show(next.p); return true; } };
}
