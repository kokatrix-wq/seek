import {
  api,
  withProgress,
  on,
  esc,
  link,
  toast,
  modal,
  option,
  heading,
  query,
  formData,
  date,
  nothing,
} from "../api.js";
import { state, icon, updates } from "../state.js";

const quicks = {
  active: ["Actives", { status: "open" }],
  all: ["Toutes", {}],
  new: ["Non lues", { unread_only: true }],
  p1: ["Priorité 1", { priority_tier: 1 }],
  p2: ["Priorité 2", { priority_tier: 2 }],
  p3: ["Priorité 3", { priority_tier: 3 }],
  fav: ["Favoris", { favorites_only: true }],
  removed: [
    "Retirées récemment",
    { status: "removed", removed_within_days: 30 },
  ],
};
const statuses = {
  active: "Active",
  to_verify: "À vérifier",
  removed: "Retirée",
  reposted: "Republiée",
};
const sortOptions = [
  ["composite_score", "Score composite"],
  ["published_at", "Plus récentes"],
  ["distance_km", "Distance"],
  ["drive_time_min", "Trajet"],
  ["semantic_score", "Affinité"],
];
const smallInput = (k, t, type = "text") =>
  "<label>" +
  t +
  '<input type="' +
  type +
  '" ' +
  (type === "number" ? 'min="0" step="any"' : "") +
  ' name="' +
  k +
  '" value="' +
  esc(state.filters[k]) +
  '"></label>';
const checks = (k, t) =>
  '<label class="check"><input type="checkbox" name="' +
  k +
  '" ' +
  (state.filters[k] ? "checked" : "") +
  "> " +
  t +
  "</label>";

