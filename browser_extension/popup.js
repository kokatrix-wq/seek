const api = globalThis.browser ?? globalThis.chrome;
const status = document.querySelector("#status");
const retry = document.querySelector("#retry");

async function capture() {
  retry.hidden = true;
  try {
    const [tab] = await api.tabs.query({active: true, currentWindow: true});
    if (!tab || !/^https?:\/\//i.test(tab.url || "")) {
      throw new Error("Ouvrez d'abord l'annonce sur un site web.");
    }
    const [frame] = await api.scripting.executeScript({target: {tabId: tab.id}, files: ["content.js"]});
    if (!frame?.result?.text) throw new Error("La page ne contient pas de texte lisible.");
    status.textContent = "Import dans le radar local…";
    const response = await fetch("http://127.0.0.1:8765/api/offers/import-extension", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(frame.result),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Lecture de l'annonce impossible.");
    status.textContent = data.duplicate ? "Doublon détecté. La fiche a été actualisée." : "Annonce enregistrée dans le radar.";
  } catch (error) {
    status.textContent = error instanceof TypeError ? "Serveur local inaccessible. Lancez start.bat puis réessayez." : error.message;
    retry.hidden = false;
  }
}
retry.addEventListener("click", capture);
capture();

