import { state, updates } from "../state.js";
import {
  api,
  on,
  esc,
  toast,
  heading,
  offerLink,
  option,
  modal,
  pdf,
  formData,
  date,
  nothing,
} from "../api.js";
const stages = [
  ["shortlisted", "À approfondir"],
  ["ready", "Dossier prêt"],
  ["applied", "Postulée"],
  ["interview", "Entretien"],
  ["rejected", "Refusée"],
  ["ghosted", "Sans réponse"],
  ["offer", "Proposition reçue"],
];
const labels = {...Object.fromEntries(stages), abandoned: "Abandonnée"};
export async function crm(root, signal) {
  let rows = [];
  root.innerHTML =
    heading(
      "Candidatures",
      "Retrouvez les dossiers envoyés et les entretiens.",
    ) +
    '<div class="tools"><label>Rechercher<input id="crm-q" type="search" placeholder="Poste ou entreprise"></label><label>Étape<select id="stage">'+option([["","Toutes"],...stages],"")+'</select></label><label>Trier par<select id="crm-sort">'+option([["updated_at","Dernière activité"],["published_at","Date de publication"],["applied_at","Date de candidature"],["title","Poste"],["company_name","Entreprise"]],"updated_at")+'</select></label><label>Ordre<select id="direction"><option value="-1">Décroissant</option><option value="1">Croissant</option></select></label></div><div id="crm-list"></div>';
  const el = (s) => root.querySelector(s);
  function silence(row) {
    const days = state.settings.ui_config?.ghosted_days ?? 30;
    const elapsed =
      (Date.now() - new Date(row.applied_at).getTime()) / 86400000;
    return row.applied_at &&
      row.status === "applied" &&
      elapsed >= days
      ? '<small class="badge orange">Sans retour depuis ' +
          Math.floor(elapsed) +
          " j</small>"
      : "";
  }
  function render() {
    const q = el("#crm-q").value.trim().toLocaleLowerCase("fr");
    const stage = el("#stage").value, key = el("#crm-sort").value;
    const visible = rows.filter(x => (!stage || x.status===stage) &&
      [x.title,x.company_name].join(" ").toLocaleLowerCase("fr").includes(q));
    visible.sort((a,b) => {
      if (!a[key] || !b[key]) return Number(!a[key])-Number(!b[key]);
      return Number(el("#direction").value)*String(a[key]).localeCompare(String(b[key]),"fr");
    });
    el("#crm-list").innerHTML = '<div class="card table-wrap"><table><thead><tr><th>Offre</th><th>Entreprise</th><th>Étape</th><th>Publication</th><th>Candidature</th><th></th></tr></thead><tbody>' +
      visible.map(x => '<tr><td>'+(offerLink(x.sources, x.title) || esc(x.title))+'</td><td>'+esc(x.company_name)+'</td><td>'+esc(labels[x.status])+silence(x)+'</td><td>'+esc(date(x.published_at))+'</td><td>'+esc(date(x.applied_at))+'</td><td><button data-open="'+Number(x.offer_id)+'">Ouvrir</button> '+(x.abandoned ? "" : '<button data-abandon="'+Number(x.offer_id)+'">Abandonner</button>')+'</td></tr>').join("") +
      (visible.length ? "" : '<tr><td colspan="6">Aucune candidature pour ces filtres.</td></tr>') + '</tbody></table></div>';
  }
  async function load() {
    rows = await api("/applications?active_only=true");
    render();
  }
  function removeApplication(id) {
    rows = rows.filter(x => x.offer_id !== id);
    render();
  }
  updates.addEventListener("message", ({data}) => {
    if (data.type === "abandoned") removeApplication(data.id);
  }, {signal});
  on(el("#crm-q"),"input",render);
  for (const id of ["#stage","#crm-sort","#direction"]) on(el(id),"change",render);
  on(el("#crm-list"), "click", async (e) => {
    const abandon = e.target.closest("[data-abandon]");
    if (abandon) {
      const dialog = modal("Abandonner la candidature", '<p>La candidature restera dans l’historique.</p><button data-confirm>Confirmer l’abandon</button>');
      on(dialog.querySelector("[data-confirm]"),"click",async()=>{
        await api("/applications/"+abandon.dataset.abandon+"/abandon","POST");
        const id = Number(abandon.dataset.abandon);
        removeApplication(id);
        updates.postMessage({type: "abandoned", id});
        dialog.close();
      });
      return;
    }
    const b = e.target.closest("[data-open]");
    if (!b) return;
    const id = Number(b.dataset.open),
      x = rows.find((v) => v.offer_id === id);
    const [offer, docs] = await Promise.all([
      api("/offers/" + id),
      api("/documents"),
    ]);
    const history =
      x.history ??
      (typeof x.history_json === "string"
        ? JSON.parse(x.history_json || "[]")
        : x.history_json) ??
      [];
    const choices = (k) => [
      ["", "Aucun"],
      ...docs
        .filter((d) =>
          k === "cv"
            ? d.doc_type === "cv_master" ||
              (d.doc_type === "cv_tailored" && d.offer_id === id)
            : d.doc_type === "cover_letter" && d.offer_id === id,
        )
        .map((d) => [d.id, (d.title || "Document") + " · n° " + d.id]),
    ];
    const d = modal(
      x.title || "Candidature",
      '<form class="stack"><div class="fields"><label>Étape<select name="status">' +
        option(stages, x.status) +
        '</select></label><label>Postulée le<input type="date" name="applied_at" value="' +
        esc(x.applied_at?.slice(0, 10)) +
        '"></label><label>Canal<input name="channel" value="' +
        esc(x.channel) +
        '"></label></div><label>Contact<input name="contact_info" value="' +
        esc(x.contact_info) +
        '"></label><label>Notes<textarea name="notes">' +
        esc(x.notes) +
        '</textarea></label><label>CV associé<select name="cv_doc_id">' +
        option(choices("cv"), x.cv_doc_id) +
        '</select></label><label>Lettre associée<select name="cover_letter_doc_id">' +
        option(choices("letter"), x.cover_letter_doc_id) +
        '</select></label><div class="actions">' +
        [
          x.cv_doc_id && [x.cv_doc_id, "PDF du CV"],
          x.cover_letter_doc_id && [x.cover_letter_doc_id, "PDF de la lettre"],
        ]
          .filter(Boolean)
          .map(
            ([v, t]) =>
              '<button type="button" data-pdf="' +
              Number(v) +
              '">' +
              t +
              "</button>",
          )
          .join("") +
        '<a class="button" href="#dossier/' +
        id +
        '">Atelier dossier</a>' + offerLink(offer.sources) + '</div><details><summary>Annonce archivée</summary><p class="description">' +
        esc(offer.description_full) +
        "</p></details><details><summary>Historique</summary><ul>" +
        history
          .map(
            (h) =>
              "<li>" +
              esc(
                typeof h === "string"
                  ? h
                  : [
                      h.at || h.date || h.updated_at,
                      h.status === "followed_up" ? "Relancée (historique)" : labels[h.status] || h.status,
                      h.changes?.notes || h.notes || h.note || h.action,
                    ]
                      .filter(Boolean)
                      .join(" · ") || JSON.stringify(h),
              ) +
              "</li>",
          )
          .join("") +
        '</ul></details><button class="primary">Enregistrer</button></form>',
    );
    d.querySelectorAll("[data-pdf]").forEach((v) =>
      on(v, "click", () => pdf(Number(v.dataset.pdf))),
    );
    on(d.querySelector("form"), "submit", async (e) => {
      e.preventDefault();
      const f = formData(e.currentTarget);
      for (const k of ["cv_doc_id", "cover_letter_doc_id"])
        f[k] = f[k] ? Number(f[k]) : null;
      if ((x.applied_at || "").slice(0, 10) === f.applied_at) delete f.applied_at;
      else if (!f.applied_at) f.applied_at = null;
      await api("/applications/" + id, "PATCH", f);
      d.close();
      await load();
      toast("Candidature mise à jour.");
    });
  });
  await load();
}
