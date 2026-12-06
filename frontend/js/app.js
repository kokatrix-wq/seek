import { api, on, esc, toast } from "./api.js";
import { state, views, icon } from "./state.js";
import { radar } from "./views/offers_radar.js";
import { dossier } from "./views/offer_detail.js";
import { jobs } from "./views/target_jobs.js";
import { studio } from "./views/cv_studio.js";
import { crm } from "./views/crm_tracker.js";
import { settings } from "./views/settings_view.js";
import { logView } from "./views/console.js";
// Keep one connection per open application tab. A reload reconnects during the grace period.
let windowConnection;
let reconnectTimer;
function trackWindow() {
  const url = new URL("/desktop/window", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  windowConnection = socket;
  socket.onclose = event => {
    if (socket === windowConnection && event.code !== 1000 && event.code !== 1001) {
      reconnectTimer = setTimeout(trackWindow, 500);
    }
  };
}
window.addEventListener("pagehide", () => {
  clearTimeout(reconnectTimer);
  const socket = windowConnection;
  windowConnection = null;
  socket?.close();
});
window.addEventListener("pageshow", event => { if (event.persisted) trackWindow(); });
trackWindow();
const routes = { radar, jobs, studio, dossier, crm, settings, console: logView };
let controller;
async function render() {
  controller?.abort();
  controller = new AbortController();
  const [route, id] = location.hash.slice(1).split("/");
  const key = Object.hasOwn(routes, route) ? route : "radar";
  if (key === "dossier" && /^\d+$/.test(id)) state.offerId = Number(id);
  const title = views.find((v) => v[0] === key)[1];
  document.title = title + " · Seek";
  document.querySelector("#crumb").textContent = title;
  document.querySelector("#dialog").close();
  document.querySelector("#nav").innerHTML = views
    .map(
      ([k, t, i]) =>
        '<a href="#' +
        k +
        '" ' +
        (k === key ? 'aria-current="page"' : "") +
        ">" +
        icon(i) +
        "<span>" +
        t +
        "</span></a>",
    )
    .join("");
  const node = document.createElement("section");
  node.className = "view";
  node.innerHTML = '<p class="empty" role="status">Chargement…</p>';
  document.querySelector("#workspace").replaceChildren(node);
  try {
    await routes[key](node, controller.signal);
  } catch (err) {
    node.innerHTML =
      '<div class="card"><h2>Ouverture impossible</h2><p>' +
      esc(err.message) +
      "</p><button>Réessayer</button></div>";
    node.querySelector("button").onclick = render;
  }
}
document.querySelector("#theme").innerHTML = icon("theme");
on(document.querySelector("#theme"), "click", async () => {
  const theme =
    document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const config = { ...state.settings.ui_config, theme };
  await api("/settings/ui_config", "PUT", config);
  state.settings.ui_config = config;
  document.documentElement.dataset.theme = theme;
});
document.querySelector("#today").textContent = new Intl.DateTimeFormat(
  "fr-FR",
  { weekday: "long", day: "numeric", month: "long" },
).format(new Date());
try {
  state.settings = await api("/settings");
  document.documentElement.dataset.theme =
    state.settings.ui_config?.theme || "dark";
} catch (err) {
  toast(err.message, true);
}
window.addEventListener("hashchange", render);
render();
