/* Ikony SVG z podglądu panel_podglad_v3 — cienka kreska, currentColor. */

const ICON_PATHS = {
  expo: '<circle cx="12" cy="12" r="9"/><path d="M15 9l-2 5-5 2 2-5z"/>',
  fs: '<path d="M4 14c4-1 7-4 9-9 1 4 0 8-3 11"/><path d="M5 19l4-4"/><circle cx="15" cy="9" r="1.5"/>',
  dosyl: '<rect x="3" y="7" width="12" height="9"/><path d="M15 10h4l2 3v3h-6"/><circle cx="7" cy="18" r="1.6"/><circle cx="17" cy="18" r="1.6"/>',
  build: '<path d="M3 21h18M6 21V10l6-5 6 5v11"/><path d="M10 21v-5h4v5"/>',
  lf: '<path d="M12 21c-5-3-7-7-7-11a7 7 0 0114 0c0 4-2 8-7 11z"/><path d="M12 8v6"/>',
  res: '<path d="M9 3h6M10 3v6l-5 9a2 2 0 002 3h10a2 2 0 002-3l-5-9V3"/>',
  log: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 9h8M8 13h8M8 17h5"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  planet: '<circle cx="12" cy="12" r="6"/><ellipse cx="12" cy="12" rx="10" ry="3.5"/>',
  moon: '<path d="M20 14A8 8 0 1110 4a6 6 0 0010 10z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  pause: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
};

function iconSvg(kind, size) {
  const body = ICON_PATHS[kind] || '<circle cx="12" cy="12" r="8"/>';
  const px = Number(size) || 16;
  return (
    `<svg class="ico" viewBox="0 0 24 24" width="${px}" height="${px}" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">` +
    body +
    `</svg>`
  );
}

function fillIcons(root) {
  const scope = root && root.querySelectorAll ? root : document;
  scope.querySelectorAll("[data-icon]").forEach((el) => {
    const kind = el.getAttribute("data-icon") || "";
    const size = el.getAttribute("data-icon-size") || "16";
    el.innerHTML = iconSvg(kind, size);
  });
}
