// Talking to the daemon: who we are, one request path, and running a command.
// The rules are the core's (embed protocol v1, kdx ui guide): a token travels only as a header,
// a refused one is dropped and never sent again, the session cookie answers instead.
const KEY = "kdx-console-token";
let token = "";

export class Refused extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

function kept() {
  try {
    const record = JSON.parse(localStorage.getItem(KEY) || "null");
    if (record?.token && (!record.exp || record.exp > Date.now())) return record.token;
    return sessionStorage.getItem(KEY) || "";
  } catch { return ""; }
}

export function framed() {
  try { return window.parent !== window && window.parent.location.origin === location.origin; } catch { return false; }
}

function askHost() {
  return new Promise((resolve) => {
    const finish = (answer) => { removeEventListener("message", listen); clearTimeout(timer); resolve(answer); };
    const listen = (event) => {
      if (event.source !== window.parent || event.origin !== location.origin) return;
      if (event.data?.type === "kdx-embed-token") finish(typeof event.data.token === "string" ? event.data.token : "");
    };
    const timer = setTimeout(() => finish(""), 3000);
    addEventListener("message", listen);
    window.parent.postMessage({ type: "kdx-embed-ready" }, location.origin);
  });
}

export async function begin() {
  token = framed() ? await askHost() : "";
  token ||= kept();
}

export async function call(path, body) {
  const send = () => fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { ...(token ? { "X-Kdx-Token": token } : {}), ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
    credentials: "same-origin",
  });
  let response;
  try {
    response = await send();
    if (response.status === 401 && token) { token = ""; response = await send(); }
  } catch { throw new Refused(0, ""); }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Refused(response.status, String(answer.error || `HTTP ${response.status}`));
  return answer;
}

export async function whoami() {
  let me = await call("/api/v1/whoami");
  if (!me.name && token) { token = ""; me = await call("/api/v1/whoami"); }
  return me;
}

export async function signIn(name, password, remember) {
  await call("/api/v1/ui/password-login", { name, password, remember });
  token = "";
}

export async function signOut() {
  token = "";
  for (const store of ["localStorage", "sessionStorage"]) { try { window[store].removeItem(KEY); } catch { /* private mode */ } }
  await fetch("/api/v1/ui/session", { method: "DELETE", cache: "no-store", credentials: "same-origin" }).catch(() => null);
}

// Runs a command the way the terminal does and returns its typed envelope ({codes, data ...}).
export async function run(command, argv) {
  const answer = await call("/api/v1/rpc", { command, args: { argv: [...argv, "--json"] } });
  const text = String(answer.output ?? "");
  let envelope = {};
  try { envelope = JSON.parse(text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1)); } catch { /* plain text */ }
  return { exit: answer.exit_code ?? (answer.ok ? 0 : 1), envelope, text: text || String(answer.error ?? "") };
}
