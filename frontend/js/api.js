function logClientError(event) {
  const view = location.hash.slice(1).split("/")[0] || "radar";
  fetch("/api/console/client", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({view, event})}).catch(() => {});
}
window.addEventListener("error", () => logClientError("Erreur JavaScript"));
window.addEventListener("unhandledrejection", () => logClientError("Promesse rejetée"));

export async function api(path, method = "GET", body) {
  const operations = [
    [/^\/cv\/tailor\//, "Génération du CV adapté"],
    [/^\/cv\/generate$/, "Génération du CV"],
    [/^\/letters\/generate\//, "Génération de la lettre"],
    [/\/export-pdf$/, "Export PDF"],
    [/^\/cv\/upload$/, "Import des documents"],
    [/^\/offers\/import-/, "Import de l’offre"],
    [/^\/jobs\/sync-rome$/, "Mise à jour du référentiel ROME"],
    [/^\/settings\/test-/, "Test de connexion"],
  ];
  const operation = operations.find(([pattern]) => pattern.test(path))?.[1];
  const view = document.querySelector("#workspace .view");
  const anchor = document.querySelector("dialog[open] h2") || view?.querySelector(".heading h1");
  let status;
  const begin = () => {
    if (!anchor?.isConnected) return;
    status = activity(anchor, (operation || "Traitement") + " en cours…");
  };
  const tracked = anchor && !/^\/(jobs\/discover|cv\/extract-master-profile|offers\/sync(?:\/|$)|console(?:\?|$))/.test(path);
  let timer;
  if (tracked && operation) begin();
  else if (tracked) timer = setTimeout(begin, 700);
  try {
    const data = await request(path, method, body);
    if (status && operation) finish(status, "success", operation + " · Terminé");
    else status?.remove();
    return data;
  } catch (error) {
    if (status) finish(status, "error", "Échec · " + error.message);
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

async function request(path, method, body) {
  const options = {
    method,
    cache: "no-store",
    headers: { Accept: "application/json" },
  };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch("/api" + path, options);
  } catch {
    throw Error("Connexion au serveur local impossible.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw Error(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((v) => v.msg).join(" · ")
          : "Erreur du serveur (" + response.status + ").",
    );
  }
  if (response.headers.get("X-Seek-Rome") === "sample")
    data.romeSample = true;
  return data;
}
function activity(title, label) {
  title.parentElement.querySelectorAll(".operation-status:not([data-state=busy])").forEach(el => el.remove());
  const status = document.createElement("div");
  status.className = "operation-status";
  status.setAttribute("role", "status");
  title.after(status);
  status.dataset.state = "busy";
  const bar = document.createElement("progress");
  bar.setAttribute("aria-label", label);
  status.replaceChildren(bar, label);
  return status;
}
function finish(status, state, message) {
  for (const other of status.parentElement?.querySelectorAll(".operation-status:not([data-state=busy])") || [])
    if (other !== status) other.remove();
  status.dataset.state = state;
  status.textContent = message;
  if (status.parentElement?.querySelector('.operation-status[data-state="busy"]')) {
    if (state === "error") toast(message, true);
    status.remove();
    return;
  }
  if (state === "success") setTimeout(() => status.remove(), 6000);
}
export async function withProgress(root, label, work) {
  const status = activity(root.querySelector(".heading h1"), label);
  try {
    const message = await work();
    finish(status, "success", message);
  } catch (error) {
    finish(status, "error", "Échec · " + error.message);
  }
}
export function esc(s) {
  return String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
}
export function link(s) {
  try {
    const u = new URL(s);
    return ["http:", "https:"].includes(u.protocol) ? esc(u.href) : "";
  } catch {
    return "";
  }
}
export function offerLink(sources, label = "Voir l’offre originale") {
  const sorted = [...(sources || [])].sort((a, b) =>
    Number(b.is_alive) - Number(a.is_alive) ||
    String(b.last_seen_at || "").localeCompare(String(a.last_seen_at || ""))
  );
  for (const source of sorted) {
    const href = link(source.url);
    if (href) return '<a class="valid-source" href="' + href +
      '" target="_blank" rel="noopener noreferrer" title="Ouvrir l’offre originale dans un nouvel onglet">' +
      esc(label) + ' ↗</a>';
  }
  return "";
}
export function query(data) {
  return new URLSearchParams(
    Object.entries(data).filter(
      ([, v]) => v !== "" && v != null && v !== false,
    ),
  ).toString();
}
export function toast(message, error = false) {
  const el = document.querySelector("#toast");
  (document.querySelector("dialog[open]") || document.body).append(el);
  el.textContent = message;
  el.className = error ? "show bad" : "show";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.className = ""), error ? 9000 : 3500);
}
export function on(el, event, fn, opts) {
  if (!el) return;
  el.addEventListener(
    event,
    async (e) => {
      const button =
        event === "submit"
          ? e.submitter
          : event === "click" && el.tagName === "BUTTON" && el.type !== "submit"
            ? el
            : null;
      if (button) button.disabled = true;
      try {
        await fn(e);
      } catch (err) {
        logClientError("Échec d’une opération");
        toast(err.message, true);
      } finally {
        if (button) button.disabled = false;
      }
    },
    opts,
  );
}
export function modal(title, content) {
  const d = document.querySelector("#dialog");
  d.querySelector("div").innerHTML =
    '<div class="section-head"><h2>' +
    esc(title) +
    '</h2><button class="icon close" aria-label="Fermer">×</button></div>' +
    content;
  d.querySelector(".close").onclick = () => d.close();
  if (!d.open) d.showModal();
  return d;
}
export function option(values, current) {
  return values
    .map(
      ([k, label]) =>
        '<option value="' +
        esc(k) +
        '" ' +
        (String(current) === String(k) ? "selected" : "") +
        ">" +
        esc(label) +
        "</option>",
    )
    .join("");
}
export function formData(form) {
  return Object.fromEntries(new FormData(form));
}
export function heading(title, sub, actions = "") {
  return (
    '<div class="heading"><div><h1>' +
    esc(title) +
    "</h1><p>" +
    esc(sub) +
    '</p></div><div class="actions">' +
    actions +
    "</div></div>"
  );
}
export function nothing(text) {
  return '<p class="empty">' + esc(text) + "</p>";
}
export function frame(id) {
  const url = "/api/documents/" + Number(id) + "/html";
  return (
    '<a class="full-preview" target="_blank" rel="noopener" href="' +
    url +
    '">Ouvrir l’aperçu en pleine largeur ↗</a>' +
    '<iframe sandbox="allow-scripts allow-modals" title="Aperçu A4" src="/api/documents/' +
    Number(id) +
    '/html"></iframe>'
  );
}
window.addEventListener("message", event => {
  if (event.data?.type !== "seek-paper-density") return;
  const density = event.data.density;
  if (!Number.isFinite(density) || density < 0 || density > 2) return;
  for (const frame of document.querySelectorAll("iframe[src^='/api/documents/']")) {
    if (frame.contentWindow === event.source) frame.dataset.density = String(density);
  }
});
export async function pdf(id) {
  const frame = document.querySelector('iframe[src="/api/documents/' + Number(id) + '/html"]');
  if (frame?.dataset.density !== undefined) {
    await withProgress(frame.closest(".view"), "Export du PDF ajusté en cours…", async () => {
      const response = await fetch("/api/documents/" + Number(id) + "/export-adjusted", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({density: Number(frame.dataset.density)}),
      });
      if (!response.ok) throw Error((await response.json()).detail || "Export PDF impossible.");
      const url = URL.createObjectURL(await response.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = "Seek-" + id + ".pdf";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      return "PDF ajusté exporté.";
    });
    return;
  }
  await api("/documents/" + id + "/export-pdf", "POST");
  const a = document.createElement("a");
  a.href = "/api/documents/" + id + "/pdf";
  a.download = "document-" + id + ".pdf";
  a.click();
  toast("PDF exporté.");
}
export function date(v) {
  if (!v) return "—";
  return new Intl.DateTimeFormat("fr-FR", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(new Date(v.length === 10 ? v + "T12:00:00" : v));
}
