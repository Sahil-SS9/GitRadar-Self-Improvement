// GitRadar Studio, the Hermes Desktop half.
//
// The studio is a plain web page served on this machine by `scripts/gitradar-studio.py serve`. This
// file is only a host: a GitRadar row in the sidebar and a full page that shows the studio in the SDK's
// SandboxedFrame. It holds no data and decides nothing, so the desktop page, a browser tab and any
// other host show the same thing. Install: `hermes plugins install gitradar-studio`, or copy this
// file to ~/.hermes/desktop-plugins/gitradar-studio/plugin.js, then restart Hermes Desktop.
//
// Inside the SDK surface only (catalog rule 8): the frame is the SDK's SandboxedFrame (opaque origin:
// the studio cannot reach the app, its storage or the bridge), the one setting lives in ctx.storage,
// links the studio asks to open go through ctx.os.openExternal, and the message listener is the
// plugin-scoped one the host removes on unload. Render trees are hook-free (hook-based components
// from the plugin realm mount as silent nulls in the shipped app), with children always inside
// props.children.

import { SandboxedFrame } from '@hermes/plugin-sdk'
import { jsx } from 'react/jsx-runtime'

const ROUTES_AREA = 'routes'
const SIDEBAR_NAV_AREA = 'sidebar.nav'
const DEFAULT_STUDIO = 'http://127.0.0.1:8823'
const PATH = '/gitradar'
// Forms: the studio's dialogs submit through form events, which a sandbox without it never fires.
const SANDBOX = 'allow-scripts allow-forms'
// The only message the studio sends up: please open this web link (a sandbox cannot open windows).
const OPEN_MESSAGE = 'gitradar-studio:open'

let host = null   // the plugin context: storage, the OS door
let frame = null  // the studio's frame while the page is shown

function el(tag, props, ...kids) {
  if (!kids.length) return jsx(tag, props)
  return jsx(tag, { ...props, children: kids.length === 1 ? kids[0] : kids.map((kid, index) =>
    kid && typeof kid === 'object' && kid.key == null ? jsx(kid.type, { ...kid.props }, String(index)) : kid) })
}

// The studio's address: plain http on loopback only, so the frame can never be pointed at another
// machine. Another local port can be set in the plugin's storage key `studioUrl`.
function studioBase() {
  const stored = host ? host.storage.get('studioUrl', null) : null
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

// A link the studio asked to open: web addresses only, and only from the frame this page shows.
function onMessage(event) {
  if (!frame || !host || event.source !== frame.contentWindow) return
  const data = event.data
  if (!data || data.type !== OPEN_MESSAGE || typeof data.url !== 'string') return
  let url
  try {
    url = new URL(data.url)
  } catch {
    return
  }
  if (url.protocol === 'https:' || url.protocol === 'http:') host.os.openExternal(url.href)
}

// Shown over the frame until the server answers, and says how to start it when it does not.
function cover(node) {
  if (!node || node.dataset.ready) return
  node.dataset.ready = '1'
  const say = (text, command) => {
    node.replaceChildren()
    node.style.display = 'block'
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
      const retry = document.createElement('button')
      retry.textContent = 'Try again'
      retry.style.cssText = 'padding:6px 14px;border-radius:999px;border:0;cursor:pointer;' +
        'background:#ff8a4c;color:#2a0f05;font-weight:600'
      retry.addEventListener('click', () => { delete node.dataset.ready; cover(node) })
      box.append(retry)
    }
    node.append(box)
  }
  const studio = studioBase()
  say('Opening GitRadar Studio…')
  // no-cors: the answer is opaque, but the request only succeeds if the server is listening.
  fetch(studio + '/api/health', { mode: 'no-cors', cache: 'no-store' }).then(() => {
    node.replaceChildren()
    node.style.display = 'none'
    // The frame may have loaded the browser's error page before the server was up: load it again.
    if (frame) frame.src = studio + '/'
  }).catch(() => {
    say('GitRadar Studio is not running at ' + studio + '. Start it, then try again:',
      'python3 scripts/gitradar-studio.py serve --settings <your settings file>')
  })
}

function StudioPage() {
  return el('div', { style: { position: 'relative', height: '100%', width: '100%', background: '#0e0b0c' } },
    jsx(SandboxedFrame, {
      src: studioBase() + '/',
      title: 'GitRadar Studio',
      sandbox: SANDBOX,
      ref: node => { frame = node },
      style: { border: 0, display: 'block', width: '100%', height: '100%', background: '#0e0b0c' }
    }),
    el('div', { ref: cover, style: { position: 'absolute', inset: 0, background: '#0e0b0c', overflow: 'auto' } }))
}

export default {
  id: 'gitradar-studio',
  name: 'GitRadar Studio',
  description: "Today's finds, your ideas and the library, from GitRadar on this machine.",
  register(ctx) {
    host = ctx
    ctx.addEventListener(window, 'message', onMessage)
    ctx.onDispose(() => { host = null; frame = null })
    ctx.registerMany([
      { id: 'gitradar-page', area: ROUTES_AREA, data: { path: PATH }, render: () => el(StudioPage, {}) },
      { id: 'gitradar-nav', area: SIDEBAR_NAV_AREA, data: { path: PATH, label: 'GitRadar', codicon: 'telescope' } }
    ])
  }
}
