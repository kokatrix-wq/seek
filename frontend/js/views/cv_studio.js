import {
  api,
  withProgress,
  on,
  esc,
  toast,
  heading,
  frame,
  pdf,
  date,
  formData,
  nothing,
} from "../api.js";
import { icon } from "../state.js";
import {designFields} from "./cv_design.js";
import {library, saveCV, studioTabs} from "./cv_library.js";
const single = {
  name: "Prénom et nom",
  title: "Titre professionnel",
  contact: "Coordonnées",
  summary: "Accroche",
  detected_sector: "Secteur",
  seniority_level: "Niveau d’expérience",
  recommended_architecture: "Architecture recommandée",
  recommended_palette: "Couleur recommandée",
  recommended_svg_motif_theme: "Motif recommandé",
};
const arrays = {
  skills: "Compétences",
  education: "Formations",
  licenses: "Permis et habilitations",
  tools: "Outils",
  languages: "Langues",
  interests: "Centres d’intérêt",
  ats_keywords: "Mots-clés ATS",
};
const drawings = [
  "M3 16h26",
  "M2 14h10l4-8h14M5 22h13l5-8h8",
  "M2 20q4-18 12-10t16-5",
  "M4 23Q5 5 29 3Q27 24 4 23L24 8",
  "M1 15h8l3-10 5 18 4-10h10",
  "M3 23V5h22v18zM9 10h10v7H9z",
  "M3 4v19h26M7 16l7-6 5 3 8-8",
  "M3 5h24M3 10h16M3 15h24M3 20h18",
  "M1 7Q8 1 16 7T31 7M1 14Q8 8 16 14T31 14M1 21Q8 15 16 21T31 21",
  "M1 13l8-8 8 8-8 8ZM15 13l8-8 8 8-8 8Z",
];
const lines = (v) =>
  String(v || "")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
const textList = (a) =>
  (a || [])
    .map((v) => (typeof v === "string" ? v : JSON.stringify(v)))
    .join("\n");
