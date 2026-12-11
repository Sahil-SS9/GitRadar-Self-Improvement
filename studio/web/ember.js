/* Variant C · Ember Grain: the ember field through fluted glass as a riso dither, tilting cards, gooey navigation, blurred-in titles. */
(function emberVariant() {
  /* Ember field seen through fluted glass, printed as a risograph dither.
     1. The field: the Grainient drift warp (hash2, noise, drift) pushing a coordinate through the
        ember ramp, stirred by the pointer.
     2. Fluted glass: vertical ribs act as cylindrical lenses. Each rib squeezes and mirrors the field
        across its width and bends it slightly downwards at the rims; the rims catch light and the
        far side of each rib falls into shade, so every line is displaced light, not painted on.
     3. Riso dither: the result is quantised into a few ink steps through a 4x4 Bayer screen in chunky
        cells, with a second, slightly misregistered pass for the brightest ink, as a two-drum press.
     Dark: charcoal, plum, ember and gold. Light: cream paper with peach, coral and rose inks. */
  const frag = `#version 300 es
precision highp float;
uniform vec2 uRes; uniform float uTime; uniform vec2 uPointer; uniform float uLight; uniform float uCell;
out vec4 o;
vec2 hash2(vec2 p){ vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.103, 0.0973)); q += dot(q, q.yzx + 33.33); return fract((q.xx + q.yz) * q.zy) * 2.0 - 1.0; }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = dot(hash2(i), f), b = dot(hash2(i + vec2(1, 0)), f - vec2(1, 0)), c = dot(hash2(i + vec2(0, 1)), f - vec2(0, 1)), d = dot(hash2(i + vec2(1, 1)), f - vec2(1, 1));
  return 0.5 + 0.5 * mix(mix(a, b, u.x), mix(c, d, u.x), u.y); }
vec2 drift(vec2 p, float t){
  vec2 w1 = vec2(noise(p * 0.85 + vec2(t * 0.11, t * 0.07)), noise(p * 0.85 + vec2(4.1, 1.7) - vec2(t * 0.08, t * 0.12)));
  vec2 w2 = vec2(noise(p * 1.55 + w1 * 1.8 + vec2(1.3, 7.1) + t * 0.05), noise(p * 1.55 + w1 * 1.8 + vec2(6.4, 2.2) - t * 0.06));
  return (w1 - 0.5) * 1.1 + (w2 - 0.5) * 0.55; }
float field(vec2 uv, float asp, float t){
  vec2 p = (uv - 0.5) * vec2(asp, 1.0);
  vec2 pp = (uPointer - 0.5) * vec2(asp, 1.0); vec2 dp = p - pp;
  p -= normalize(dp + 1e-4) * 0.06 * exp(-dot(dp, dp) / 0.05);
  vec2 dir = normalize(vec2(0.55, 0.9));
  vec2 q = p / 1.1 + vec2(-dir.y, dir.x) * t * 0.08;
  vec2 w = p + drift(q, t) * 0.9;
  return dot(w, dir) / 1.4 + 0.42; }
float bayer4(vec2 c){
  ivec2 i = ivec2(mod(c, 4.0));
  int m[16] = int[16](0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5);
  return (float(m[i.y * 4 + i.x]) + 0.5) / 16.0; }
vec3 ink(int k, bool light){
  if (light) {
    if (k <= 0) return vec3(0.985, 0.958, 0.928);
    if (k == 1) return vec3(0.975, 0.875, 0.815);
    if (k == 2) return vec3(0.965, 0.770, 0.680);
    if (k == 3) return vec3(0.940, 0.690, 0.700);
    return vec3(0.900, 0.560, 0.500);
  }
  if (k <= 0) return vec3(0.034, 0.028, 0.031);
  if (k == 1) return vec3(0.110, 0.040, 0.090);
  if (k == 2) return vec3(0.250, 0.075, 0.100);
  if (k == 3) return vec3(0.400, 0.125, 0.064);
  return vec3(0.520, 0.295, 0.110); }
void main(){
  vec2 frag = gl_FragCoord.xy; float asp = uRes.x / uRes.y;
  float t = uTime * 0.6; bool light = uLight > 0.5;
  // Riso cells: the whole picture is built on a grid of chunky cells.
  vec2 cell = floor(frag / uCell); vec2 cc = (cell + 0.5) * uCell;
  // Fluted glass: ribs about 11 cells wide.
  float ribW = uCell * 11.0;
  float rib = floor(cc.x / ribW); float fx = (cc.x - rib * ribW) / ribW; float c = fx * 2.0 - 1.0;
  float bulge = sqrt(max(0.0, 1.0 - c * c));
  float sx = (rib + 0.5) * ribW - c * ribW * 0.55;          // squeezed and mirrored across the rib
  float sy = cc.y - (1.0 - bulge) * uCell * 3.0;             // rims bend the light a little
  vec2 uv = vec2(sx, sy) / uRes;
  float s = field(uv, asp, t);
  float shade = (light ? 0.16 : 0.10) * c - 0.05;           // the far side of each rib falls into shade
  float rim = pow(abs(c), 7.0) * (light ? 0.38 : 0.26);      // rims pipe the light
  float v = clamp(s + shade * (0.6 + s) + rim * (0.5 + s), 0.0, 1.0);
  float d = bayer4(cell);
  float levels = 4.0;
  int k = int(floor(v * levels + d - 0.25));
  // Second drum: the brightest ink, printed a cell off register.
  vec2 cell2 = cell + vec2(1.0, -1.0);
  float hot = field((uv * uRes + vec2(uCell, -uCell)) / uRes, asp, t);
  if (hot + rim * 0.6 > 0.86 + (bayer4(cell2) - 0.5) * 0.12 && k < 4) k = max(k, 3);
  vec3 col = ink(clamp(k, 0, 4), light);
  // a breath of paper grain inside each cell
  float grain = fract(sin(dot(cell + floor(uTime * 8.0), vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  col += grain * (light ? 0.010 : 0.012);
  o = vec4(col, 1.0);
}`;
  FX.shader({frag, fps: 24, scale: 0.5, update: set => { set('uLight', document.documentElement.dataset.theme === 'light' ? 1 : 0); set('uCell', 2); }});

  /* GooeyNav: the current place's pill flows to the new place through a goo filter. */
  const goo = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  goo.setAttribute('width', '0'); goo.setAttribute('height', '0'); goo.setAttribute('aria-hidden', 'true'); goo.style.position = 'absolute';
  goo.innerHTML = '<filter id="ember-goo"><feGaussianBlur in="SourceGraphic" stdDeviation="5" result="b"/><feColorMatrix in="b" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 22 -10" result="g"/><feComposite in="SourceGraphic" in2="g" operator="atop"/></filter>';
  document.body.append(goo);
  let lastTop = null;
  FX.on('.nav', nav => {
    const blob = document.createElement('span'); blob.className = 'ember-blob'; blob.setAttribute('aria-hidden', 'true');
    const layer = document.createElement('span'); layer.className = 'ember-goo'; layer.append(blob); nav.prepend(layer);
    const place = () => {
      const cur = nav.querySelector('a[aria-current=page]'); if (!cur) { blob.style.opacity = '0'; return; }
      const top = cur.offsetTop; blob.style.opacity = '1';
      if (lastTop != null && lastTop !== top && !FX.reduce) {
        blob.animate([{top: lastTop + 'px', height: '34px'}, {top: (Math.min(lastTop, top)) + 'px', height: (Math.abs(top - lastTop) + 34) + 'px', offset: 0.45}, {top: top + 'px', height: '34px'}],
          {duration: 520, easing: 'cubic-bezier(.65,0,.35,1)'});
      }
      blob.style.top = top + 'px'; lastTop = top;
    };
    place(); new MutationObserver(place).observe(nav, {attributes: true, subtree: true, attributeFilter: ['aria-current']});
  });

  FX.on('.page-head h1, .idea-head h1', el => FX.blurIn(el));
  FX.on('.fx-kpi', el => FX.tilt(el, 7));
  FX.on('.card-row', el => FX.tilt(el, 3));
  FX.on('.row, .card-row, .ev-item, .idea-row, .fx-kpi, .task-row', FX.spotlight);
  FX.on('.btn.primary', el => { el.classList.add('fx-glare'); FX.magnet(el, 0.2); });
  FX.on('.fx-kpi .k-value', FX.countUp);
  FX.kpis(fxKpiCards);
  FX.clickSpark('rgba(255,170,90,.95)', 10, 9, 22);
  FX.start();
})();
