/* Variant C · Ember Grain: ember flux lines as a riso dither, tilting cards, gooey navigation, blurred-in titles. */
(function emberVariant() {
  /* Ember flux lines, printed as a risograph dither.
     1. Flux lines: a vanilla port of React Bits FluxLines (reactbits.dev, background "flux-lines"):
        two drifting value-noise fields (vn, dbn) are soft-min blended, and the lines are where the
        blend crosses one level, lit by a glow band and broken by shimmer. The pointer is the magnet:
        it curls the field near it and brings the lines up. Tinted along the ember ramp.
     2. Riso dither: the picture is built on a grid of chunky cells. Each cell is quantised into one
        of five inks through a 4x4 Bayer screen, and the brightest ink gets a second pass a cell off
        register, as a two-drum press. The slope the lines need is taken across neighbouring cells,
        so every cell is one flat ink.
     Dark: charcoal, plum, ember and gold. Light: cream paper with peach, coral and rose inks. */
  const frag = `#version 300 es
precision highp float;
uniform vec2 uRes; uniform float uTime; uniform vec2 uPointer; uniform float uLight; uniform float uCell;
out vec4 o;
float hash(vec3 p3){ p3 = fract(p3 * 0.1031); p3 += dot(p3, p3.zyx + 33.33); return fract((p3.x + p3.y) * p3.z); }
float smin(float a, float b, float k){ return -k * log2(exp2(-a / k) + exp2(-b / k)); }
float sinlerp(float a, float b, float w){ return mix(a, b, (sin(w * 3.14159265 - 1.5707963) + 1.0) * 0.5); }
float vn(vec2 p, float s, float seed){
  vec2 c = floor(p / s), r = mod(p, s);
  float g1 = hash(vec3(c, seed)), g2 = hash(vec3(c.x + 1.0, c.y, seed)), g3 = hash(vec3(c + 1.0, seed)), g4 = hash(vec3(c.x, c.y + 1.0, seed));
  return sinlerp(sinlerp(g1, g2, r.x / s), sinlerp(g4, g3, r.x / s), r.y / s); }
float dbn(vec2 p, float s, float seed){
  float h = s * 0.5;
  return (2.0 * vn(p, s, seed) + 1.5 * vn(p + vec2(h, h), s, seed + 0.1) + 1.25 * vn(p + vec2(-h, h), s, seed + 0.2)
        + 1.125 * vn(p + vec2(h, -h), s, seed + 0.3) + vn(p - h, s, seed + 0.4)) / 7.0; }
const float REF = 700.0 / 1.6;        // FluxLines scale 1.6
const vec2 DIR = vec2(0.0, -1.0);     // flowing down
float spd; float t;
vec2 warp(vec2 px, vec2 mag, float pull){
  if (pull > 0.001) { float a = pull * 0.55; float c = cos(a), s = sin(a); px = mag + mat2(c, s, -s, c) * (px - mag); }
  return px / uRes.y * REF; }
vec3 flux(vec2 p){      // the two fields and their blend
  vec2 perp = vec2(-DIR.y, DIR.x);
  float d1 = vn(p + perp * t * spd, 60.0, 10.0) * 50.0, d2 = vn(p - perp * t * spd, 120.0, 15.0) * 100.0;
  float a = dbn(p + d1 + DIR * t * spd * 0.5, 40.0, 1.0), b = dbn(p + d2 - DIR * t * spd * 0.5, 40.0, 0.0);
  return vec3(smin(a, b, 0.1), a, b); }
float bayer4(vec2 c){
  ivec2 i = ivec2(mod(c, 4.0));
  int m[16] = int[16](0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5);
  return (float(m[i.y * 4 + i.x]) + 0.5) / 16.0; }
vec3 ink(int k, bool light){
  if (light) {
    if (k <= 0) return vec3(0.985, 0.958, 0.928);
    if (k == 1) return vec3(0.975, 0.870, 0.805);
    if (k == 2) return vec3(0.960, 0.755, 0.665);
    if (k == 3) return vec3(0.935, 0.660, 0.680);
    return vec3(0.890, 0.530, 0.470);
  }
  if (k <= 0) return vec3(0.034, 0.028, 0.031);
  if (k == 1) return vec3(0.120, 0.042, 0.095);
  if (k == 2) return vec3(0.270, 0.080, 0.100);
  if (k == 3) return vec3(0.430, 0.135, 0.068);
  return vec3(0.540, 0.305, 0.115); }
void main(){
  bool light = uLight > 0.5;
  spd = 200.0 * 0.22; t = uTime;
  vec2 cell = floor(gl_FragCoord.xy / uCell); vec2 cc = (cell + 0.5) * uCell;
  vec2 mag = uPointer * uRes; vec2 tm = (cc - mag) / uRes.y;
  float pull = 0.9 * exp(-dot(tm, tm) / (0.35 * 0.35));
  // the field at this cell and one cell along each axis: the slope turns the level into a line
  vec3 f = flux(warp(cc, mag, pull));
  float fx = flux(warp(cc + vec2(uCell, 0.0), mag, pull)).x, fy = flux(warp(cc + vec2(0.0, uCell), mag, pull)).x;
  float slope = length(vec2(fx - f.x, fy - f.x)) / uCell;
  float gap = abs(f.x - 0.4);
  float pixels = gap / max(slope, 1e-6);
  float rim = 0.2;
  float across = max(gap / (rim * 0.5), pixels / (28.0 * uCell * 0.5));
  float band = 5.0 * rim * (1.0 - across);
  float reveal = smoothstep(0.2, 0.85, pull);
  float shimmer = vn(warp(cc, mag, pull) + DIR * t * spd * 0.5, 60.0, 12.0) * 1.5 * (1.0 - reveal * 0.75);
  float lit = clamp(band - shimmer, 0.0, 1.0);
  float glow = clamp(pow(lit, 2.5) * 2.0 * (1.0 + reveal * 0.25), 0.0, 1.0);
  float core = smoothstep(1.75, 0.25, pixels) * max(smoothstep(0.08, 0.6, glow), reveal);
  float energy = max(glow * glow, core * 0.85);
  // a faint ember haze under the lines, so the paper is never flat
  float haze = 0.16 * smoothstep(0.25, 0.75, f.y) + 0.10 * (1.0 - cc.y / uRes.y);
  float v = clamp(haze + energy * 0.95, 0.0, 1.0);
  float d = bayer4(cell);
  int k = int(floor(v * 4.0 + d - 0.15));
  // second drum: the brightest ink, a cell off register
  float h = clamp(0.5 + (f.y - f.z) * 0.8, 0.0, 1.0);
  if (energy > 0.55 + (bayer4(cell + vec2(1.0, -1.0)) - 0.5) * 0.3 && h > 0.45) k = max(k, 4);
  vec3 col = ink(clamp(k, 0, 4), light);
  float grain = fract(sin(dot(cell + floor(uTime * 6.0), vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  o = vec4(col + grain * (light ? 0.010 : 0.012), 1.0);
}`;
  FX.shader({frag, fps: 24, scale: 0.5, update: set => { set('uLight', document.documentElement.dataset.theme === 'light' ? 1 : 0); set('uCell', 3); }});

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
