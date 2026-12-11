/* Boot: first route, first-run welcome tour (only when opened without a deep link). */
(function boot() {
  const deep = !!location.hash && location.hash !== '#' && location.hash !== '#/';
  if (!deep) history.replaceState(null, '', '#/home');
  NAV_STACK.push(location.hash);
  render();
  if (!deep && !S.tourDone) openTour(0);
  /* clamp again once the bundled fonts are in, so word-boundary clamps are measured with the real glyph widths */
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => clampAll());
})();
