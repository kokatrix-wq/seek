import {option} from "../api.js";

const accents = [
  ["", "Selon le profil"],
  ["#1E3A5F", "Bleu ardoise"], ["#1F4E5F", "Pétrole"],
  ["#1E293B", "Bleu nuit"], ["#2B3A67", "Indigo"],
  ["#1B4332", "Vert sapin"], ["#6B2D2D", "Bordeaux"],
  ["#583459", "Aubergine"], ["#88442F", "Terracotta"],
  ["#244E88", "Bleu cobalt"], ["#48562A", "Vert olive"], ["#76541C", "Ocre"],
];
const motifs = [
  ["", "Selon le profil"], ["tech", "Circuits · informatique"],
  ["logistique", "Itinéraire · logistique"], ["agro", "Nervure · environnement"],
  ["sante", "Pouls · santé"], ["industrie", "Plan · industrie"],
  ["finance", "Courbe · finance"], ["commerce", "Trame · commerce"],
  ["ondes", "Ondes"], ["losanges", "Losanges"],
];

export function designFields(design = {}) {
  const accent = (design.accent || "").toUpperCase();
  const colors = accent && !accents.some(([key]) => key === accent)
    ? [...accents, [accent, "Teinte enregistrée (" + accent + ")"]] : accents;
  const fields = [
    ["Architecture", "architecture", [["auto", "Automatique"], ["A", "A · Deux colonnes"], ["B", "B · Une colonne"]], design.architecture ?? "auto"],
    ["Couleur d’accent", "accent_color", colors, accent],
    ["En-tête", "header_style", [["band", "Bandeau coloré"], ["line", "Filet minimal"], ["editorial", "Éditorial · titres à empattements"]], design.header_style ?? "band"],
    ["Motif métier", "svg_motif_key", motifs, design.key ?? ""],
    ["Décoration", "motif_count", [[0, "Aucune"], [1, "En-tête"], [2, "En-tête et pied de page"]], design.motif_count ?? 2],
  ];
  return fields.map(([label, name, choices, current]) =>
    '<label>' + label + '<select name="' + name + '">' + option(choices, current) + '</select></label>'
  ).join("");
}
