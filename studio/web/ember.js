/* Variant C · Ember Grain: the Grainient field, tilting cards, gooey navigation, blurred-in titles. */
(function emberVariant() {
  /* React Bits Grainient in one pass: the same two-octave drift warp (hash2, noise, drift) pushing
     a linear coordinate through a colour ramp, with its film grain on top; the pointer stirs the
     field. Dark: charcoal through plum to ember and gold. Light: peach dusk on warm cream. */
  const frag = `#version 300 es
precision highp float;
uniform vec2 uRes; uniform float uTime; uniform vec2 uPointer; uniform float uLight;
out vec4 o;
vec2 hash2(vec2 p){ vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.103, 0.0973)); q += dot(q, q.yzx + 33.33); return fract((q.xx + q.yz) * q.zy) * 2.0 - 1.0; }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = dot(hash2(i), f), b = dot(hash2(i + vec2(1, 0)), f - vec2(1, 0)), c = dot(hash2(i + vec2(0, 1)), f - vec2(0, 1)), d = dot(hash2(i + vec2(1, 1)), f - vec2(1, 1));
  return 0.5 + 0.5 * mix(mix(a, b, u.x), mix(c, d, u.x), u.y); }
vec2 drift(vec2 p, float t){
  vec2 w1 = vec2(noise(p * 0.85 + vec2(t * 0.11, t * 0.07)), noise(p * 0.85 + vec2(4.1, 1.7) - vec2(t * 0.08, t * 0.12)));
  vec2 w2 = vec2(noise(p * 1.55 + w1 * 1.8 + vec2(1.3, 7.1) + t * 0.05), noise(p * 1.55 + w1 * 1.8 + vec2(6.4, 2.2) - t * 0.06));
  return (w1 - 0.5) * 1.1 + (w2 - 0.5) * 0.55; }
vec3 ramp(float s, vec3 a, vec3 b, vec3 c, vec3 d){
  s = clamp(s, 0.0, 1.0) * 3.0;
  if (s < 1.0) return mix(a, b, smoothstep(0.0, 1.0, s));
  if (s < 2.0) return mix(b, c, smoothstep(0.0, 1.0, s - 1.0));
  return mix(c, d, smoothstep(0.0, 1.0, s - 2.0)); }
void main(){
  vec2 uv = gl_FragCoord.xy / uRes; float asp = uRes.x / uRes.y;
  vec2 p = (uv - 0.5) * vec2(asp, 1.0);
  vec2 pp = (uPointer - 0.5) * vec2(asp, 1.0); vec2 dp = p - pp;
  p -= normalize(dp + 1e-4) * 0.06 * exp(-dot(dp, dp) / 0.05);
  float t = uTime * 0.6;
  vec2 dir = normalize(vec2(0.55, 0.9));
  vec2 q = p / 1.1 + vec2(-dir.y, dir.x) * t * 0.08;
  vec2 w = p + drift(q, t) * 0.9;
  float s = dot(w, dir) / 1.4 + 0.42;
  float grain = (fract(sin(dot(gl_FragCoord.xy + fract(uTime) * 91.0, vec2(12.9898, 78.233))) * 43758.5453) - 0.5);
  vec3 col;
  if (uLight > 0.5) {
    col = ramp(s, vec3(0.985, 0.955, 0.925), vec3(0.98, 0.86, 0.80), vec3(0.97, 0.74, 0.64), vec3(0.93, 0.66, 0.70));
    col = mix(vec3(0.985, 0.96, 0.93), col, 0.75) + grain * 0.035;
  } else {
    col = ramp(s, vec3(0.055, 0.045, 0.05), vec3(0.20, 0.07, 0.16), vec3(0.62, 0.19, 0.10), vec3(0.95, 0.55, 0.20));
    col *= 0.62; col += grain * 0.05;
  }
  o = vec4(col, 1.0);
}`;
  FX.shader({frag, fps: 30, scale: 0.5, update: set => set('uLight', document.documentElement.dataset.theme === 'light' ? 1 : 0)});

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
