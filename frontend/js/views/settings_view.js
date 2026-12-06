import {
  api,
  on,
  esc,
  toast,
  heading,
  option,
  formData,
  nothing,
} from "../api.js";
import { state, updates } from "../state.js";
import { romeDialog } from "./target_jobs.js";
const ruleTypes = [
  ["company", "Entreprise"],
  ["keyword_title", "Mot dans l’intitulé"],
  ["keyword_desc", "Mot dans la description"],
  ["contract", "Contrat"],
];
export async function settings(root, signal) {
  state.settings = await api("/settings");
  const cfg = state.settings;
  function field(k, name, title, type = "text", extra = "") {
    const val = cfg[k]?.[name] ?? "";
    return (
      "<label>" +
      title +
      '<input type="' +
      type +
      '" name="' +
      name +
      '" value="' +
      esc(val) +
      '" ' +
      extra +
      " " +
      (type === "password" ? 'autocomplete="new-password"' : "") +
      "></label>"
    );
  }
  function sel(k, name, title, items) {
    return (
      "<label>" +
      title +
      '<select name="' +
      name +
      '">' +
      option(items, cfg[k]?.[name]) +
      "</select></label>"
    );
  }
  function panel(k, title, html, actions = "") {
    return (
      '<section class="card stack"><h2>' +
      title +
      '</h2><form class="stack" data-config="' +
      k +
      '"><div class="fields">' +
      html +
      '</div><div class="actions"><button class="primary">Enregistrer</button>' +
      actions +
      "</div></form></section>"
    );
  }
  const h = "home_location",
    l = "llm_config",
    f = "france_travail_config",
    r = "routing_config",
    u = "ui_config";
  root.innerHTML =
    heading(
      "Paramètres",
      "Gérez vos connexions, votre périmètre de recherche et vos préférences.",
    ) +
    '<div class="cols"><div class="stack">' +
    panel(
      h,
      "Domicile et rayon",
      '<label class="wide">Adresse<input autocomplete="off" name="address" value="' +
        esc(cfg[h].address) +
        '" placeholder="Saisir une adresse ou une commune"></label><div class="wide list" id="addresses"></div>' +
        field(h, "city", "Commune") +
        field(h, "postal_code", "Code postal") +
        field(h, "insee_code", "Code INSEE") +
        field(
          h,
          "default_radius_km",
          "Rayon par défaut (km)",
          "number",
          'min="1" max="3000" required',
        ) +
        field(h, "lat", "Latitude", "number", 'min="-90" max="90" step="any"') +
        field(
          h,
          "lon",
          "Longitude",
          "number",
          'min="-180" max="180" step="any"',
        ),
    ) +
    panel(
      r,
      "Temps de trajet",
      sel(r, "provider", "Service", [
        ["osrm", "OSRM public"],
        ["openrouteservice", "OpenRouteService"],
      ]) + field(r, "ors_api_key", "Clé OpenRouteService", "password"),
    ) +
    panel(
      u,
      "Interface et suivi",
      sel(u, "theme", "Thème", [
        ["dark", "Sombre"],
        ["light", "Clair"],
      ]) +
        field(
          u,
          "ghosted_days",
          "Sans réponse après (jours)",
          "number",
          'min="1" max="730" required',
        ) +
        '<label class="check"><input type="checkbox" name="use_pywebview" ' +
        (cfg[u].use_pywebview ? "checked" : "") +
        "> Fenêtre desktop dédiée au démarrage</label>",
    ) +
    '</div><div class="stack">' +
    panel(
      l,
      "Modèle de langage",
      sel(l, "provider", "Fournisseur", [
        ["local", "Endpoint local"],
        ["gemini", "Google Gemini"],
        ["openai", "OpenAI"],
        ["anthropic", "Anthropic"],
      ]) +
        field(l, "model", "Identifiant du modèle") +
        field(l, "api_key", "Clé API", "password") +
        field(l, "base_url", "Adresse de l’endpoint local", "url") +
        '<p class="small muted wide">Un fournisseur distant reçoit le contenu utilisé pour générer vos documents. Un endpoint local traite vos données sur ce PC.</p>',
      '<button type="button" data-test="test-llm">Tester la connexion</button>',
    ) +
    panel(
      f,
      "France Travail",
      field(f, "client_id", "Client ID") +
        field(f, "client_secret", "Client Secret", "password") +
        '<p class="small muted wide">France Travail (Web) utilise Chromium sur votre PC pour chercher des offres sans clé. L’accès à l’API Offres d’emploi est restreint. Les organismes peuvent adresser une demande via le <a href="https://francetravail.io/contact" target="_blank" rel="noopener">formulaire France Travail</a>. Renseignez vos identifiants si votre application est habilitée. L’extension Seek, le collage dans le Radar et la mise à jour ROME fonctionnent sans ces identifiants.</p>',
      '<button data-test="test-france-travail" type="button">Tester la connexion</button><button type="button" id="rome">Mettre à jour ROME</button>',
    ) +
    '<section class="card stack"><h2>Sauvegarde SQLite</h2><p class="muted small">La copie contient les données de suivi et les identifiants enregistrés. Pour conserver aussi les fichiers sources et les PDF, sauvegardez le dossier data/ complet.</p><a class="button" href="/api/settings/backup" download>Télécharger app.db</a></section></div></div><section class="card stack lower"><h2>Règles de blacklist</h2><form id="rule" class="fields"><label>Type de règle<select name="rule_type">' +
    option(ruleTypes, "company") +
    '</select></label><label>Valeur à masquer<input name="pattern" required></label><button>Ajouter la règle</button></form><div id="rules"></div></section>';
  const el = (s) => root.querySelector(s);
  updates.addEventListener("message", ({data}) => {
    if (data.type === "radius") el("[name=default_radius_km]").value = data.radius;
  }, {signal});
  async function persist(form) {
    const vals = formData(form),
      k = form.dataset.config;
    form
      .querySelectorAll("input[type=number]")
      .forEach((x) => (vals[x.name] = x.value === "" ? null : Number(x.value)));
    form
      .querySelectorAll("input[type=checkbox]")
      .forEach((x) => (vals[x.name] = x.checked));
    state.settings[k] = await api("/settings/" + k, "PUT", vals);
    if (k === h) updates.postMessage({type: "radius", radius: state.settings[k].default_radius_km});
    form
      .querySelectorAll("input[type=password]")
      .forEach((x) => (x.value = state.settings[k][x.name] || ""));
    if (k === u) document.documentElement.dataset.theme = vals.theme;
  }
  root.querySelectorAll("form[data-config]").forEach((form) => {
    on(form, "submit", async (e) => {
      e.preventDefault();
      await persist(form);
      toast("Paramètres enregistrés.");
    });
  });
  root.querySelectorAll("[data-test]").forEach((b) =>
    on(b, "click", async () => {
      if (!b.form.reportValidity()) return;
      await persist(b.form);
      await api("/settings/" + b.dataset.test, "POST");
      toast("Connexion établie.");
    }),
  );
  on(el("#rome"), "click", romeDialog);
  let timer = 0,
    version = 0;
  const addr = el("[name=address]");
  addr.oninput = () => {
    clearTimeout(timer);
    const q = addr.value.trim(),
      v = ++version;
    el("#addresses").replaceChildren();
    if (q.length < 3) return;
    timer = setTimeout(async () => {
      try {
        const choices = await api(
          "/geo/autocomplete?q=" + encodeURIComponent(q),
        );
        if (v !== version || !root.isConnected) return;
        el("#addresses").innerHTML = choices
          .map(
            (x, i) =>
              '<button type="button" data-address="' +
              i +
              '">' +
              esc(x.address) +
              "</button>",
          )
          .join("");
        el("#addresses").onclick = (e) => {
          const b = e.target.closest("[data-address]");
          if (!b) return;
          const x = choices[b.dataset.address];
          for (const k of [
            "address",
            "city",
            "postal_code",
            "insee_code",
            "lat",
            "lon",
          ])
            addr.form.elements[k].value = x[k] ?? "";
          el("#addresses").replaceChildren();
        };
      } catch (err) {
        if (v === version && root.isConnected) toast(err.message, true);
      }
    }, 350);
  };
  async function rules() {
    const list = await api("/blacklist");
    el("#rules").innerHTML = list.length
      ? list
          .map(
            (x) =>
              '<div class="file-row"><span><span class="badge">' +
              esc(Object.fromEntries(ruleTypes)[x.rule_type]) +
              "</span> " +
              esc(x.pattern) +
              '</span><button data-remove="' +
              Number(x.id) +
              '">Retirer</button></div>',
          )
          .join("")
      : nothing("Aucune règle de masquage.");
  }
  on(el("#rules"), "click", async (e) => {
    const b = e.target.closest("[data-remove]");
    if (b) {
      await api("/blacklist/" + b.dataset.remove, "DELETE");
      await rules();
    }
  });
  on(el("#rule"), "submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    await api("/blacklist", "POST", formData(form));
    form.reset();
    await rules();
  });
  await rules();
}
