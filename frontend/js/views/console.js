import { api, esc, heading, on } from "../api.js";

export async function logView(root, signal) {
  root.innerHTML = heading("Console", "Journal local des opérations de Seek.") +
    '<section class="debug-terminal"><form class="tools"><label>Filtrer les logs<input type="search" name="q" maxlength="200" placeholder="Route, source ou message"></label><label>Niveau<select name="level"><option value="">Tous</option><option>info</option><option>avertissement</option><option>erreur</option></select></label><button>Filtrer</button><label class="check"><input type="checkbox" checked data-live>Direct</label></form><p role="status"></p><div class="list"></div><div class="actions"><button data-latest>Derniers événements</button><button data-older>Plus anciens</button></div></section>';
  const list = root.querySelector(".list");
  const older = root.querySelector("[data-older]");
  const status = root.querySelector('[role="status"]');
  let before = null, last, generation = 0, filters = new URLSearchParams();
  async function load(cursor) {
    const seq = ++generation;
    before = cursor;
    try {
      const params = new URLSearchParams(filters);
      if (cursor) params.set("before",cursor);
      const rows = await api("/console?" + params);
      if (signal.aborted || generation !== seq) return;
      last = rows.at(-1)?.id;
      older.disabled = rows.length < 100;
      status.textContent = rows.length ? "" : "Aucun événement.";
      list.innerHTML = rows.map(row => {
        const time = new Date(row.created_at.replace(" ", "T") + "Z").toLocaleString("fr-FR");
        return '<div class="log-line" data-level="'+esc(row.level)+'"><time>'+esc(time)+'</time><b>'+
          esc(({info:"INFO",erreur:"ERROR",avertissement:"WARN"})[row.level]||row.level)+'</b><span>'+
          esc(row.event)+'</span><samp>'+esc(row.detail)+'</samp></div>';
      }).join("");
    } catch (error) {
      if (!signal.aborted) status.textContent = error.message;
    }
  }
  older.addEventListener("click", () => load(last));
  const form = root.querySelector("form"), live = root.querySelector("[data-live]");
  let debounce, pending = 0;
  function applyFilters(){
    clearTimeout(debounce);
    filters = new URLSearchParams(new FormData(form));
    if (!filters.get("level")) filters.delete("level");
    return load(null);
  }
  on(form,"submit",e=>{ e.preventDefault(); return applyFilters(); });
  form.elements.q.oninput = () => {clearTimeout(debounce); debounce=setTimeout(applyFilters,200);};
  form.elements.level.onchange = applyFilters;
  live.onchange = () => { if(live.checked) applyFilters(); };
  on(root.querySelector("[data-latest]"), "click", () => load(null));
  await load(null);
  if (signal.aborted) return;
  async function tick(){
    if (!before && live.checked && !document.hidden) await load(null);
    if (!signal.aborted) pending=setTimeout(tick,1000);
  }
  pending=setTimeout(tick,1000);
  signal.addEventListener("abort", () => {clearTimeout(pending);clearTimeout(debounce);}, {once:true});
}
