// Markdown to nodes, for reading notes. Every rule looks at a line once or moves forward through
// it, so a hostile note cannot stall the page; nothing is ever parsed as HTML, pictures are never
// fetched (a note must not be able to call out), and a link opens only http(s) or another note.
import { el } from "./dom.js";

const MAX_DEPTH = 6;
const LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/;
const FENCE = /^\s*(```+|~~~+)\s*([\w+-]*)/;
const DIVIDER = /^\s*\|?[\s:|-]+\|?\s*$/;

export function slug(text) { return text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, ""); }

// the matching closer after `from`, or -1; each closer is searched once per line and remembered
function finder(text) {
  const missing = new Set();
  return (mark, from) => {
    if (missing.has(mark)) return -1;
    const at = text.indexOf(mark, from);
    if (at < 0) missing.add(mark);
    return at;
  };
}

function destination(raw, open) {
  const target = raw.trim().split(/\s/)[0];
  if (/^https?:\/\//i.test(target)) return { href: target, target: "_blank", rel: "noopener noreferrer" };
  const note = open?.(target);
  return note ? { href: note } : null;
}

export function inline(text, open, depth = 0) {
  if (depth > MAX_DEPTH) return [text];
  const out = [];
  const find = finder(text);
  let plain = "";
  let at = 0;
  const flush = () => { if (plain) { out.push(plain); plain = ""; } };
  const wrap = (tag, start, end, width) => { flush(); out.push(el(tag, {}, inline(text.slice(start, end), open, depth + 1))); at = end + width; };
  while (at < text.length) {
    const char = text[at];
    if (char === "\\" && at + 1 < text.length && /[\\`*_[\]()#!|~-]/.test(text[at + 1])) { plain += text[at + 1]; at += 2; continue; }
    if (char === "`") {
      let width = 1;
      while (text[at + width] === "`") width += 1;
      const mark = "`".repeat(width);
      const end = find(mark, at + width);
      if (end > 0) { flush(); out.push(el("code", {}, text.slice(at + width, end).trim())); at = end + width; continue; }
      plain += mark; at += width; continue;
    }
    if ((char === "*" || char === "_") && text[at + 1] === char && /\S/.test(text[at + 2] ?? "")) {
      const end = find(char + char, at + 2);
      if (end > at + 2) { wrap("strong", at + 2, end, 2); continue; }
    }
    if (char === "~" && text[at + 1] === "~") {
      const end = find("~~", at + 2);
      if (end > at + 2) { wrap("del", at + 2, end, 2); continue; }
    }
    if ((char === "*" || (char === "_" && !/[\p{L}\p{N}]/u.test(text[at - 1] ?? ""))) && /[^\s*_]/.test(text[at + 1] ?? " ")) {
      const end = find(char, at + 1);
      if (end > at + 1 && !/\s/.test(text[end - 1]) && !/[\p{L}\p{N}]/u.test(text[end + 1] ?? "")) { wrap("em", at + 1, end, 1); continue; }
    }
    if (char === "[" && text[at + 1] === "[") {
      const end = find("]]", at + 2);
      if (end > 0) {
        const [target, label] = text.slice(at + 2, end).split("|");
        const where = open?.(target.split("#")[0].trim(), true);
        flush();
        out.push(where ? el("a", { href: where }, label || target) : el("span.lost", {}, label || target));
        at = end + 2; continue;
      }
    }
    if (char === "[" || (char === "!" && text[at + 1] === "[")) {
      const start = at + (char === "!" ? 2 : 1);
      const middle = find("](", start);
      const end = middle > 0 ? find(")", middle + 2) : -1;
      if (end > 0) {
        const label = text.slice(start, middle);
        const where = destination(text.slice(middle + 2, end), open);
        flush();
        out.push(where ? el("a", where, inline(label || where.href, open, depth + 1)) : el("span.lost", {}, label));
        at = end + 1; continue;
      }
    }
    if (char === "h" && /^https?:\/\//.test(text.slice(at, at + 8)) && !/[\p{L}\p{N}]/u.test(text[at - 1] ?? "")) {
      let end = at;
      while (end < text.length && !/[\s<>"'`|]/.test(text[end])) end += 1;
      while (/[.,;:!?)\]]/.test(text[end - 1])) end -= 1;
      flush();
      const href = text.slice(at, end);
      out.push(el("a", { href, target: "_blank", rel: "noopener noreferrer" }, href));
      at = end; continue;
    }
    plain += char; at += 1;
  }
  flush();
  return out;
}

function cells(line) {
  const row = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const found = [];
  let cell = "";
  let code = false;
  for (let at = 0; at < row.length; at += 1) {
    if (row[at] === "\\" && row[at + 1] === "|") { cell += "|"; at += 1; continue; }
    if (row[at] === "`") code = !code;
    if (row[at] === "|" && !code) { found.push(cell.trim()); cell = ""; } else cell += row[at];
  }
  return [...found, cell.trim()];
}