export async function radar(root, signal) {
  const home = state.settings.home_location ??= {};
  root.innerHTML =
    heading(
      "Radar d’offres",
      "Votre veille, des premières pistes aux annonces à suivre.",
      "<button data-import>" +
        icon("plus") +
        'Importer une offre</button><button class="primary" data-sync>' +
        icon("refresh") +
        "Synchroniser les offres</button><button data-clean>Nettoyer</button>",
    ) +
    '<section class="metrics" id="metrics" aria-label="Vue d’ensemble"></section><div class="card toolbar-panel"><div class="chips" id="quick"></div><form id="filters"><div class="tools"><label class="search">' +
    icon("search") +
    '<input name="q" value="' +
    esc(state.filters.q) +
    '" aria-label="Recherche plein texte" placeholder="Poste, entreprise, mot-clé…"></label><button type="button" id="more" aria-controls="advanced" aria-expanded="false">' +
    icon("sliders") +
    'Filtres</button><select name="sort_by" aria-label="Trier par">' +
    option(sortOptions, state.filters.sort_by) +
    '</select><button type="submit">Rechercher</button></div><div hidden class="fields lower" id="advanced">' +
    smallInput("max_distance_km", "Distance max. (km)", "number") +
    smallInput("max_drive_min", "Trajet max. (min)", "number") +
    smallInput("contract_type", "Type de contrat") +
    smallInput("min_salary", "Salaire min.", "number") +
    smallInput("min_score", "Score min.", "number") +
    '<label>Mode de travail<input name="remote" value="' +
    esc(state.filters.remote) +
    '"></label><label>Ancienneté<select name="max_age_days">' +
    option(
      [
        ["", "Toutes"],
        [2, "48 heures"],
        [7, "7 jours"],
        [30, "30 jours"],
      ],
      state.filters.max_age_days,
    ) +
    '</select></label><label>Priorité<select name="priority_tier">' +
    option(
      [
        ["", "Toutes"],
        [1, "Priorité 1"],
        [2, "Priorité 2"],
        [3, "Priorité 3"],
      ],
      state.filters.priority_tier,
    ) +
    "</select></label>" +
    checks("include_hidden", "Inclure les masquées") +
    checks("unread_only", "Non lues uniquement") +
    checks("favorites_only", "Favoris uniquement") +
    '<button type="button" data-reset>Réinitialiser</button></div></form><div id="run" role="status"></div></div><div class="split"><section class="card"><div class="section-head"><h2>Offres repérées</h2><span class="badge" id="total"></span></div><div id="results"></div><div id="pager"></div></section><section id="detail" class="card"></section></div><div class="keyhelp"><kbd>J</kbd> / <kbd>K</kbd> Parcourir　 <kbd>S</kbd> Favori　 <kbd>X</kbd> Masquer　 <kbd>B</kbd> Exclure l’entreprise　 <kbd>C</kbd> Suivre</div>';
  const el = (s) => root.querySelector(s);
  const filterForm = el("#filters"), searchButton = filterForm.querySelector('[type="submit"]');
  function readFilters() {
    const values = Object.fromEntries(Object.entries(formData(filterForm)).filter(([, v]) => v !== ""));
    if (values.sort_by === sortOptions[0][0]) delete values.sort_by;
    for (const checkbox of filterForm.querySelectorAll("input[type=checkbox]:checked"))
      values[checkbox.name] = true;
    return values;
  }
  function updateSearchButton() {
    const draft = readFilters();
    const changed = Object.keys({...draft, ...state.filters}).some(k => draft[k] !== state.filters[k]);
    searchButton.textContent = changed ? "Rafraîchir" : "Rechercher";
    searchButton.classList.toggle("primary", changed);
    return changed;
  }
  function expandFilters(expanded) {
    el("#advanced").hidden = !expanded;
    el("#more").setAttribute("aria-expanded", String(expanded));
  }
  filterForm.addEventListener("input", updateSearchButton);
  filterForm.addEventListener("change", updateSearchButton);
  let rows = [],
    selected = null,
    sequence = 0,
    detailSequence = 0;
  function shortcuts() {
    el("#quick").innerHTML = Object.entries(quicks)
      .map(
        ([k, [t]]) =>
          '<button class="chip ' +
          (k === state.quick ? "active" : "") +
          '" data-key="' +
          k +
          '">' +
          t +
          "</button>",
      )
      .join("");
  }
  async function metrics() {
    const [active, unread, favs] = await Promise.all(
      [{ status: "open" }, { unread_only: true }, { favorites_only: true }].map(
        (f) => api("/offers?" + query({ ...f, page_size: 1 })),
      ),
    );
    el("#metrics").innerHTML =
      [
        ["Offres actives", active.total],
        ["À découvrir", unread.total],
        ["En favoris", favs.total],
      ]
        .map(
          ([t, n]) =>
            '<div class="metric"><small>' +
            t +
            "</small><strong>" +
            esc(n) +
            "</strong></div>",
        )
        .join("") +
      '<div class="metric radius"><small>' +
      icon("pin") +
      " " +
      esc(home.city || "Rayon de veille") +
      '</small><strong><span data-radius-value>' +
      esc(home.default_radius_km ?? 70) +
      '</span> <span class="unit">km</span></strong><button class="icon" data-radius title="Modifier le rayon" aria-label="Modifier le rayon">' +
      icon("edit") + '</button></div>';
  }
  function showRadius(value) {
    const metric = el("[data-radius-value]");
    if (metric) metric.textContent = value;
  }
  updates.addEventListener("message", ({data}) => {
    if (data.type === "radius") showRadius(data.radius);
    if (data.type === "abandoned") {
      const row = rows.find(o => o.id === data.id);
      if (row) { row.in_applications = false; list(); }
    }
  }, {signal});
  function editRadius() {
    const dialog = modal("Modifier le rayon de recherche",
      '<form class="stack"><label>Rayon autour du domicile (km)<input name="radius" type="number" min="1" max="3000" required></label><button class="primary">Enregistrer</button></form>');
    const input = dialog.querySelector("input");
    input.value = home.default_radius_km ?? 70;
    input.select();
    on(dialog.querySelector("form"), "submit", async e => {
      e.preventDefault();
      const saved = await api("/settings/home_location", "PUT", {default_radius_km: input.valueAsNumber});
      Object.assign(home, saved);
      showRadius(saved.default_radius_km);
      updates.postMessage({type: "radius", radius: saved.default_radius_km});
      dialog.close();
      toast("Rayon de recherche enregistré.");
    });
  }
  function list() {
    el("#results").innerHTML = rows.length
      ? '<div class="list">' +
        rows
          .map(
            (o) =>
              '<button class="offer-row ' +
              (o.id === selected?.id ? "selected" : "") +
              '" data-id="' +
              Number(o.id) +
              '"><small><span class="offer-meta">' +
              esc(o.company_name || "Entreprise non précisée") +
              '</span><span class="offer-marks">' +
              (o.is_favorite ? '<b aria-label="Favori" title="Favori">★</b>' : "") +
              (o.in_applications ? '<b aria-label="Dans Candidatures" title="Dans Candidatures">✓</b>' : "") +
              '</span>' +
              "</small><strong>" +
              esc(o.title) +
              '</strong><span><span class="offer-meta">' +
              esc(
                [o.location_city, o.contract_type].filter(Boolean).join(" · "),
              ) +
              '</span><time title="' + (o.published_at ? "Date de publication" : "Première détection dans Seek") + '">' +
              (o.published_at ? "" : "Vue le ") + esc(date(o.published_at || o.first_seen_at)) + '</time></span></button>',
          )
          .join("") +
        "</div>"
      : '<div class="empty-state"><div class="empty-illustration">' +
        icon("radar") +
        "</div><h3>Aucune offre dans cette vue</h3><p>Importez une annonce ou ajustez les filtres de recherche.</p><button data-import>" +
        icon("plus") +
        "Importer une offre</button></div>";
  }
  async function pick(id, mark = true) {
    const seq = ++detailSequence;
    if (!id) {
      selected = null;
      el("#detail").innerHTML =
        '<div class="section-head"><h2>Fiche de l’offre</h2></div><div class="empty-state"><div class="empty-illustration">' +
        icon("file") +
        "</div><p>Sélectionnez une offre pour consulter son descriptif et préparer votre dossier.</p></div>";
      return;
    }
    const o = await api("/offers/" + id);
    if (seq !== detailSequence || signal.aborted) return;
    selected = o;
    state.offerId = id;
    list();
    el("#detail").innerHTML =
      '<div class="stack"><div><div class="chips"><span class="badge green">' +
      esc(statuses[o.status] || o.status) +
      (o.status === "removed"
        ? " · " + esc(date(o.removed_at))
        : o.status === "reposted"
          ? " ×" + esc(o.repost_count)
          : "") +
      "</span>" +
      (o.priority_tier
        ? '<span class="badge">Priorité ' + esc(o.priority_tier) + "</span>"
        : "") +
      '</div><h2 class="detail-title">' +
      esc(o.title) +
      '</h2><p class="muted">' +
      esc([o.company_name, o.location_city].filter(Boolean).join(" · ")) +
      '</p></div><div class="chips">' +
      [
        o.contract_type,
        o.working_time,
        o.remote_policy,
        o.salary_raw,
        o.distance_km != null ? Math.round(o.distance_km) + " km" : null,
        o.drive_time_min != null ? o.drive_time_min + " min en voiture" : null,
      ]
        .filter(Boolean)
        .map((v) => '<span class="badge">' + esc(v) + "</span>")
        .join("") +
      '</div>' + (o.filter_report?.métier ?
        '<details><summary>Critères · '+esc(o.filter_report.métier)+'</summary>'+
        ["required","preferred"].flatMap(k=>Object.entries(o.filter_report[k]).map(([term,result])=>
          '<p>'+esc(k==="required"?"Exigé":"Souhaité")+' · '+esc(term)+' · '+esc(result)+'</p>')).join("")+'</details>' : "")+
      '<div class="actions"><button data-action="crm" class="primary">Suivre / Postuler</button><button data-action="favorite">' +
      icon("star") +
      (o.is_favorite ? "Retirer des favoris" : "Favori") +
      '</button><button data-action="hidden">' +
      (o.is_hidden ? "Réafficher" : "Masquer") +
      '</button></div><div class="actions"><a class="button" href="#dossier/' +
      Number(o.id) +
      '/letter">Générer une lettre</a><a class="button" href="#dossier/' +
      Number(o.id) +
      '/cv">Adapter mon CV</a></div><div class="divider"><h3>Description du poste</h3><p class="description">' +
      esc(o.description_full || "Description indisponible.") +
      '</p></div><div class="divider"><h3>Sources</h3>' +
      ((o.sources || [])
        .map((s) =>
          link(s.url)
            ? '<a class="valid-source" target="_blank" rel="noopener noreferrer" href="' +
              link(s.url) +
              '">' +
              esc(s.source_name) +
              " ↗</a>"
            : "<span>" + esc(s.source_name) + "</span>",
        )
        .join(" · ") || "—") +
      "</div></div>";
    if (mark && !o.is_read) {
      await api("/offers/" + id, "PATCH", { is_read: true });
      await metrics();
    }
  }
  async function refresh(id, search = null) {
    const seq = ++sequence,
      filters = {
        ...quicks[search?.quick ?? state.quick][1],
        ...(search?.filters ?? state.filters),
        page: search ? 1 : state.page,
        page_size: 20,
      };
    const data = await api("/offers?" + query(filters));
    if (seq !== sequence || signal.aborted) return;
    if (search) {
      state.filters = search.filters;
      state.quick = search.quick;
      state.page = 1;
      shortcuts();
      if (!updateSearchButton()) expandFilters(false);
    }
    if (state.page > 1 && !data.items.length) {
      state.page = 1;
      return refresh(id);
    }
    rows = data.items;
    el("#total").textContent = data.total;
    list();
    el("#pager").innerHTML =
      data.total > 20
        ? '<div class="pager"><button data-page="-1" ' +
          (state.page === 1 ? "disabled" : "") +
          ">Précédent</button><span>" +
          state.page +
          " / " +
          Math.ceil(data.total / 20) +
          '</span><button data-page="1" ' +
          (state.page * 20 >= data.total ? "disabled" : "") +
          ">Suivant</button></div>"
        : "";
    await pick(
      rows.find((o) => o.id === (id ?? selected?.id))?.id ?? rows[0]?.id,
      false,
    );
  }
  async function action(kind) {
    if (!selected) return;
    const o = selected;
    if (kind === "crm") {
      await api("/applications/" + o.id, "POST", {});
      await refresh(o.id);
      toast("Offre ajoutée aux candidatures.");
      return;
    }
    if (kind === "blacklist") {
      if (!o.company_name) {
        toast("Entreprise non renseignée.", true);
        return;
      }
      const d = modal(
        "Exclure cette entreprise",
        "<p>Masquer les annonces de " +
          esc(o.company_name) +
          ' dans le radar ?</p><button class="primary lower" id="confirm">Exclure l’entreprise</button>',
      );
      on(d.querySelector("#confirm"), "click", async () => {
        await api("/blacklist", "POST", {
          rule_type: "company",
          pattern: o.company_name,
        });
        d.close();
        await Promise.all([refresh(), metrics()]);
      });
      return;
    }
    const field = kind === "favorite" ? "is_favorite" : "is_hidden";
    await api("/offers/" + o.id, "PATCH", { [field]: !o[field] });
    await Promise.all([refresh(o.id), metrics()]);
  }
  function importOffer() {
    const d = modal(
      "Importer une offre",
      '<form class="stack" id="import"><label>URL de l’annonce<input type="url" name="url" placeholder="https://…"></label><label>Texte de l’annonce<textarea name="text" rows="6"></textarea></label><div class="fields"><label>Intitulé (facultatif)<input name="title"></label><label>Entreprise (facultatif)<input name="company_name"></label></div><button class="primary">Importer</button></form>',
    );
    on(d.querySelector("form"), "submit", async (e) => {
      e.preventDefault();
      const p = formData(e.currentTarget);
      if (!p.text.trim() && !p.url.trim())
        throw Error("Indiquez une URL ou collez le texte de l’annonce.");
      const result = await api(
        "/offers/import-" + (p.text.trim() ? "text" : "url"),
        "POST",
        Object.fromEntries(Object.entries(p).filter(([, v]) => v.trim())),
      );
      d.close();
      toast(result.duplicate ? "Offre déjà présente." : "Offre importée.");
      state.filters = {};
      state.quick = "all";
      state.page = 1;
      for (const input of el("#filters").elements) {
        if (input.tagName === "SELECT") input.selectedIndex = 0;
        if (input.tagName === "INPUT") {
          if (input.type === "checkbox") input.checked = false;
          else input.value = "";
        }
      }
      updateSearchButton();
      expandFilters(false);
      shortcuts();
      await Promise.all([refresh(result.id), metrics()]);
    });
  }
  async function monitorSync(run_id) {
    el("[data-sync]").disabled = true;
    try {
      while (!signal.aborted) {
        const r = await api("/offers/sync/" + run_id);
        el("#run").className = "progress-note";
        el("#run").textContent = ["running","pending","queued"].includes(r.status)
          ? (r.new_count || 0) + " offre(s) ajoutée(s)" : "";
        if (!["running", "pending", "queued"].includes(r.status)) {
          await Promise.all([refresh(), metrics()]);
          if (r.status === "failed") throw Error("La collecte a échoué. Consultez le détail dans le Radar.");
          return r.status === "partial" ? "Synchronisation partielle." : "Collecte terminée.";
        }
        await new Promise((resolve) => setTimeout(resolve, 1100));
      }
    } finally {
      el("#run").textContent = "";
      el("[data-sync]").disabled = false;
    }
  }
  function syncDialog() {
    const d = modal(
      "Synchroniser les offres",
      '<form class="stack"><label>Rayon autour du domicile (km)<input type="number" min="1" max="3000" name="radius_km" value="' +
        esc(home.default_radius_km ?? 70) +
        '" required></label>' +
        [
          ["france_travail_web", "France Travail (Web)"],
          ["france_travail", "France Travail (API) · habilitation requise"],
          ["indeed", "Indeed"],
          ["linkedin", "LinkedIn"],
          ["hellowork", "HelloWork"],
        ]
          .map(
            ([key, title]) =>
              '<label class="check"><input type="checkbox" name="source" value="' +
              key +
              '" ' +
              (key !== "france_travail" ? "checked" : "") +
              "> " +
              title +
              "</label>",
          )
          .join("") +
        '<details><summary>Options France Travail (Web)</summary><fieldset class="stack">' +
        '<label>Publication depuis<select name="freshness_days"><option value="3">3 jours</option><option value="7">7 jours</option><option selected value="14">14 jours</option><option value="31">31 jours</option></select></label>' +
        '<label>Maximum de nouvelles fiches à ouvrir<input name="max_details" type="number" min="1" max="200" value="80" required></label></fieldset></details>' +
        '<button class="primary">Lancer la collecte</button></form>',
    );
    const webSource = d.querySelector('input[value="france_travail_web"]');
    on(webSource, "change", () => {
      d.querySelector("fieldset").disabled = !webSource.checked;
    });
    on(d.querySelector("form"), "submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget),
        connectors = f.getAll("source");
      if (!connectors.length) throw Error("Choisissez une source.");
      d.close();
      await withProgress(root, "Synchronisation des offres en cours…", async () => {
        const { run_id } = await api("/offers/sync", "POST", {
          connectors,
          radius_km: Number(f.get("radius_km")),
          ...(webSource.checked && {
            freshness_days: Number(f.get("freshness_days")),
            max_details: Number(f.get("max_details")),
          }),
        });
        return monitorSync(run_id);
      });
    });
  }
  on(root, "click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.hasAttribute("data-import")) importOffer();
    else if (b.hasAttribute("data-radius")) editRadius();
    else if (b.hasAttribute("data-clean")) {
      const dialog = modal("Nettoyer le Radar", '<p>Toutes les offres seront retirées du Radar, favoris compris. Les dossiers de candidature et leurs documents seront conservés. Une prochaine collecte pourra retrouver les annonces actives.</p><button data-confirm>Nettoyer toutes les offres</button>');
      on(dialog.querySelector("[data-confirm]"),"click",async()=>{
        await api("/offers","DELETE"); dialog.close(); state.page=1;
        await Promise.all([refresh(),metrics()]); toast("Radar nettoyé.");
      });
    }
    else if (b.hasAttribute("data-sync")) syncDialog();
    else if (b.dataset.key) {
      state.quick = b.dataset.key;
      if (["p1", "p2", "p3"].includes(state.quick)) {
        delete state.filters.priority_tier;
        el('[name="priority_tier"]').value = "";
        updateSearchButton();
      }
      state.page = 1;
      shortcuts();
      await refresh();
    } else if (b.dataset.id) await pick(Number(b.dataset.id));
    else if (b.dataset.page) {
      state.page += Number(b.dataset.page);
      await refresh();
    } else if (b.dataset.action) await action(b.dataset.action);
    else if (b.id === "more") expandFilters(el("#advanced").hidden);
    else if (b.hasAttribute("data-reset")) {
      state.filters = {};
      state.quick = "active";
      state.page = 1;
      await radarReset();
    }
  });
  function radarReset() {
    window.dispatchEvent(new Event("hashchange"));
  }
  on(filterForm, "submit", async (e) => {
    e.preventDefault();
    const filters = readFilters();
    const quick = filters.priority_tier && ["p1", "p2", "p3"].includes(state.quick) ? "all" : state.quick;
    await refresh(null, {filters, quick});
  });
  on(
    window,
    "keydown",
    async (e) => {
      if (
        e.repeat ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        document.querySelector("dialog[open]") ||
        e.target.closest?.("input,textarea,select,[contenteditable]")
      )
        return;
      const key = e.key.toLowerCase(),
        i = rows.findIndex((o) => o.id === selected?.id);
      if (key === "j" || key === "k") {
        e.preventDefault();
        await pick(
          rows[
            Math.min(rows.length - 1, Math.max(0, i + (key === "j" ? 1 : -1)))
          ]?.id,
        );
      } else if ({ s: 1, x: 1, b: 1, c: 1 }[key]) {
        e.preventDefault();
        await action(
          { s: "favorite", x: "hidden", b: "blacklist", c: "crm" }[key],
        );
      }
    },
    { signal },
  );
  shortcuts();
  await Promise.all([refresh(), metrics()]);
  const active = await api("/offers/sync-active");
  if (active?.run_id && !signal.aborted && !el("[data-sync]").disabled) {
    await withProgress(root, "Synchronisation des offres en cours…", () => monitorSync(active.run_id));
  }
}