function experience(x = {}) {
  return (
    '<div class="entry fields experience"><label>Poste<input name="title" value="' +
    esc(x.title) +
    '"></label><label>Organisation<input name="organization" value="' +
    esc(x.organization) +
    '"></label><label>Dates<input name="dates" value="' +
    esc(x.dates) +
    '"></label><label class="wide">Réalisations (une par ligne)<textarea name="bullets">' +
    esc(textList(x.bullets)) +
    '</textarea></label><button type="button" data-remove-exp>Retirer cette expérience</button></div>'
  );
}
export async function studio(root) {
  const head = heading("Studio CV", "De vos fichiers sources à un CV A4 prêt à envoyer.") + studioTabs(location.hash === "#studio/library");
  if (location.hash === "#studio/library") {
    root.innerHTML = head;
    return library(root);
  }
  root.innerHTML =
    head +
    '<div class="section-grid"><article class="stack"><div class="card stack"><div class="section-head"><h2>Documents sources</h2>' +
    icon("folder") +
    '</div><label class="drop">Déposer ou sélectionner des fichiers<input type="file" id="upload" multiple accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"><small>PDF, Word, texte, Markdown et images</small></label><div id="sources" class="stack"></div><button type="button" id="extract" class="primary">Fusionner & auditer</button></div><div class="card stack"><h2>Profil maître</h2><div id="profile"></div></div></article><article class="stack"><div class="card stack"><h2>Mise en page du CV</h2><form id="generation" class="fields">' + designFields() +
    '<span id="motif-preview"></span><label class="wide">Poste ciblé (facultatif)<input name="target_role"></label><div class="wide cv-save-actions"><button class="primary">Générer le CV A4</button><button type="button" id="save-cv" disabled>Sauvegarder</button></div></form></div><div class="card preview"><div class="section-head"><h2>Aperçu A4</h2><button id="export" hidden>Exporter PDF</button></div><div id="preview"></div></div></article></div>';
  const el = (s) => root.querySelector(s);
  let master = {},
    current = null;
  async function sourceList() {
    const sources = await api("/cv/sources");
    el("#sources").innerHTML = sources.length
      ? sources
          .map(
            (x) =>
              '<div class="file-row"><span>' +
              esc(x.filename) +
              '</span><button aria-label="Retirer ' +
              esc(x.filename) +
              '" data-source="' +
              Number(x.id) +
              '">Retirer</button></div>',
          )
          .join("")
      : nothing("Aucun fichier déposé.");
  }
  async function upload(files) {
    if (!files.length) return;
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    await api("/cv/upload", "POST", fd);
    await sourceList();
    el("#upload").value = "";
    toast("Sources enregistrées.");
  }
  on(el("#upload"), "change", (e) => upload(e.target.files));
  const drop = el(".drop");
  drop.ondragover = (e) => {
    e.preventDefault();
    drop.classList.add("hover");
  };
  drop.ondragleave = () => drop.classList.remove("hover");
  on(drop, "drop", async (e) => {
    e.preventDefault();
    drop.classList.remove("hover");
    await upload(e.dataTransfer.files);
  });
  on(el("#sources"), "click", async (e) => {
    const b = e.target.closest("[data-source]");
    if (!b) return;
    await api("/cv/sources/" + b.dataset.source, "DELETE");
    await sourceList();
  });
  function editor(data = {}) {
    master = data.profile || {};
    const audits = data.audit_notes || [];
    el("#profile").innerHTML =
      '<form class="stack" id="editor"><div class="fields">' +
      Object.entries(single)
        .map(([k, t]) =>
          k === "summary"
            ? '<label class="wide">' +
              t +
              '<textarea name="' +
              k +
              '">' +
              esc(master[k]) +
              "</textarea></label>"
            : "<label>" +
              t +
              '<input name="' +
              k +
              '" value="' +
              esc(master[k]) +
              '"></label>',
        )
        .join("") +
      "</div><details><summary>Expériences (" +
      (master.experience || []).length +
      ')</summary><div id="exps">' +
      (master.experience || []).map(experience).join("") +
      '</div><button class="lower" type="button" data-add-exp>Ajouter une expérience</button></details><details><summary>Compétences, formations et rubriques</summary><div class="fields">' +
      Object.entries(arrays)
        .map(
          ([k, t]) =>
            "<label>" +
            t +
            ' (une par ligne)<textarea name="' +
            k +
            '">' +
            esc(textList(master[k])) +
            "</textarea></label>",
        )
        .join("") +
      "</div></details><details><summary>Notes d’audit (" +
      audits.length +
      ')</summary><ul class="audit">' +
      audits
        .map(
          (a) =>
            "<li>" +
            esc(typeof a === "string" ? a : JSON.stringify(a)) +
            "</li>",
        )
        .join("") +
      "</ul></details><button>Enregistrer le profil</button></form>";
    on(el("[data-add-exp]"), "click", () =>
      el("#exps").insertAdjacentHTML("beforeend", experience()),
    );
    on(el("#exps"), "click", (e) => {
      if (e.target.hasAttribute("data-remove-exp"))
        e.target.closest(".experience").remove();
    });
    on(el("#editor"), "submit", async (e) => {
      e.preventDefault();
      const p = { ...master };
      for (const k of Object.keys(single))
        p[k] = el('#editor [name="' + k + '"]').value.trim();
      for (const k of Object.keys(arrays))
        p[k] = lines(el('#editor [name="' + k + '"]').value);
      p.experience = [...el("#exps").children].map((row) =>
        Object.fromEntries(
          [...row.querySelectorAll("input,textarea")].map((f) => [
            f.name,
            f.name === "bullets" ? lines(f.value) : f.value.trim(),
          ]),
        ),
      );
      await api("/cv/master-profile", "PUT", {
        profile: p,
        audit_notes: audits,
      });
      master = p;
      toast("Profil maître enregistré.");
    });
  }
  on(el("#extract"), "click", async () => {
    await withProgress(root, "Fusion et audit en cours…", async () => {
      const result = await api("/cv/extract-master-profile", "POST");
      editor(result.profile ? result : await api("/cv/master-profile"));
      return "Profil fusionné et audité.";
    });
  });
  function preview(doc) {
    current = doc?.id;
    el("#export").hidden = !current;
    el("#save-cv").disabled = !current;
    el("#preview").innerHTML = current
      ? frame(current)
      : "";
  }
  on(el("#generation"), "submit", async (e) => {
    e.preventDefault();
    const values = formData(e.currentTarget);
    values.motif_count = Number(values.motif_count);
    const doc = await api(
      "/cv/generate",
      "POST",
      Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "")),
    );
    preview(doc);
    sessionStorage.setItem("seek.studio.generated",String(doc.id));
    toast("CV généré et archivé.");
  });
  const motif = () => {
    const count = Number(el("[name=motif_count]").value),
      i = el("[name=svg_motif_key]").selectedIndex;
    el("#motif-preview").innerHTML = count
      ? '<svg viewBox="0 0 34 27" aria-label="Aperçu du motif" width="46" height="32"><path d="' +
        drawings[i] +
        '" fill="none" stroke="currentColor" stroke-width="1"/></svg>'
      : "";
  };
  el("[name=svg_motif_key]").onchange = motif;
  el("[name=motif_count]").onchange = motif;
  motif();
  on(el("#export"), "click", () => pdf(current));
  on(el("#save-cv"),"click",()=>saveCV(current,master.title));
  const [profile] = await Promise.all([
    api("/cv/master-profile").catch((err) => {
      if (/404|aucun profil|introuvable/i.test(err.message)) return {};
      throw err;
    }),
    sourceList(),
  ]);
  editor(profile || {});
  const generated = sessionStorage.getItem("seek.studio.generated");
  preview(generated ? {id:Number(generated)} : null);
}
