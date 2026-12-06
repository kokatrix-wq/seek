import {saveCV} from "./cv_library.js";
import {
  api,
  on,
  esc,
  heading,
  offerLink,
  toast,
  formData,
  frame,
  pdf,
  date,
  option,
  nothing,
} from "../api.js";
import { state, updates } from "../state.js";
export async function dossier(root, signal) {
  const followed = await api("/applications?active_only=true");
  const direct = /^#dossier\/(\d+)/.exec(location.hash);
  const id = direct ? Number(direct[1]) : followed.find(x => x.offer_id === state.offerId)?.offer_id || followed[0]?.offer_id;
  updates.addEventListener("message", ({data}) => {
    if (data.type !== "abandoned") return;
    const index = followed.findIndex(x => x.offer_id === data.id);
    if (index >= 0) followed.splice(index, 1);
    if (id === data.id) {
      const currentTab = root.querySelector("[data-tab].active")?.dataset.tab ?? location.hash.split("/")[2];
      const next = followed.length ? "#dossier/" + followed[0].offer_id + (currentTab === "cv" ? "/cv" : "") : "#dossier";
      if (location.hash === next) window.dispatchEvent(new Event("hashchange"));
      else location.replace(next);
    } else {
      root.querySelector('[data-offer] option[value="' + data.id + '"]')?.remove();
    }
  }, {signal});
  if (!id) {
    root.innerHTML = heading("Atelier dossier","Aucune offre suivie.") + '<p>Ajoutez une offre aux candidatures depuis le <a href="#radar">Radar</a>.</p>';
    return;
  }
  const o = await api("/offers/" + id);
  const picker = '<label>Offre dans Candidatures<select data-offer>' +
    option([...(direct && !followed.some(x=>x.offer_id===id) ? [["","Offre ouverte depuis le Radar"]] : []),
      ...followed.map(x=>[x.offer_id,[x.title,x.company_name].filter(Boolean).join(" · ")])],id) + '</select></label>';
  let tab = location.hash.endsWith("/cv") ? "cv" : "letter",
    docs = [],
    current;
  root.innerHTML =
    heading(
      "Atelier dossier",
      [o.title, o.company_name].filter(Boolean).join(" · "),
      picker + offerLink(o.sources),
    ) +
    '<div class="tabs"><button data-tab="letter">Lettre de motivation</button><button data-tab="cv">CV adapté</button></div><div class="section-grid"><article class="card stack" id="controls"></article><article class="card preview"><div class="section-head"><h2>Aperçu du document</h2><button id="download" hidden>Exporter PDF A4</button></div><div id="preview"></div></article></div>';
  const el = (s) => root.querySelector(s);
  on(el("[data-offer]"),"change", e => { location.hash = "dossier/"+Number(e.target.value); });
  on(el("#download"), "click", () => pdf(current.id));
  function render() {
    root
      .querySelectorAll("[data-tab]")
      .forEach((x) => x.classList.toggle("active", x.dataset.tab === tab));
    const letter = tab === "letter",
      archive = docs
        .filter((x) => x.doc_type === (letter ? "cover_letter" : "cv_tailored"))
        .sort((a, b) => b.id - a.id);
    el("#controls").innerHTML =
      (letter
        ? '<h2>Rédiger la lettre</h2><form class="stack" id="generate"><label>Ton<select name="tone">' +
          option(
            [
              ["sobre", "Sobre"],
              ["direct", "Direct"],
              ["reconversion", "Reconversion"],
            ],
            "sobre",
          ) +
          '</select></label><label>Maximum de caractères du corps de lettre (facultatif, espaces compris)<input type="number" min="1" step="1" name="max_characters"></label><label>Angle à privilégier (facultatif)<textarea name="custom_angle"></textarea></label><button class="primary">Générer la lettre</button></form>'
        : '<h2>Adapter mon CV</h2><p class="muted">L’intitulé, les compétences et l’ordre des expériences sont ajustés à cette offre à partir du profil maître.</p><form id="generate"><button class="primary">Générer le CV adapté</button></form>') +
      '<div class="divider stack"><h3>Versions archivées</h3>' +
      (archive.length
        ? '<label>Document<select id="archive">' +
          option(
            archive.map((x) => [
              x.id,
              (x.title || "Version") +
                " · " +
                date(x.created_at) +
                " · n° " +
                x.id,
            ]),
            current?.id,
          ) +
          "</select></label>"
        : nothing("Aucune version archivée pour cette offre.")) +
      "</div>" +
      (current && letter
        ? '<form class="stack" id="edit"><label>Texte de la lettre<textarea rows="13" name="text" required>' +
          esc(current.plain_text) +
          '</textarea></label><div class="actions"><button>Enregistrer le texte</button><button data-copy type="button">Copier le texte</button></div></form>'
        : "") +
      (current && !letter
        ? '<div><h3>Notes d’optimisation</h3><ul class="audit">' +
          (current.audit_notes || [])
            .map((v) => "<li>" + esc(v) + "</li>")
            .join("") +
          "</ul></div>"
        : "");
    if (current && !letter) {
      el("#controls").insertAdjacentHTML("beforeend", '<button data-save-cv>Sauvegarder dans la CVthèque</button>');
      on(el("[data-save-cv]"),"click",()=>saveCV(current.id,current.title));
    }
    el("#download").hidden = !current;
    el("#preview").innerHTML = current
      ? frame(current.id)
      : nothing("Le document généré apparaîtra ici.");
    on(el("#generate"), "submit", async (e) => {
      e.preventDefault();
      const options = letter ? formData(e.currentTarget) : {};
      if (!options.max_characters) delete options.max_characters;
      const gen = await api(
        letter ? "/letters/generate/" + id : "/cv/tailor/" + id,
        "POST",
        options,
      );
      await load(gen.id);
      toast("Document archivé dans le dossier.");
    });
    on(el("#archive"), "change", (e) => load(Number(e.target.value)));
    on(el("#edit"), "submit", async (e) => {
      e.preventDefault();
      await api(
        "/documents/" + current.id + "/text",
        "PUT",
        formData(e.currentTarget),
      );
      await load(current.id);
      toast("Texte enregistré.");
    });
    on(el("[data-copy]"), "click", async () => {
      await navigator.clipboard.writeText(el("[name=text]").value);
      toast("Texte copié.");
    });
  }
  let counter = 0;
  async function load(docId) {
    const seq = ++counter;
    const all = await api("/documents");
    if (seq !== counter) return;
    docs = all.filter((x) => x.offer_id === id);
    const d =
      docId ||
      Math.max(
        0,
        ...docs
          .filter(
            (x) =>
              x.doc_type ===
              (tab === "letter" ? "cover_letter" : "cv_tailored"),
          )
          .map((x) => x.id),
      );
    const document = d ? await api("/documents/" + d) : null;
    if (seq !== counter) return;
    current = document;
    render();
  }
  root.querySelectorAll("[data-tab]").forEach((x) =>
    on(x, "click", async () => {
      tab = x.dataset.tab;
      await load();
    }),
  );
  await load();
}
