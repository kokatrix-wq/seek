export const state = {
  settings: {},
  offerId: null,
  filters: {},
  quick: "active",
  page: 1,
};
export const updates = new BroadcastChannel("seek-updates");
updates.addEventListener("message", ({data}) => {
  if (data.type === "radius" && state.settings.home_location)
    state.settings.home_location.default_radius_km = data.radius;
});
export const views = [
  ["radar", "Radar d’offres", "radar"],
  ["jobs", "Métiers compatibles", "layers"],
  ["studio", "Studio CV", "file"],
  ["dossier", "Atelier dossier", "folder"],
  ["crm", "Candidatures", "board"],
  ["settings", "Paramètres", "sliders"],
  ["console", "Console", "terminal"],
];
const paths = {
  edit: '<path d="m15 5 4 4M4 20l5-1L21 7a2.8 2.8 0 0 0-4-4L5 15z"/>',
  terminal: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m6 9 3 3-3 3m6 0h5"/>',
  radar:
    '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="m12 12 7-7"/>',
  layers: '<path d="m3 8 9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5"/>',
  file: '<path d="M5 3h10l4 4v14H5zM14 3v5h5M8 12h8M8 16h6"/>',
  folder: '<path d="M3 6h7l2 3h9v12H3z"/>',
  board:
    '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16M15 4v16"/>',
  sliders:
    '<path d="M3 6h5m5 0h8M3 12h11m5 0h2M3 18h3m5 0h10"/><circle cx="10.5" cy="6" r="2"/><circle cx="16.5" cy="12" r="2"/><circle cx="8.5" cy="18" r="2"/>',
  theme:
    '<circle cx="12" cy="12" r="5"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"/>',
  refresh:
    '<path d="M20 5v5h-5M4 19v-5h5M4 10a8 8 0 0 1 14-4l2 4M20 14a8 8 0 0 1-14 4l-2-4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  pin: '<path d="M19 10c0 5-7 11-7 11s-7-6-7-11a7 7 0 0 1 14 0z"/><circle cx="12" cy="10" r="2"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  star: '<path d="m12 3 2.8 5.8 6.4.9-4.6 4.5 1.1 6.3-5.7-3-5.7 3 1.1-6.3-4.6-4.5 6.4-.9z"/>',
};
export function icon(name) {
  return (
    '<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    paths[name] +
    "</svg>"
  );
}
