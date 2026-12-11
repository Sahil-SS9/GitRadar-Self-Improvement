/* ==========================================================================================
   GitRadar Studio round 5: the shared effects kit, used by all three visual variants.
   Vanilla ports (no React, no libraries) of pieces from our Design Studio library:
     - React Bits: Silk, Dither, Grainient (background shaders); SpotlightCard, GlareHover,
       ShinyText, StarBorder, BorderGlow (CSS); CountUp, DecryptedText, BlurText (text);
       ClickSpark (canvas); Magnet, TiltedCard (pointer).
     - nexus.synkit.net effects: CRT, halftone and dither looks (as overlays and shader modes).
     - shadercn orbs: a cut-glass orb rendered in a tiny shader for the brand mark and agent.
   Every effect is decoration over the same working tool: nothing here changes behaviour, every
   effect stops when the tab is hidden, and with "reduce motion" each shader draws one still frame.
   ========================================================================================== */
const FX = (() => {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const fx = {reduce};

  /* ---------- a full-screen shader behind the app, with a still fallback ---------- */
  fx.shader = function shader({frag, uniforms = {}, fps = 30, scale = 0.5, id = 'fx-bg', update}) {
    const canvas = document.createElement('canvas');
    canvas.id = id; canvas.className = 'fx-canvas'; canvas.setAttribute('aria-hidden', 'true');
    document.body.prepend(canvas);
    const gl = canvas.getContext('webgl2', {alpha: true, antialias: false, premultipliedAlpha: true});
    if (!gl) { canvas.classList.add('fx-fallback'); return null; }
    const vs = `#version 300 es\nin vec2 p;void main(){gl_Position=vec4(p,0.,1.);}`;
    const prog = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, frag]]) {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { console.warn('fx shader', gl.getShaderInfoLog(s)); canvas.classList.add('fx-fallback'); return null; }
      gl.attachShader(prog, s);
    }
    gl.linkProgram(prog); gl.useProgram(prog);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const U = name => gl.getUniformLocation(prog, name);
    const state = {pointer: [0.5, 0.5], target: [0.5, 0.5], press: 0, t0: performance.now()};
    addEventListener('pointermove', e => { state.target = [e.clientX / innerWidth, 1 - e.clientY / innerHeight]; }, {passive: true});
    addEventListener('pointerdown', () => { state.press = 1; }, {passive: true});
    function size() {
      const w = Math.max(1, Math.floor(innerWidth * scale)), h = Math.max(1, Math.floor(innerHeight * scale));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; gl.viewport(0, 0, w, h); }
    }
    function set(name, v) {
      const u = U(name); if (!u) return;
      if (typeof v === 'number') gl.uniform1f(u, v);
      else if (v.length === 2) gl.uniform2fv(u, v); else if (v.length === 3) gl.uniform3fv(u, v); else gl.uniform4fv(u, v);
    }
    let last = 0, raf = 0;
    function frame(now) {
      raf = requestAnimationFrame(frame);
      if (document.hidden || now - last < 1000 / fps) return;
      last = now; draw(now);
    }
    function draw(now) {
      size();
      state.pointer[0] += (state.target[0] - state.pointer[0]) * 0.06;
      state.pointer[1] += (state.target[1] - state.pointer[1]) * 0.06;
      state.press *= 0.92;
      set('uRes', [canvas.width, canvas.height]);
      set('uTime', (now - state.t0) / 1000);
      set('uPointer', state.pointer); set('uPress', state.press);
      for (const [k, v] of Object.entries(uniforms)) set(k, v);
      if (update) update(set, now);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    addEventListener('resize', () => draw(performance.now()));
    if (reduce) { requestAnimationFrame(t => draw(t + 4000)); } else raf = requestAnimationFrame(frame);
    canvas.dataset.live = reduce ? 'still' : 'animated';
    return {canvas, stop() { cancelAnimationFrame(raf); }};
  };

  /* ---------- watch the tool render, and decorate what appears ---------- */
  const decorators = [];
  fx.on = function on(selector, apply) { decorators.push([selector, apply]); };
  function scan(root) {
    for (const [selector, apply] of decorators) {
      const found = root.matches && root.matches(selector) ? [root] : [];
      for (const el of [...found, ...(root.querySelectorAll ? root.querySelectorAll(selector) : [])]) {
        if (el.__fx && el.__fx.has(selector)) continue;
        (el.__fx ||= new Set()).add(selector); apply(el);
      }
    }
  }
  fx.start = function startObserver() {
    scan(document.body);
    new MutationObserver(list => { for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1) scan(n); })
      .observe(document.body, {childList: true, subtree: true});
  };

  /* ---------- pointer-lit surfaces: SpotlightCard / BorderGlow ---------- */
  fx.spotlight = el => {
    el.classList.add('fx-spot');
    el.addEventListener('pointermove', e => {
      const r = el.getBoundingClientRect();
      el.style.setProperty('--mx', (e.clientX - r.left) + 'px'); el.style.setProperty('--my', (e.clientY - r.top) + 'px');
    }, {passive: true});
  };

  /* ---------- Magnet: the element leans toward the pointer and springs back ---------- */
  fx.magnet = (el, pull = 0.22) => {
    if (reduce) return;
    el.classList.add('fx-magnet');
    el.addEventListener('pointermove', e => {
      const r = el.getBoundingClientRect();
      const x = (e.clientX - r.left - r.width / 2) * pull, y = (e.clientY - r.top - r.height / 2) * pull;
      el.style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px)`;
    }, {passive: true});
    el.addEventListener('pointerleave', () => { el.style.transform = ''; });
  };

  /* ---------- TiltedCard: a small 3D lean toward the pointer, with a glare ---------- */
  fx.tilt = (el, max = 5) => {
    if (reduce) return;
    el.classList.add('fx-tilt');
    el.addEventListener('pointermove', e => {
      const r = el.getBoundingClientRect(); const px = (e.clientX - r.left) / r.width - 0.5, py = (e.clientY - r.top) / r.height - 0.5;
      el.style.transform = `perspective(900px) rotateX(${(-py * max).toFixed(2)}deg) rotateY(${(px * max).toFixed(2)}deg)`;
      el.style.setProperty('--gx', ((px + 0.5) * 100).toFixed(1) + '%'); el.style.setProperty('--gy', ((py + 0.5) * 100).toFixed(1) + '%');
    }, {passive: true});
    el.addEventListener('pointerleave', () => { el.style.transform = ''; });
  };

  /* ---------- CountUp: numbers count up once when they first appear ---------- */
  fx.countUp = el => {
    const text = el.textContent; const m = text.match(/^(\D*)([\d,]+)(.*)$/s);
    if (!m || reduce) return;
    const target = parseInt(m[2].replace(/,/g, ''), 10); if (!isFinite(target) || target < 2) return;
    const t0 = performance.now(), dur = Math.min(1400, 500 + target * 8);
    const fmt = v => m[1] + Math.round(v).toLocaleString('en-GB') + m[3];
    (function step(now) {
      const k = Math.min(1, (now - t0) / dur); const e = 1 - Math.pow(1 - k, 4);
      el.textContent = fmt(target * e); if (k < 1) requestAnimationFrame(step); else el.textContent = text;
    })(t0);
  };

  /* ---------- DecryptedText: glyphs cycle, then resolve left to right ---------- */
  fx.decrypt = (el, glyphs = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789#%&*+=<>/') => {
    if (reduce || el.children.length) return;
    const text = el.textContent; if (!text || text.length > 80) return;
    el.setAttribute('aria-label', text);
    let frame = 0; const total = Math.min(26, 10 + text.length);
    (function tick() {
      const done = Math.floor((frame / total) * text.length);
      el.textContent = [...text].map((c, i) => i < done || c === ' ' ? c : glyphs[(Math.random() * glyphs.length) | 0]).join('');
      if (++frame <= total) setTimeout(tick, 28); else { el.textContent = text; el.removeAttribute('aria-label'); }
    })();
  };

  /* ---------- BlurText: words resolve from blur, staggered ---------- */
  fx.blurIn = el => {
    if (reduce || el.children.length) return;
    const words = el.textContent.split(/(\s+)/);
    el.innerHTML = words.map((w, i) => /^\s+$/.test(w) ? w : `<span class="fx-word" style="animation-delay:${(i / 2) * 55}ms">${w.replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'})[c])}</span>`).join('');
  };

  /* ---------- ClickSpark: a burst of short strokes at each click ---------- */
  fx.clickSpark = (colour, count = 8, len = 10, radius = 18) => {
    if (reduce) return;
    const c = document.createElement('canvas'); c.className = 'fx-sparks'; c.setAttribute('aria-hidden', 'true');
    document.body.append(c); const ctx = c.getContext('2d'); let sparks = [], raf = 0;
    const size = () => { c.width = innerWidth * devicePixelRatio; c.height = innerHeight * devicePixelRatio; };
    size(); addEventListener('resize', size);
    addEventListener('pointerdown', e => {
      const t = performance.now();
      for (let i = 0; i < count; i++) sparks.push({x: e.clientX, y: e.clientY, a: (Math.PI * 2 * i) / count, t});
      if (!raf) raf = requestAnimationFrame(draw);
    }, {passive: true});
    function draw(now) {
      ctx.clearRect(0, 0, c.width, c.height); ctx.save(); ctx.scale(devicePixelRatio, devicePixelRatio);
      ctx.strokeStyle = colour; ctx.lineWidth = 2; ctx.lineCap = 'round';
      sparks = sparks.filter(s => {
        const k = (now - s.t) / 420; if (k >= 1) return false;
        const e = 1 - Math.pow(1 - k, 3); const d = e * radius, l = len * (1 - e);
        ctx.globalAlpha = 1 - k; ctx.beginPath();
        ctx.moveTo(s.x + Math.cos(s.a) * d, s.y + Math.sin(s.a) * d);
        ctx.lineTo(s.x + Math.cos(s.a) * (d + l), s.y + Math.sin(s.a) * (d + l)); ctx.stroke(); return true;
      });
      ctx.restore(); raf = sparks.length ? requestAnimationFrame(draw) : 0;
      if (!raf) ctx.clearRect(0, 0, c.width, c.height);
    }
  };

  /* ---------- the shadercn-style orb: a small live sphere for the brand mark ---------- */
  fx.orb = (host, frag) => {
    if (!host || host.querySelector('canvas.fx-orb')) return;
    const c = document.createElement('canvas'); c.className = 'fx-orb'; c.width = 64; c.height = 64; c.setAttribute('aria-hidden', 'true');
    host.prepend(c); const gl = c.getContext('webgl2', {premultipliedAlpha: true}); if (!gl) { c.remove(); return; }
    const vs = `#version 300 es\nin vec2 p;void main(){gl_Position=vec4(p,0.,1.);}`; const prog = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, frag]]) {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { c.remove(); return; } gl.attachShader(prog, s);
    }
    gl.linkProgram(prog); gl.useProgram(prog); const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const uT = gl.getUniformLocation(prog, 'uTime'), uR = gl.getUniformLocation(prog, 'uRes'); const t0 = performance.now();
    host.classList.add('has-orb');
    (function f(now) {
      if (!document.hidden) { gl.uniform1f(uT, (now - t0) / 1000); gl.uniform2f(uR, 64, 64); gl.drawArrays(gl.TRIANGLES, 0, 3); }
      if (!reduce) requestAnimationFrame(f);
    })(t0 + 3000);
  };

  /* ---------- key-number cards on Home (the metric strip) ---------- */
  fx.kpis = function kpis(build) {
    fx.on('.page .home-grid', grid => {
      if (grid.previousElementSibling && grid.previousElementSibling.classList.contains('fx-kpis')) return;
      const strip = document.createElement('div'); strip.className = 'fx-kpis'; strip.innerHTML = build();
      grid.before(strip);
    });
  };

  return fx;
})();

