// Pieces more than one view uses.
import { el, icon } from "./dom.js";
import { exact, t, when } from "./words.js";

// one colour per name, the same everywhere
export function face(name, small = false) {
  let sum = 7;
  for (const letter of name) sum = (sum * 31 + letter.codePointAt(0)) % 99991;
  const hue = (sum * 137) % 360;
  const parts = name.split(/[-_ .]+/).filter(Boolean);
  const letters = parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2);
  const node = el("span.face", { class: small ? "small" : "", "aria-hidden": "true" }, letters.toUpperCase());
  node.style.setProperty("--hue", hue);
  return node;
}
export const by = (name) => name && el("span.by", {}, face(name, true), name);
export const time = (value) => value ? el("time", { title: exact(value) }, when(value)) : null;
export const dot = () => el("span.dot", { "aria-hidden": "true" });

export function facts(...items) {
  return items.filter(Boolean).flatMap((item, at) => (at ? [dot(), item] : [item]));
}
export function nothing(name, title, more, action) {
  return el("div.nothing", {}, icon(name), el("h2", {}, title), more && el("p", {}, more), action);
}
// a note may repeat its own title as the first heading; the page already shows it
export function bodyOf(text, title) {
  const match = /^\s*#\s+(.+?)\s*(?:\n|$)/.exec(text);
  return match && match[1] === title ? text.slice(match[0].length) : text;
}
// for matching while typing: no case, no accents
export const loose = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
export const plain = (text) => text.replace(/(^|\s)[-*+] (\[[ xX]\] )?/g, "$1").replace(/[*`#>]+/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").trim();
export function folderName(path) { return path === "wiki" ? t("notes.top") : (path.split("/").pop() || path).replace(/_/g, " "); }
