import {
  api,
  withProgress,
  on,
  esc,
  toast,
  heading,
  modal,
  option,
  formData,
  nothing,
} from "../api.js";
import { icon } from "../state.js";
const tiers = [
  [1, "Cœur de cible"],
  [2, "Transférables"],
  [3, "Ouvertures"],
];
function criteria(row, key) {
  const raw = row[key] ?? row[key + "_json"] ?? [];
  return Array.isArray(raw) ? raw : JSON.parse(raw);
}
export function romeDialog() {
  const d = modal(
    "Mettre à jour le référentiel ROME",
    '<form class="stack"><p class="muted">Synchronisez le référentiel France Travail ou importez un fichier local CSV ou JSON.</p><label>Fichier local (facultatif)<input type="file" name="file" accept=".csv,.json"></label><button class="primary">Mettre à jour</button></form>',
  );
  on(d.querySelector("form"), "submit", async (e) => {
    e.preventDefault();
    const file = e.currentTarget.elements.file.files[0];
    const form = new FormData();
    if (file) form.append("file", file);
    await api("/jobs/sync-rome", "POST", file ? form : undefined);
    d.close();
    toast("Référentiel mis à jour.");
  });
}
export async function jobs(root) {
  root.innerHTML =
    heading(
      "Métiers compatibles",
      "Choisissez les métiers à inclure dans la collecte d’offres.",
      "<button data-add>" +
        icon("plus") +
        'Ajouter un métier</button><button type="button" data-discover class="primary">' +
        icon("layers") +
        "Analyser mon profil</button>",
    ) +
    '<div class="section-head"><h2>Priorités de recherche</h2></div><div class="cols" id="tiers"></div>';
  const el = (s) => root.querySelector(s);
  async function load() {
    const rows = await api("/jobs");
    el("#tiers").innerHTML = tiers
      .map(([n, t]) => {
        const cards = rows.filter((x) => x.priority_tier === n);
        return (
          '<section class="card"><div class="section-head"><span class="badge ' +
          ["", "green", "blue", "orange"][n] +
          '">Priorité ' +
          n +
          '</span><span class="muted">' +
          cards.length +
          "</span></div><h2>" +
          t +
          "</h2>" +
          cards
            .map(
              (x) =>
                '<article class="entry stack"><div class="section-head"><span class="badge">' +
                esc(x.rome_code || "Métier personnalisé") +
                '</span><label class="check"><input type="checkbox" data-select="' +
                Number(x.id) +
                '" ' +
                (x.is_selected ? "checked" : "") +
                "> Suivi</label></div><h3>" +
                esc(x.title) +
                "</h3><div><small>" +
                Math.round(x.match_score || 0) +
                ' % de correspondance</small><progress max="100" value="' +
                Number(x.match_score || 0) +
                '"></progress></div><small>' + (x.custom ? "Priorité choisie manuellement" :
                  Object.keys(x.proofs||{}).length+" / "+criteria(x,"criteria_met").length+
                  " critères retenus reliés au profil · "+(x.match_score>=80?"seuil P1 : 80 %":x.match_score>=55?"seuil P2 : 55 %":"seuil P3 : 35 %")) +
                '</small><p class="small">' +
                esc(x.rationale) +
                '</p><div class="chips">' +
                criteria(x, "criteria_met")
                  .map(
                    (v) => x.proofs?.[v] ? '<details><summary>✓ ' + esc(v) +
                      '</summary><small>'+esc(x.proofs[v].field)+'</small><blockquote>'+
                      esc(x.proofs[v].quote)+'</blockquote></details>' :
                      '<button type="button" class="badge" data-proof="'+Number(x.id)+'" data-criterion="'+esc(v)+'">Relier au profil · '+esc(v)+'</button>',
                  )
                  .join("") +
                criteria(x, "criteria_missing")
                  .map(
                    (v) =>
                      '<span class="badge orange">À confirmer · ' +
                      esc(v) +
                      "</span>",
                  )
                  .join("") +
                '</div><a href="#studio">Vérifier ou corriger mon profil</a>' +
                '<details><summary>Critères de collecte du métier</summary><form class="stack" data-rules="'+Number(x.id)+'"><p class="small">Une expression par ligne, par exemple « permis B », « travail de nuit » ou « télétravail ». Une exigence non mentionnée écarte l’offre. Une préférence mentionnée améliore son classement.</p><label>Mentions exigées<textarea name="required">'+esc((x.required||[]).join("\n"))+'</textarea></label><label>Mentions souhaitées<textarea name="preferred">'+esc((x.preferred||[]).join("\n"))+'</textarea></label><button>Enregistrer les critères</button></form></details>' +
                (x.definition || x.acces_metier || x.competences?.length
                  ? '<details><summary>Consulter la fiche ROME ' + esc(x.rome_code) +
                    '</summary><p>' + esc(x.definition) + '</p><h4>Accès au métier</h4><p>' +
                    esc(x.acces_metier) + '</p><h4>Compétences</h4><ul>' +
                    x.competences.map((c) => "<li>" + esc(c) + "</li>").join("") + "</ul></details>"
                  : "") +
                '<label>Priorité<select data-tier="' +
                Number(x.id) +
                '">' +
                option(tiers, x.priority_tier) +
                "</select></label></article>",
            )
            .join("") +
          (cards.length ? "" : nothing("Aucun métier dans cette priorité.")) +
          "</section>"
        );
      })
      .join("");
  }
  on(el("[data-discover]"), "click", async () => {
    await withProgress(root, "Analyse du profil en cours…", async () => {
      const result = await api("/jobs/discover", "POST");
      await load();
      return "Analyse terminée · " + result.length + " métier(s) compatible(s)." +
        (result.romeSample ? " Archive ROME indisponible : analyse sur le catalogue local limité." : "");
    });
  });
  on(el("[data-add]"), "click", () => {
    const d = modal(
      "Ajouter un métier",
      '<form class="stack"><label>Intitulé<input name="title" required></label><label>Code ROME (facultatif)<input name="rome_code"></label><label>Priorité<select name="priority_tier">' +
        option(tiers, 1) +
        '</select></label><button class="primary">Ajouter</button></form>',
    );
    on(d.querySelector("form"), "submit", async (e) => {
      e.preventDefault();
      const f = formData(e.currentTarget);
      await api("/jobs/custom", "POST", {
        ...f,
        priority_tier: Number(f.priority_tier),
      });
      d.close();
      await load();
    });
  });
  on(el("#tiers"),"click",e=>{
    const b=e.target.closest("[data-proof]");
    if (!b) return;
    const d=modal("Justifier ce critère",'<form class="stack"><p>'+esc(b.dataset.criterion)+'</p><label>Extrait exact du profil maître<textarea required name="quote"></textarea></label><button>Vérifier et relier</button></form>');
    on(d.querySelector("form"),"submit",async ev=>{
      ev.preventDefault();
      await api("/jobs/"+b.dataset.proof+"/proof","PUT",{criterion:b.dataset.criterion,quote:ev.currentTarget.elements.quote.value.trim()});
      d.close(); await load();
    });
  });
  on(el("#tiers"),"submit",async e=>{
    const form=e.target.closest("[data-rules]");
    if (!form) return;
    e.preventDefault();
    const fields = Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,v.split("\n").map(t=>t.trim()).filter(Boolean)]));
    await api("/jobs/"+form.dataset.rules+"/filters","PUT",fields);
    toast("Critères enregistrés pour la prochaine collecte.");
  });
  on(el("#tiers"), "change", async (e) => {
    const field = e.target;
    if (field.dataset.select || field.dataset.tier) {
      try {
        await api(
          "/jobs/" + (field.dataset.select || field.dataset.tier),
          "PATCH",
          field.dataset.select
            ? { is_selected: field.checked }
            : { priority_tier: Number(field.value) },
        );
      } finally {
        await load();
      }
    }
  });
  await load();
}