/* What the metric strip reads: the same store the tool uses, so the numbers are the tool's own. */
function fxKpiCards() {
  try {
    const finds = D.finds[D.today] || []; const unmarked = finds.filter(f => !markOf(f.full_name)).length;
    const ideas = ideasOrdered(); const needing = ideas.filter(i => needsAttention(i).length && ideaStatus(i) !== 'dropped').length;
    const lib = libraryTotal(); const s = D.score || {};
    const card = (href, label, value, foot, tone = '') =>
      `<a class="fx-kpi ${tone}" href="${href}"><span class="k-label">${label}</span><span class="k-value" data-count>${value}</span><span class="k-foot">${foot}</span></a>`;
    return card('#/today', 'Found today', n(finds.length), `${n(unmarked)} not marked yet`) +
      card('#/ideas', 'Your ideas', n(ideas.length), `${n(needing)} need attention`) +
      card('#/library', 'In your library', n(lib), 'repos you keep') +
      (s.latest != null ? card('#/activity/scores', 'Weekly score', `${s.latest} of ${s.outOf}`, `the target is ${s.pass_}`, s.latest >= s.pass_ ? '' : 'warn') : card('#/activity/scores', 'Weekly score', 'None yet', 'no exam result recorded'));
  } catch (e) { return ''; }
}

/* ?theme=light or ?theme=dark on the address opens a variant in that mode (for side-by-side review). */
(function themeFromAddress() {
  const t = new URLSearchParams(location.search).get('theme');
  if ((t === 'light' || t === 'dark') && typeof setTheme === 'function') setTheme(t);
})();
