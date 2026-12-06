import {api, esc, on, frame, modal, toast, formData, pdf} from "../api.js";

import {designFields} from "./cv_design.js";

export function studioTabs(inLibrary) {
  return '<div class="tabs studio-tabs"><a class="button" '+(!inLibrary?'aria-current="page"':'')+' href="#studio">Générateur</a><a class="button" '+(inLibrary?'aria-current="page"':'')+' href="#studio/library">CVthèque</a></div>';
}

export function saveCV(documentId, suggestedName) {
  const d = modal("Sauvegarder dans la CVthèque", '<form class="stack"><label>Nom du CV<input name="name" maxlength="160" required></label><button class="primary">Sauvegarder</button></form>');
  const input = d.querySelector("input");
  input.value = suggestedName || "";
  input.select();
  on(d.querySelector("form"), "submit", async e => {
    e.preventDefault();
    await api("/cv-library","POST",{name:input.value.trim(), document_id:documentId});
    d.close();
    toast("CV sauvegardé dans la CVthèque.");
  });
}

export async function library(root) {
  root.insertAdjacentHTML("beforeend", '<div class="section-grid"><section class="card stack"><h2>CV sauvegardés</h2><div id="saved-cvs" class="stack"></div></section><section class="card preview"><h2>Aperçu A4</h2><div id="library-preview"></div></section></div>');
  const list = root.querySelector("#saved-cvs"), preview = root.querySelector("#library-preview");
  let serial = 0;
  async function load(active) {
    const entries = await api("/cv-library");
    list.innerHTML = entries.map(x => '<button data-entry="'+Number(x.id)+'">'+esc(x.name)+'</button>').join("") ||
      '<p class="muted">Sauvegardez un CV depuis le générateur ou l’atelier dossier.</p>';
    async function select(x) {
      const step = ++serial;
      list.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed", String(Number(b.dataset.entry)===x.id)));
      preview.replaceChildren();
      const doc = await api("/documents/"+x.document_id);
      if (step !== serial) return;
      const design = doc.content.design;
      preview.innerHTML = '<form class="fields"><label>Nom<input name="name" required maxlength="160" value="'+esc(x.name)+'"></label>' + designFields(design) + '<div class="actions"><button class="primary">Enregistrer</button><button type="button" data-pdf>Exporter PDF</button></div></form>'+frame(doc.id);
      on(preview.querySelector("[data-pdf]"),"click",()=>pdf(doc.id));
      function editValues(form) {
        const {accent_color, motif_count, ...fields} = formData(form);
        return {...fields, accent: accent_color, motif_count: Number(motif_count), document_id: doc.id};
      }
      let revision = 0;
      on(preview.querySelector("form"),"change",async e=>{
        if (e.target.name === "name") return;
        const n = ++revision, values = editValues(e.currentTarget);
        const result = await api("/cv-library/"+x.id+"/preview","POST",{
          ...values, name: values.name.trim() || x.name
        });
        if (step !== serial || n !== revision) return;
        preview.querySelector("iframe").srcdoc = result.html;
        preview.querySelector(".full-preview").hidden = true;
        preview.querySelector("[data-pdf]").disabled = true;
        preview.querySelector("[data-pdf]").title = "Enregistrez les modifications avant l’export.";
      });
      on(preview.querySelector("form"),"submit",async e=>{
        e.preventDefault();
        await api("/cv-library/"+x.id,"PUT",editValues(e.currentTarget));
        if (step === serial) await load(x.id);
        toast("Modifications sauvegardées.");
      });
    }
    for (const [i,b] of [...list.querySelectorAll("button")].entries()) on(b,"click",()=>select(entries[i]));
    if (entries.length) await select(entries.find(x=>x.id===active)||entries[0]);
  }
  await load();
}