function list(lines, at, open) {
  const stack = [];
  const top = LIST.exec(lines[at]);
  const start = (match) => ({ indent: match[1].length, node: el(/\d/.test(match[2]) ? "ol" : "ul", /\d/.test(match[2]) ? { start: parseInt(match[2], 10) } : {}), item: null });
  stack.push(start(top));
  const root = stack[0].node;
  for (; at < lines.length; at += 1) {
    const line = lines[at];
    const match = LIST.exec(line);
    if (match) {
      const indent = match[1].length;
      while (stack.length > 1 && indent < stack[stack.length - 1].indent) stack.pop();
      if (indent > stack[stack.length - 1].indent + 1 && stack[stack.length - 1].item && stack.length < 8) {
        const deeper = start(match);
        stack[stack.length - 1].item.append(deeper.node);
        stack.push(deeper);
      }
      const level = stack[stack.length - 1];
      const task = /^\[([ xX])\]\s+(.*)$/.exec(match[3]);
      level.item = task
        ? el("li.task", {}, el("span.box", { class: task[1] === " " ? "" : "done", "aria-hidden": true }), inline(task[2], open))
        : el("li", {}, inline(match[3], open));
      level.node.append(level.item);
    } else if (/^\s/.test(line) && FENCE.test(line)) {
      const mark = FENCE.exec(line)[1];
      const lead = /^\s*/.exec(line)[0].length;
      const body = [];
      for (at += 1; at < lines.length && !lines[at].trim().startsWith(mark); at += 1) body.push(lines[at].slice(Math.min(lead, /^\s*/.exec(lines[at])[0].length)));
      stack[stack.length - 1].item.append(el("pre", { tabindex: 0 }, el("code", {}, body.join("\n"))));
    } else if (/^\s+\S/.test(line)) {
      stack[stack.length - 1].item.append(" ", ...inline(line.trim(), open));
    } else if (!line.trim() && LIST.test(lines[at + 1] ?? "")) {
      continue;
    } else break;
  }
  return [root, at];
}

function starts(line) { return !line.trim() || HEADING.test(line) || LIST.test(line) || FENCE.test(line) || RULE.test(line) || line.startsWith(">"); }

// Returns {nodes, outline}. `open(target, wiki)` gives the address of a note inside this page, or "".
export function render(text, open, depth = 0) {
  const lines = String(text).replace(/\r\n?/g, "\n").split("\n");
  const nodes = [];
  const outline = [];
  const used = new Map();
  let at = 0;
  while (at < lines.length) {
    const line = lines[at];
    if (!line.trim()) { at += 1; continue; }
    const fence = FENCE.exec(line);
    if (fence) {
      const body = [];
      for (at += 1; at < lines.length && !lines[at].trim().startsWith(fence[1]); at += 1) body.push(lines[at]);
      at += 1;
      nodes.push(el("pre", { tabindex: 0 }, el("code", {}, body.join("\n"))));
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      const level = heading[1].length;
      const words = inline(heading[2].replace(/\s#+\s*$/, ""), open);
      const node = el(`h${Math.min(level + 1, 6)}`, {}, words);
      const base = slug(node.textContent) || "section";
      const seen = used.get(base) ?? 0;
      used.set(base, seen + 1);
      node.id = `s-${base}${seen ? `-${seen}` : ""}`;
      outline.push({ level, text: node.textContent, id: node.id });
      nodes.push(node);
      at += 1; continue;
    }
    if (RULE.test(line)) { nodes.push(el("hr")); at += 1; continue; }
    if (line.startsWith(">")) {
      const body = [];
      for (; at < lines.length && lines[at].startsWith(">"); at += 1) body.push(lines[at].replace(/^>\s?/, ""));
      nodes.push(el("blockquote", {}, depth < MAX_DEPTH ? render(body.join("\n"), open, depth + 1).nodes : body.join("\n")));
      continue;
    }
    if (line.includes("|") && DIVIDER.test(lines[at + 1] ?? "") && (lines[at + 1] ?? "").includes("-")) {
      const head = cells(line);
      const rows = [];
      for (at += 2; at < lines.length && lines[at].includes("|"); at += 1) rows.push(cells(lines[at]));
      nodes.push(el("div.scroll", { tabindex: 0 }, el("table", {},
        el("thead", {}, el("tr", {}, head.map((cell) => el("th", {}, inline(cell, open))))),
        el("tbody", {}, rows.map((row) => el("tr", {}, head.map((_, n) => el("td", {}, inline(row[n] ?? "", open)))))))));
      continue;
    }
    if (LIST.test(line)) {
      const [node, next] = list(lines, at, open);
      nodes.push(node); at = next; continue;
    }
    const words = [line.trim()];
    for (at += 1; at < lines.length && !starts(lines[at]); at += 1) words.push(lines[at].trim());
    nodes.push(el("p", {}, inline(words.join(" "), open)));
  }
  return { nodes, outline };
}
