/* assay-wiki console: a thin client. Every action is a `kdx` command run through
   /api/v1/rpc (the same envelope the CLI prints) or a /api/v1/kb read. Data only ever
   reaches the page as text nodes, never as markup. */
(() => {
  "use strict";
  const TOKEN_HEADER = "X-Kdx-Token";
  const STORE_KEY = "kdx-assay-token";
  const $ = (id) => document.getElementById(id);
  const S = {
    token: "", view: "notes", lp: "files", note: null, noteData: null, related: null,
    open: {}, maps: {}, q: "", hits: null, cases: [], caseId: null, caseData: null, act: "", actor: "human",
    dnote: "", decision: null, plan: "", tierF: "all", trust: null, ledTab: "receipts", srcTab: "import",
    info: null, catalog: [], log: [], con: true, verdict: null, openCases: 0, settings: { modules: {}, limits: {} },
    status: "Pripravené",
  };

  // ---- dom helpers ----------------------------------------------------------
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  const icon = (d) => {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    for (const [k, v] of Object.entries({ width: 20, height: 20, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(k, v);
    const p = document.createElementNS(ns, "path"); p.setAttribute("d", d); svg.append(p);
    return svg;
  };
  const btn = (label, onclick, cls, extra) => h("button", Object.assign({ type: "button", class: "tb " + (cls || ""), onclick }, extra || {}), label);
  const pill = (text, cls) => h("span", { class: "pill " + (cls || "") }, text);
  const tierPill = (t) => pill((t || "bronze").replace(/^./, (c) => c.toUpperCase()), t || "bronze");

  // ---- api ------------------------------------------------------------------
  class AuthError extends Error {}
  async function api(path, opts) {
    const o = opts || {};
    const headers = { [TOKEN_HEADER]: S.token };
    let body;
    if (o.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(o.body); }
    const res = await fetch(path, { method: o.method || "GET", headers, body, cache: "no-store" });
    let payload = {};
    try { payload = await res.json(); } catch (e) { payload = {}; }
    if (res.status === 401) throw new AuthError(payload.error || "token rejected");
    return { status: res.status, ok: res.ok, payload };
  }

  // Run one kdx command; returns the parsed envelope when the command printed one.
  async function kdx(command, argv, opts) {
    const o = opts || {};
    const full = o.json === false ? argv || [] : [...(argv || []), "--json"];
    const line = ["kdx", command, ...full].map(quote).join(" ");
    const { status, payload } = await api("/api/v1/rpc", { method: "POST", body: { command, args: { argv: full } } });
    if (!payload.ok) {
      note(line, payload.error || "HTTP " + status, "bad");
      return { ok: false, error: payload.error || "HTTP " + status, exit: status };
    }
    const result = payload.result || {};
    const out = String(result.output || "");
    let env = null;
    try { env = JSON.parse(out); } catch (e) { env = null; }
    const exit = result.exit_code;
    if (!o.quiet) note(line, env ? summary(env, exit) : out.trim() || "exit " + exit, exit === 0 ? "ok" : (exit >= 20 && exit !== 30 && exit !== 31) ? "bad" : "warn");
    return { ok: true, env, text: out, exit, data: env ? env.data : null };
  }
  const quote = (t) => (/^[\w./:=@,+-]+$/.test(t) ? t : `'${String(t).replace(/'/g, "'\\''")}'`);
  function summary(env, exit) {
    const codes = (env.reasons || []).map((r) => r.code).join(", ");
    return `${env.verdict || env.band || "?"} · exit ${exit}${codes ? " · " + codes : ""}`;
  }
  function note(cmd, out, cls) {
    S.log.unshift({ cmd, out, cls: cls || "ok" });
    S.log = S.log.slice(0, 40);
    S.status = cmd + " – " + out.split("\n")[0];
    drawConsole(); $("status").textContent = S.status;
  }

  // ---- token gate -----------------------------------------------------------
  function readToken() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ""));
    const fromHash = hash.get("token");
    if (fromHash) {
      try { sessionStorage.setItem(STORE_KEY, fromHash); } catch (e) { /* private mode */ }
      history.replaceState(null, "", location.pathname + location.search);
      return fromHash;
    }
    try { return sessionStorage.getItem(STORE_KEY) || ""; } catch (e) { return ""; }
  }
  $("gate-form").addEventListener("submit", (e) => {
    e.preventDefault();
    S.token = $("gate-token").value.trim();
    try { sessionStorage.setItem(STORE_KEY, S.token); } catch (err) { /* ignore */ }
    boot();
  });
  function gate(msg) { $("app").hidden = true; $("gate").hidden = false; $("gate-error").textContent = msg || ""; }

  // ---- layout ---------------------------------------------------------------
  const VIEWS = [
    ["notes", "Poznámky", "M6 3h9l4 4v14H6zM14 3v5h5"],
    ["dash", "Prehľad", "M4 13h6V4H4zM14 20h6V4h-6zM4 20h6v-4H4z"],
    ["review", "Review", "M4 5h16v11H8l-4 4zM8 9h8M8 12h5"],
    ["trust", "Dôvera", "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4"],
    ["ledger", "Register", "M5 4h14v16H5zM9 8h6M9 12h6M9 16h4"],
    ["sources", "Zdroje", "M4 7c0-2 16-2 16 0s-16 2-16 0zM4 7v5c0 2 16 2 16 0V7M4 12v5c0 2 16 2 16 0v-5"],
    ["settings", "Nastavenia", "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"],
  ];
  function go(view, extra) { S.view = view; Object.assign(S, extra || {}); render(); }

  function drawRibbon() {
    const nav = $("ribbon"); nav.replaceChildren();
    for (const [id, label, d] of VIEWS) {
      const b = h("button", { class: "rb" + (S.view === id ? " on" : ""), title: label, "aria-label": label, onclick: () => go(id) }, icon(d));
      if (id === "review" && S.openCases) b.append(h("span", { class: "badge" }, S.openCases));
      nav.append(b);
    }
    nav.append(h("div", { class: "grow" }), h("button", { class: "rb", title: "Príkazy", "aria-label": "Paleta príkazov", onclick: openPalette }, icon("M4 17l6-6-6-6M12 19h8")));
  }
  function drawLpTabs() {
    const box = $("lp-tabs"); box.replaceChildren();
    for (const [id, label] of [["files", "Súbory"], ["search", "Hľadať"], ["lanes", "Pruhy"]])
      box.append(h("button", { class: "lpb" + (S.lp === id ? " on" : ""), onclick: () => { S.lp = id; drawLp(); drawLpTabs(); } }, label));
  }
  function drawConsole() {
    const box = $("console"); box.hidden = !S.con; $("btn-console").textContent = S.con ? "Skryť konzolu" : "Konzola";
    if (!S.con) return;
    box.replaceChildren(...S.log.map((l) => h("pre", {}, h("span", { class: "c" }, "$ " + l.cmd), "\n", h("span", { class: l.cls }, l.out))));
  }
  $("btn-console").addEventListener("click", () => { S.con = !S.con; drawConsole(); });
  $("btn-palette").addEventListener("click", openPalette);

  function render() {
    drawRibbon(); drawLpTabs(); drawLp(); drawConsole();
    $("open-count").textContent = "otvorené prípady: " + S.openCases;
    const titles = { notes: S.noteData ? S.noteData.title || S.note : "Poznámky", dash: "Prehľad", review: "Review", trust: "Dôvera", ledger: "Register", sources: "Zdroje", settings: "Nastavenia" };
    $("tab-title").textContent = titles[S.view];
    $("right").hidden = S.view !== "notes" || !S.noteData;
    const c = $("content"); c.replaceChildren(h("p", { class: "mut" }, "Načítavam…"));
    const draw = { notes: drawNote, dash: drawDash, review: drawReview, trust: drawTrust, ledger: drawLedger, sources: drawSources, settings: drawSettings }[S.view];
    Promise.resolve(draw(c)).catch((e) => { if (e instanceof AuthError) gate(e.message); else c.replaceChildren(h("p", { class: "err" }, String(e.message || e))); });
  }

  // ---- left panel: files / search / lanes ----------------------------------
  async function loadMap(under) {
    if (S.maps[under || ""]) return S.maps[under || ""];
    const r = await kdx("kb map", under ? ["--under", under] : [], { quiet: true });
    S.maps[under || ""] = r.data || { folders: [], tree: { folders: {}, notes: [] } };
    return S.maps[under || ""];
  }
  function drawLp() {
    const box = $("lp-body"); box.replaceChildren();
    if (S.lp === "files") { drawTreeRoot(box); return; }
    if (S.lp === "search") {
      const input = h("input", { class: "inp", placeholder: "Hľadaj v poznámkach…", value: S.q, "aria-label": "Hľadať", onkeydown: (e) => { if (e.key === "Enter") doSearch(e.target.value); } });
      box.append(h("div", { style: "padding:4px" }, h("label", { class: "lab" }, "kdx kb find"), input, h("p", { class: "mut", style: "font-size:12px" }, "BM25 bez modelu; oficiálne docs majú prednosť. Enter hľadá."), hitList()));
      return;
    }
    const lanes = {}; for (const c of S.cases.filter((x) => x.state === "open")) lanes[c.kind] = (lanes[c.kind] || 0) + 1;
    box.append(h("div", { style: "padding:4px" }, h("p", { class: "mut", style: "font-size:12px" }, "Otvorené prípady podľa druhu"),
      Object.keys(lanes).length ? Object.entries(lanes).map(([k, n]) => h("button", { class: "tr", onclick: () => go("review") }, h("span", { class: "lbl" }, k), h("span", { class: "cnt" }, n))) : h("p", { class: "mut" }, "Nič nečaká.")));
  }
  async function doSearch(q) {
    S.q = q; if (!q.trim()) { S.hits = null; drawLp(); return; }
    const r = await kdx("kb find", [q, "--limit", "12"], { quiet: true });
    S.hits = (r.data && r.data.results) || []; drawLp();
  }
  function hitList() {
    if (!S.hits) return h("span");
    if (!S.hits.length) return h("p", { class: "mut" }, "Nič sa nenašlo.");
    return S.hits.map((x) => h("button", { class: "tr", style: "flex-direction:column;align-items:flex-start;gap:2px;padding:8px 6px", onclick: () => openNote(x.path) },
      h("span", { style: "display:flex;gap:6px;align-items:center;width:100%" }, h("span", { class: "dot " + x.tier }), h("b", {}, x.title), h("span", { class: "cnt", style: "margin-left:auto" }, Number(x.score).toFixed(1))),
      h("span", { class: "mut", style: "font-size:12px;overflow-wrap:anywhere" }, x.path)));
  }
  function drawTreeRoot(box) {
    for (const layer of ["raw", "review", "wiki"]) box.append(folderNode(layer, layer, 0, null));
  }
  function folderNode(path, label, depth, count) {
    const wrap = h("div", {});
    const isOpen = !!S.open[path];
    const row = h("button", { class: "tr", style: `padding-left:${6 + depth * 14}px`, onclick: async () => { S.open[path] = !S.open[path]; await fillFolder(wrap, path, depth, label, count); } },
      h("span", { style: "width:12px;display:inline-block;color:#9a9a9a" }, isOpen ? "▾" : "▸"), h("span", { class: "lbl", style: depth === 0 ? "font-weight:600" : "" }, label), count ? h("span", { class: "cnt" }, count) : null);
    wrap.append(row);
    if (isOpen) fillFolder(wrap, path, depth, label, count, true);
    return wrap;
  }
  async function fillFolder(wrap, path, depth, label, count, keep) {
    wrap.replaceChildren();
    const isOpen = !!S.open[path];
    wrap.append(h("button", { class: "tr", style: `padding-left:${6 + depth * 14}px`, onclick: () => { S.open[path] = !S.open[path]; fillFolder(wrap, path, depth, label, count); } },
      h("span", { style: "width:12px;display:inline-block;color:#9a9a9a" }, isOpen ? "▾" : "▸"), h("span", { class: "lbl", style: depth === 0 ? "font-weight:600" : "" }, label), count ? h("span", { class: "cnt" }, count) : null));
    if (!isOpen) return;
    const m = await loadMap(path);
    if (m.collapsed && m.folders) {
      for (const f of m.folders) wrap.append(folderNode(f.path, f.path.split("/").pop(), depth + 1, f.notes));
      return;
    }
    const walk = (node, base, d) => {
      for (const [name, sub] of Object.entries(node.folders || {})) {
        const p = base ? base + "/" + name : name;
        const open = S.open[p] !== false;
        wrap.append(h("div", { class: "tr", style: `padding-left:${6 + d * 14}px;cursor:default;color:#9a9a9a` }, h("span", { class: "lbl" }, name + "/")));
        if (open) walk(sub, p, d + 1);
      }
      for (const n of node.notes || []) wrap.append(h("button", { class: "tr" + (S.note === n.path ? " on" : ""), style: `padding-left:${6 + d * 14}px`, title: n.path, onclick: () => openNote(n.path) }, h("span", { class: "dot " + n.tier }), h("span", { class: "lbl" }, n.title || n.path.split("/").pop())));
    };
    // The map is rooted at the layer; its nested folders already carry the full path from the layer.
    const rootFolders = (m.tree && m.tree.folders) || {};
    const start = path.split("/");
    let node = { folders: rootFolders, notes: (m.tree && m.tree.notes) || [] };
    for (const part of start) { if (node.folders && node.folders[part]) node = node.folders[part]; }
    walk(node, path, depth + 1);
  }

  // ---- notes ----------------------------------------------------------------
  async function openNote(path) {
    S.note = path; S.view = "notes"; S.noteData = null; S.related = null;
    const [r, rel] = await Promise.all([kdx("kb read", [path], { quiet: true }), kdx("kb related", [path], { quiet: true })]);
    S.noteData = r.data; S.related = rel.data; render();
  }
  function markdown(text) {
    const box = h("div", { class: "body" });
    let fence = null;
    for (const line of String(text).split("\n")) {
      if (line.startsWith("```")) { if (fence) { box.append(h("pre", {}, fence.join("\n"))); fence = null; } else fence = []; continue; }
      if (fence) { fence.push(line); continue; }
      const m = /^(#{1,4})\s+(.*)$/.exec(line);
      if (m) box.append(h(m[1].length <= 2 ? "h3" : "h4", {}, m[2]));
      else if (line.trim()) box.append(h("p", {}, line));
    }
    if (fence) box.append(h("pre", {}, fence.join("\n")));
    return box;
  }
  function drawNote(c) {
    const n = S.noteData;
    if (!n) { c.replaceChildren(h("div", { class: "wrap" }, h("h1", { class: "t" }, "Poznámky"), h("p", { class: "mut" }, "Vyber poznámku v strome vľavo alebo ju nájdi cez Hľadať."))); $("right").hidden = true; return; }
    const prop = (k, v) => h("div", { class: "pr" }, h("span", { class: "pk" }, k), h("span", {}, v));
    c.replaceChildren(h("div", { class: "wrap" },
      h("div", { class: "mut", style: "font-size:12px;margin-bottom:10px;overflow-wrap:anywhere" }, n.path),
      h("h1", { class: "t" }, n.title || n.path), h("div", { class: "seg" }, tierPill(n.tier)),
      h("div", { class: "props" }, prop("tier", n.tier), prop("hash", h("span", { class: "cmd" }, String(n.hash || "").slice(0, 16) + "…")), prop("tagy", (n.tags || []).join(", ") || "-")),
      h("div", { class: "seg", style: "margin-bottom:18px" },
        btn("Atestovať…", () => openCommand("trust attest", { path: n.path }), "pri"),
        btn("Zmeniť tier…", () => openCommand("trust change", { path: n.path })),
        btn("Zaradiť na vyradenie…", () => openCommand("retire queue", { path: n.path }))),
      markdown(n.content || "")));
    const r = $("right"); r.hidden = false; r.replaceChildren(
      h("h3", {}, "Osnova"), ...(n.outline || []).map((o) => h("div", { class: "mut", style: `padding:2px 0 2px ${(o.level - 1) * 10}px;font-size:13px` }, o.heading)),
      h("h3", {}, "Spätné odkazy"), ...((S.related && S.related.backlinks) || []).map((b) => h("button", { class: "lnk", onclick: () => openNote(b.path) }, b.title || b.path)),
      h("h3", {}, "Odkazy"), ...((S.related && S.related.links) || []).map((b) => h("button", { class: "lnk", onclick: () => openNote(b.path || b) }, b.title || b.path || b)),
      h("h3", {}, "Spoločné tagy"), ...((S.related && S.related.shared_tags) || []).slice(0, 8).map((b) => h("button", { class: "lnk", onclick: () => openNote(b.path) }, b.title || b.path)));
  }

  // ---- generic envelope -----------------------------------------------------
  function envelopeView(r) {
    if (!r.env) return h("pre", { class: "diff" }, r.text || r.error || "");
    const e = r.env;
    return h("div", {},
      h("div", { class: "seg" }, pill(e.verdict || "?", e.exit_code === 0 ? "ok" : "warn"), pill("exit " + e.exit_code, ""), pill(e.band || "", "")),
      ...(e.reasons || []).map((x) => h("div", { style: "margin-top:8px" }, h("span", { class: "cmd" }, x.code), " ", x.message, x.next_action && x.next_action !== "None." ? h("div", { class: "mut", style: "font-size:12px" }, "Ďalej: " + x.next_action) : null)),
      h("details", { style: "margin-top:10px" }, h("summary", { class: "mut" }, "Dáta"), h("pre", { class: "diff" }, JSON.stringify(e.data, null, 2))));
  }
  async function runInto(box, command, argv, opts) {
    box.replaceChildren(h("p", { class: "mut" }, "Beží…"));
    const r = await kdx(command, argv || [], opts);
    box.replaceChildren(envelopeView(r));
    return r;
  }

  // ---- dashboard ------------------------------------------------------------
  async function drawDash(c) {
    const result = h("div", { class: "card", style: "margin-top:12px" }, h("span", { class: "mut" }, "Spusti akciu a uvidíš jej výsledok."));
    const verdict = h("div", { class: "card", style: "margin-top:18px" });
    const drawVerdict = () => verdict.replaceChildren(h("div", { class: "mut", style: "font-size:12px" }, "Verdikt change gate"), h("div", { style: "font-size:26px;font-weight:700" }, S.verdict ? S.verdict.verdict + " · " + S.verdict.exit : "Neznámy – spusti preflight"));
    drawVerdict();
    const acts = [
      ["Skenovať", "scan", []], ["Preflight", "preflight", []], ["Spustiť raz", "run", ["--once"]], ["Doctor", "doctor", [], false], ["Lint", "lint", []], ["Prebudovať projekcie", "index rebuild", []],
      ["Stav projekcií", "index status", []], ["Sweep", "sweep", []], ["Obnoviť prerušené", "recover", []], ["Kontrakty", "contracts check", [], false], ["Kontrola konfigurácie", "config check", [], false],
    ];
    const health = h("div", { class: "card" }, h("span", { class: "mut" }, "Načítavam…"));
    c.replaceChildren(h("div", { class: "wrap" }, h("h1", { class: "t" }, "Prehľad"), h("p", { class: "mut" }, "Nezmenený trezor nerobí žiadnu prácu a nezapisuje stav."), verdict,
      h("h2", { class: "s" }, "Akcie"), h("div", { class: "seg" }, acts.map(([label, cmd, argv, json]) => btn(label, async () => {
        const r = await runInto(result, cmd, argv.concat([]), json === false ? { json: false } : undefined);
        if (cmd === "preflight" || cmd === "run") { if (r.env) S.verdict = { verdict: r.env.verdict, exit: r.exit }; drawVerdict(); }
        if (cmd === "run" || cmd === "sweep") refreshCases();
      }, "", { title: "kdx " + cmd }))), result,
      h("h2", { class: "s" }, "Čo čaká na človeka"), health));
    const r = await kdx("kb health", [], { quiet: true });
    health.replaceChildren(envelopeView(r));
  }

  // ---- review ---------------------------------------------------------------
  async function refreshCases() {
    const r = await kdx("review list", [], { quiet: true });
    S.cases = (r.data && r.data.cases) || [];
    S.openCases = S.cases.filter((x) => x.state === "open").length; drawRibbon();
  }
  function actionsFor(kind) {
    const t = ((S.info && S.info.review_actions) || []).find((x) => x.type === kind);
    return t ? t.actions : ["approve", "defer", "reject"];
  }
  const ACT = { approve: "Schváliť", modify: "Upraviť", defer: "Odložiť", reject: "Zamietnuť", resolve_keep_both_scoped: "Ponechať obe (rozsah)", resolve_prefer_source: "Uprednostniť zdroj", resolve_rename_target: "Premenovať cieľ" };
  async function drawReview(c) {
    await refreshCases();
    const list = h("div", {}, btn("Synchronizovať prípady", async () => { await kdx("review sync"); await refreshCases(); render(); }),
      " ", btn("Triage plán", () => triage()), " ", btn("Sweep", async () => { await kdx("sweep"); await refreshCases(); render(); }), h("div", { style: "margin-top:10px" },
        S.cases.length ? S.cases.map((x) => h("button", { class: "tr" + (x.case_id === S.caseId ? " on" : ""), style: "height:auto;flex-direction:column;align-items:flex-start;gap:3px;padding:10px;margin-bottom:4px;border:1px solid #333", onclick: () => { S.caseId = x.case_id; S.act = ""; S.decision = null; render(); } },
          h("b", {}, x.target || x.case_id), h("span", { class: "mut", style: "font-size:12px" }, `${x.kind} · rev ${x.revision} · ${x.state}`))) : h("p", { class: "mut" }, "Žiadne prípady. Skús ‘Synchronizovať prípady’.")));
    const detail = h("div", { class: "card", style: "flex:2 1 420px;min-width:0" }, h("p", { class: "mut" }, "Vyber prípad."));
    c.replaceChildren(h("div", { class: "wrap", style: "max-width:1100px" }, h("h1", { class: "t" }, "Review"), h("p", { class: "mut" }, "Každé nejednoznačné rozhodnutie zostáva človeku, na presnej revízii."),
      h("div", { style: "display:flex;gap:16px;margin-top:18px;flex-wrap:wrap" }, h("div", { style: "flex:1 1 300px;min-width:0" }, list), detail)));
    if (S.caseId) await drawCase(detail);
  }
  async function drawCase(box) {
    const r = await kdx("review show", [S.caseId], { quiet: true });
    if (!r.data || !r.data.case) { box.replaceChildren(envelopeView(r)); return; }
    const k = r.data.case, stale = r.data.stale;
    const acts = actionsFor(k.kind); if (!S.act || !acts.includes(S.act)) S.act = acts[0];
    const actor = h("input", { class: "inp", id: "actor", value: S.actor, oninput: (e) => { S.actor = e.target.value; preview(); } });
    const dn = h("input", { class: "inp", id: "dnote", value: S.dnote, placeholder: "Prečo toto rozhodnutie…", oninput: (e) => { S.dnote = e.target.value; preview(); } });
    const pv = h("div", { class: "cmd", style: "display:block;margin-top:10px" });
    const args = () => [k.case_id, "--action", S.act, "--revision", String(k.revision), "--etag", k.etag, "--actor", S.actor].concat(S.dnote ? ["--note", S.dnote] : []);
    const preview = () => { pv.textContent = ["kdx", "decide", ...args(), "--json"].map(quote).join(" "); };
    const out = h("div", { style: "margin-top:12px" });
    const actRow = h("div", { class: "seg" });
    const drawActs = () => actRow.replaceChildren(...acts.map((a) => btn(ACT[a] || a, () => { S.act = a; drawActs(); preview(); }, S.act === a ? "on" : "")));
    drawActs(); preview();
    box.replaceChildren(
      h("div", { class: "mut", style: "font-size:12px" }, `${k.kind} · ${k.case_id}`), h("div", { style: "font-size:20px;font-weight:700;margin:4px 0 8px;overflow-wrap:anywhere" }, k.target),
      h("div", { class: "seg" }, pill(k.reason_code, "warn"), pill("revízia " + k.revision, "acc"), pill("ETag " + k.etag, ""), stale ? pill("zastarané", "bad") : null),
      h("h2", { class: "s" }, "Dôkazy"), h("pre", { class: "diff" }, JSON.stringify(k.evidence, null, 2)),
      h("h2", { class: "s" }, "Typované rozhodnutie"), actRow, h("label", { class: "lab", for: "actor" }, "Aktér"), actor, h("label", { class: "lab", for: "dnote" }, "Poznámka"), dn,
      h("div", { class: "seg", style: "margin-top:14px" },
        btn("Rozhodnúť", async () => { const d = await kdx("decide", args()); S.decision = d.data && d.data.decision_id; out.replaceChildren(envelopeView(d)); await refreshCases(); }, "pri"),
        btn("Aplikovať rozhodnutie", async () => { const id = S.decision || (k.decision_ids || []).slice(-1)[0]; if (!id) { out.replaceChildren(h("p", { class: "err" }, "Najprv rozhodni.")); return; } const a = await kdx("apply", [id]); out.replaceChildren(envelopeView(a)); await refreshCases(); })), pv, out);
  }
  async function triage() {
    const r = await kdx("triage plan");
    openResult("Triage plán", r, r.data && r.data.plan_id ? [btn("Aplikovať dávku…", () => openCommand("triage apply", { plan_id: r.data.plan_id }), "pri")] : []);
  }

  // ---- trust ----------------------------------------------------------------
  async function drawTrust(c) {
    if (!S.trust) { const r = await kdx("trust report", [], { quiet: true }); S.trust = (r.data && r.data.notes) || []; }
    const counts = { bronze: 0, silver: 0, gold: 0 }; for (const n of S.trust) counts[n.tier] = (counts[n.tier] || 0) + 1;
    const rows = S.trust.filter((n) => S.tierF === "all" || n.tier === S.tierF);
    const shown = rows.slice(0, 200);
    c.replaceChildren(h("div", { class: "wrap", style: "max-width:1000px" }, h("h1", { class: "t" }, "Dôvera"),
      h("p", { class: "mut" }, "Tier je explicitný stav, nie priečinok. Do gold sa dostane len ľudská atestácia; stroj sa zastaví na silver."),
      h("div", { class: "seg", style: "margin:16px 0" }, [["all", "Všetko (" + S.trust.length + ")"], ["bronze", "Bronze (" + counts.bronze + ")"], ["silver", "Silver (" + counts.silver + ")"], ["gold", "Gold (" + counts.gold + ")"]].map(([id, l]) => btn(l, () => { S.tierF = id; render(); }, S.tierF === id ? "on" : "")),
        h("span", { class: "grow" }), btn("Skontrolovať drift", async () => { const r = await kdx("trust check"); openResult("trust check", r); }), btn("Atestovať…", () => openCommand("trust attest", {}), "pri"), btn("Migrovať front matter", async () => { const r = await kdx("trust migrate"); openResult("trust migrate", r); })),
      h("div", { class: "card scroll", style: "padding:4px 8px" }, h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, ["Poznámka", "Tier", "Pôvod", "Stav"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, shown.map((n) => h("tr", {}, h("td", {}, h("button", { class: "lnk", onclick: () => openNote(n.path) }, n.path)), h("td", {}, tierPill(n.tier)), h("td", {}, (n.provenance && n.provenance.origin) || "-"), h("td", {}, n.state)))))),
      rows.length > shown.length ? h("p", { class: "mut" }, `Zobrazených ${shown.length} z ${rows.length}. Zúž filter.`) : null));
  }

  // ---- ledger ---------------------------------------------------------------
  async function drawLedger(c) {
    const body = h("div", { class: "card" }, h("span", { class: "mut" }, "Načítavam…"));
    c.replaceChildren(h("div", { class: "wrap", style: "max-width:1000px" }, h("h1", { class: "t" }, "Register"), h("p", { class: "mut" }, "Čo systém skutočne zmenil. Undo je kompenzačný záznam, nikdy prepis histórie."),
      h("div", { class: "seg", style: "margin:16px 0" }, [["receipts", "Potvrdenky"], ["txns", "Transakcie"], ["journal", "Žurnál"]].map(([id, l]) => btn(l, () => { S.ledTab = id; render(); }, S.ledTab === id ? "on" : "")),
        h("span", { class: "grow" }), btn("Obnoviť prerušené", async () => { openResult("recover", await kdx("recover")); }), btn("Prebudovať projekcie", async () => { openResult("index rebuild", await kdx("index rebuild")); })), body));
    const cmd = { receipts: "receipt list", txns: "txn list", journal: "journal" }[S.ledTab];
    const r = await kdx(cmd, [], { quiet: true });
    const d = r.data || r.env || {};
    const list = d.receipts || d.transactions || null;
    if (!Array.isArray(list)) { body.replaceChildren(envelopeView(r)); return; }
    if (!list.length) { body.replaceChildren(h("p", { class: "mut" }, "Zatiaľ nič.")); return; }
    body.replaceChildren(h("div", { class: "scroll" }, h("table", { class: "tbl" }, h("tbody", {}, list.map((x) => {
      const id = x.receipt_id || x.transaction_id || x.id || x.txn_id || "";
      return h("tr", {}, h("td", {}, h("span", { class: "cmd" }, id)), h("td", {}, x.operation || x.kind || x.state || x.phase || ""), h("td", {}, x.at || x.created_at || x.finished_at || ""),
        h("td", {}, S.ledTab === "txns" && id ? btn("Undo", async () => { openResult("txn undo " + id, await kdx("txn undo", [id])); }, "dng") : null));
    })))), h("details", { style: "margin-top:10px" }, h("summary", { class: "mut" }, "Surové dáta"), h("pre", { class: "diff" }, JSON.stringify(d, null, 2))));
  }

  // ---- sources --------------------------------------------------------------
  async function drawSources(c) {
    const tabs = [["import", "Import", "import list", [["Náhľad importu…", "import preview"], ["Aplikovať import…", "import apply"]]],
      ["corpus", "Dokumentácie", "corpus list", [["Refresh (náhľad)…", "corpus refresh"], ["Apply…", "corpus apply"], ["Sync…", "corpus sync"]]],
      ["bundle", "Balíky", "bundle list", [["Zbaliť…", "bundle pack"], ["Obsah / overenie…", "bundle contents"], ["Rozbaliť…", "bundle unpack"]]],
      ["retire", "Vyradené", "retire list", [["Zaradiť…", "retire queue"], ["Aplikovať…", "retire apply"], ["Obnoviť…", "retire restore"], ["Purge…", "retire purge"]]]];
    const tab = tabs.find((t) => t[0] === S.srcTab) || tabs[0];
    const body = h("div", { class: "card" }, h("span", { class: "mut" }, "Načítavam…"));
    c.replaceChildren(h("div", { class: "wrap", style: "max-width:1000px" }, h("h1", { class: "t" }, "Zdroje"), h("p", { class: "mut" }, "Import, dokumentácie, balíky a vyraďovanie. Chyby formátu rieši systém, nie človek ručne."),
      h("div", { class: "seg", style: "margin:16px 0" }, tabs.map((t) => btn(t[1], () => { S.srcTab = t[0]; render(); }, S.srcTab === t[0] ? "on" : ""))),
      h("div", { class: "seg", style: "margin-bottom:12px" }, tab[3].map(([l, cmd]) => btn(l, () => openCommand(cmd, {}), cmd.endsWith("purge") ? "dng" : "pri"))), body));
    body.replaceChildren(envelopeView(await kdx(tab[2], [], { quiet: true })));
  }

  // ---- settings -------------------------------------------------------------
  async function drawSettings(c) {
    const r = await api("/api/v1/gui/info"); S.info = r.payload;
    const info = S.info, mods = Object.assign({}, info.modules, S.settings.modules);
    const limits = info.limits || {};
    let dirty = Object.keys(S.settings.modules).length + Object.keys(S.settings.limits).length > 0;
    const msg = h("p", { class: "err", role: "status" }, info.local_error ? info.local_error + " – oprav súbor ručne, konzola ho neprepíše." : "");
    const saveBtn = btn("Uložiť do kdx.local.yml", async () => {
      const res = await api("/api/v1/gui/settings", { method: "POST", body: { modules: S.settings.modules, limits: S.settings.limits } });
      if (res.ok) { S.settings = { modules: {}, limits: {} }; note("zápis kdx.local.yml", (res.payload.note || "uložené") + (res.payload.backup ? "; komentáre zálohované do " + res.payload.backup : "")); render(); }
      else msg.textContent = (res.payload.problems || [res.payload.error || "HTTP " + res.status]).join("; ");
    }, "pri", { disabled: !dirty });
    const modCards = Object.keys(mods).map((name) => h("div", { class: "card", style: "display:flex;gap:12px;align-items:center" }, h("div", { style: "flex:1" }, h("b", {}, name)),
      h("button", { class: "tg", type: "button", role: "switch", "aria-checked": String(!!mods[name]), "aria-label": name, onclick: () => { S.settings.modules[name] = !mods[name]; render(); } }, h("i"))));
    const limitRows = Object.entries(limits).map(([key, v]) => {
      const cur = key in S.settings.limits ? S.settings.limits[key] : v.local;
      const over = Number(cur) > v.published;
      return h("tr", {}, h("td", {}, h("span", { class: "cmd" }, key)), h("td", {}, v.published),
        h("td", { style: "width:160px" }, h("input", { class: "inp", type: "number", min: "0", "aria-label": key, value: cur, style: over ? "border-color:#f87171" : "", oninput: (e) => { S.settings.limits[key] = Number(e.target.value); saveBtn.disabled = false; } })),
        h("td", {}, cur > 0 ? (over ? "nad publikovaný limit – server odmietne" : "sprísnené na " + cur) : "platí publikované"));
    });
    c.replaceChildren(h("div", { class: "wrap", style: "max-width:1000px" }, h("h1", { class: "t" }, "Nastavenia"),
      h("p", { class: "mut" }, "Poradie: CLI > KDX_* env > kdx.local.yml > kdx.yml. Konfigurácia môže limity politiky len sprísniť (0 = platí publikované číslo)."),
      h("h2", { class: "s" }, "Voliteľné moduly"), h("div", { class: "grid2" }, modCards),
      h("h2", { class: "s" }, "Limity politiky"), h("div", { class: "card scroll", style: "padding:4px 8px" }, h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, ["Limit", "Publikované", "Tvoje", "Stav"].map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, limitRows))),
      h("div", { class: "card", style: "margin-top:20px;border-color:#5b4a99" }, h("div", { class: "seg" }, h("div", { style: "flex:1 1 260px" }, h("b", {}, "Zápis"), h("div", { class: "mut", style: "font-size:12px" }, info.local_file)),
        btn("kdx config check", async () => { openResult("config check", await kdx("config check", [], { json: false })); }), saveBtn), msg),
      h("h2", { class: "s" }, "Démon"), h("div", { class: "seg" }, btn("Stav", async () => openResult("status", await kdx("status", [], { json: false }))), btn("Reload", async () => openResult("reload", await kdx("reload", [], { json: false }))), btn("Používatelia", async () => openResult("users", await kdx("users", [], { json: false })))),
      ));
  }

  // ---- overlay: results, palette, generic command form --------------------
  function closeOverlay() { $("overlay").hidden = true; $("overlay").replaceChildren(); }
  function showOverlay(...kids) {
    const ov = $("overlay"); ov.hidden = false;
    ov.onclick = (e) => { if (e.target === ov) closeOverlay(); };
    ov.replaceChildren(h("div", { class: "pal", role: "dialog" }, ...kids));
  }
  function openResult(title, r, extra) {
    showOverlay(h("div", { style: "padding:14px 16px" }, h("div", { class: "seg" }, h("b", {}, title), h("span", { class: "grow" }), btn("Zavrieť", closeOverlay)), h("div", { style: "margin-top:12px" }, envelopeView(r)), extra && extra.length ? h("div", { class: "seg", style: "margin-top:12px" }, extra) : null));
  }
  function openPalette() {
    const list = h("div", {});
    const draw = (q) => list.replaceChildren(...S.catalog.filter((c) => !q || (c.path + " " + (c.help || "")).toLowerCase().includes(q)).slice(0, 60).map((c) => h("button", { class: "pi", onclick: () => openCommand(c.path, {}) }, h("span", { class: "cmd", style: "flex:none" }, "kdx " + c.path), h("span", { class: "mut" }, c.help || ""))));
    const input = h("input", { class: "inp", placeholder: "Hľadaj kdx príkaz…", "aria-label": "Hľadať príkaz", oninput: (e) => draw(e.target.value.toLowerCase()) });
    showOverlay(h("div", { style: "padding:10px;border-bottom:1px solid #3a3a3a;display:flex;gap:8px" }, input, btn("Zavrieť", closeOverlay)), list);
    draw(""); input.focus();
  }
  // The form is built from the command's declared arguments, so every command, also one a
  // future module adds, can be run from the page without GUI code.
  function openCommand(path, prefill) {
    const spec = S.catalog.find((c) => c.path === path);
    if (!spec) { openResult(path, { text: `Príkaz ‘kdx ${path}’ nie je v katalógu. Spusti ho v CLI.` }); return; }
    const fields = [];
    const rows = spec.args.filter((a) => !["--json", "--help"].some((f) => (a.flags || []).includes(f))).map((a) => {
      const name = a.dest;
      const label = (a.positional ? name : (a.flags || []).join(", ")) + (a.required ? " *" : "");
      let input;
      if (a.kind === "flag") input = h("input", { type: "checkbox", "aria-label": label });
      else if (a.choices && a.choices.length) input = h("select", { class: "inp", "aria-label": label }, h("option", { value: "" }, "—"), a.choices.map((o) => h("option", { value: o }, o)));
      else input = h("input", { class: "inp", "aria-label": label, value: prefill[name] || (name === "path" ? prefill.path : "") || "", placeholder: a.metavar || a.help || "" });
      fields.push([a, input]);
      return h("div", {}, h("label", { class: "lab" }, label), input, a.help ? h("div", { class: "mut", style: "font-size:12px" }, a.help) : null);
    });
    const pv = h("div", { class: "cmd", style: "display:block;margin-top:10px" });
    const argv = () => {
      const out = [];
      for (const [a, el] of fields) {
        if (a.kind === "flag") { if (el.checked) out.push(a.flags[0]); continue; }
        const v = String(el.value || "").trim(); if (!v) continue;
        const parts = a.nargs ? v.split(/\s+/) : [v];
        if (a.positional) out.push(...parts); else out.push(a.flags[0], ...parts);
      }
      return out;
    };
    const upd = () => { pv.textContent = ["kdx", ...path.split(" "), ...argv(), "--json"].map(quote).join(" "); };
    for (const [, el] of fields) el.addEventListener("input", upd), el.addEventListener("change", upd);
    const out = h("div", { style: "margin-top:12px" });
    let armed = false;
    const run = btn(spec.danger ? "Spustiť (vyžaduje potvrdenie)" : "Spustiť", async (e) => {
      if (spec.danger && !armed) { armed = true; e.target.textContent = "Klikni znova na potvrdenie"; return; }
      out.replaceChildren(h("p", { class: "mut" }, "Beží…"));
      const r = await kdx(path, argv()); out.replaceChildren(envelopeView(r));
      if (/^(decide|apply|review|sweep|triage|trust|retire|import|corpus|bundle|txn|recover)/.test(path)) { S.trust = null; S.maps = {}; refreshCases(); }
    }, spec.danger ? "dng" : "pri");
    showOverlay(h("div", { style: "padding:14px 16px" }, h("div", { class: "seg" }, h("b", {}, "kdx " + path), h("span", { class: "grow" }), btn("Zavrieť", closeOverlay)), h("p", { class: "mut" }, spec.help || ""), ...rows, pv, h("div", { style: "margin-top:12px" }, run), out));
    upd();
  }

  // ---- boot -----------------------------------------------------------------
  async function boot() {
    try {
      const st = await api("/api/v1/status");
      if (!st.ok) throw new Error("HTTP " + st.status);
      $("gate").hidden = true; $("app").hidden = false;
      $("ver").textContent = "kdx " + ((st.payload.version || st.payload.core_version) || "");
      const [cat, info] = await Promise.all([api("/api/v1/ui/catalog").catch(() => ({ payload: {} })), api("/api/v1/gui/info").catch(() => ({ payload: {} }))]);
      S.catalog = (cat.payload && cat.payload.commands) || []; S.info = info.payload;
      await refreshCases().catch(() => {});
      render();
    } catch (e) { gate(e instanceof AuthError ? e.message : "Nepodarilo sa pripojiť: " + e.message); }
  }
  S.token = readToken();
  if (S.token) boot(); else gate("");
})();
