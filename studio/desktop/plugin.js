// GitRadar Studio, the Hermes Desktop half.
//
// The studio is a plain web page served on this machine by `scripts/gitradar-studio.py serve`. This
// file is only a host: a GitRadar row in the sidebar and a full page that frames the studio. It holds
// no state and decides nothing, so the desktop page, a browser tab and any other host show the same
// thing. Install: copy this file to ~/.hermes/desktop-plugins/gitradar-studio/plugin.js and restart
// Hermes Desktop.
//
// Desktop plugin rules this follows: hook-free render trees only (hook-based components from the
// plugin realm mount as silent nulls in the shipped app), children always inside props.children, and
// imports limited to react/jsx-runtime.

import { jsx } from 'react/jsx-runtime'

const ROUTES_AREA = 'routes'
const SIDEBAR_NAV_AREA = 'sidebar.nav'
const DEFAULT_STUDIO = 'http://127.0.0.1:8823'
const PATH = '/gitradar'

function el(tag, props, ...kids) {
  if (!kids.length) return jsx(tag, props)
  return jsx(tag, { ...props, children: kids.length === 1 ? kids[0] : kids.map((kid, index) =>
    kid && typeof kid === 'object' && kid.key == null ? jsx(kid.type, { ...kid.props }, String(index)) : kid) })
}

// The studio's address: loopback only, so the frame can never be pointed at another machine.
function studioBase() {
  let stored = null
  try {
    stored = window.localStorage.getItem('gitradar-studio.url')
  } catch {
    // A locked-down renderer can refuse localStorage; the default still works.
  }
  try {
    const url = new URL(stored || DEFAULT_STUDIO)
    if (url.protocol === 'http:' && (url.hostname === '127.0.0.1' || url.hostname === 'localhost')) {
      return url.origin
    }
  } catch {
    // Not an address: fall through to the default.
  }
  return DEFAULT_STUDIO
}

// The frame is built as real DOM inside a React-rendered container, once the server has answered;
// until then (or if it never does) the container says how to start it.
function mount(node) {
  if (!node || node.dataset.ready) return
  node.dataset.ready = '1'
  const base = studioBase()
  const say = (text, command) => {
    node.replaceChildren()
    const box = document.createElement('div')
    box.style.cssText = 'margin:48px auto;max-width:560px;padding:24px;border-radius:14px;' +
      'background:rgba(30,22,25,.92);color:#fbf1ea;font:14px/1.6 system-ui,sans-serif;' +
      'box-shadow:0 0 0 1px rgba(255,215,190,.12)'
    const p = document.createElement('p')
    p.style.margin = '0 0 12px'
    p.textContent = text
    box.append(p)
    if (command) {
      const pre = document.createElement('pre')
      pre.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:8px;background:#0e0b0c;' +
        'white-space:pre-wrap;font:12px/1.5 ui-monospace,monospace'
      pre.textContent = command
      box.append(pre)
    }
    const retry = document.createElement('button')
    retry.textContent = 'Try again'
    retry.style.cssText = 'padding:6px 14px;border-radius:999px;border:0;cursor:pointer;' +
      'background:#ff8a4c;color:#2a0f05;font-weight:600'
    retry.addEventListener('click', () => { delete node.dataset.ready; mount(node) })
    box.append(retry)
    node.append(box)
  }
  say('Opening GitRadar Studio…')
  // no-cors: the answer is opaque, but the request only succeeds if the server is listening.
  fetch(base + '/api/health', { mode: 'no-cors', cache: 'no-store' }).then(() => {
    node.replaceChildren()
    const frame = document.createElement('iframe')
    frame.title = 'GitRadar Studio'
    frame.src = base + '/'
    frame.style.cssText = 'border:0;display:block;width:100%;height:100%;background:#0e0b0c'
    node.append(frame)
  }).catch(() => {
    say('GitRadar Studio is not running at ' + base + '. Start it, then try again:',
      'python3 scripts/gitradar-studio.py serve --settings <your settings file>')
  })
}

function StudioPage() {
  return el('div', {
    ref: mount,
    style: { display: 'flex', flexDirection: 'column', height: '100%', width: '100%', background: '#0e0b0c' }
  })
}

export default {
  id: 'gitradar-studio',
  name: 'GitRadar Studio',
  description: "Today's finds, your ideas and the library, from GitRadar on this machine.",
  register(ctx) {
    ctx.registerMany([
      { id: 'gitradar-page', area: ROUTES_AREA, data: { path: PATH }, render: () => el(StudioPage, {}) },
      { id: 'gitradar-nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'GitRadar', codicon: 'telescope' } }
    ])
  }
}
