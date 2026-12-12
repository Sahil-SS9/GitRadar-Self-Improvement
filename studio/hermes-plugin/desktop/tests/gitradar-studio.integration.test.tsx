// @vitest-environment jsdom
// GitRadar Studio's desktop half, loaded through the real runtime loader: it registers a page and a
// sidebar row; the page shows the studio in the SDK's SandboxedFrame and says how to start the server
// when it does not answer; and a link the studio asks to open goes through the OS door, but only when
// the request comes from that frame and names a web address.
import { cleanup, render } from '@testing-library/react'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'

import { registry } from '@/contrib/registry'

import source from './__fixtures__/gitradar-studio/plugin.js?raw'
import { $pluginRecords } from './plugins-store'
import { loadRuntimePlugin, unloadRuntimePlugin } from './runtime-loader'
import { routeBlobImportsToDataUrls } from './runtime-loader.test-helpers'

const ID = 'gitradar-studio'
const SRC = `plugin:${ID}`
let restoreBlobs = () => {}
const warn = vi.spyOn(console, 'warn')
const error = vi.spyOn(console, 'error')
const openExternal = vi.fn().mockResolvedValue(undefined)

beforeAll(async () => {
  restoreBlobs = routeBlobImportsToDataUrls()
  ;(window as unknown as { hermesDesktop: unknown }).hermesDesktop = { openExternal }
  expect(await loadRuntimePlugin(source, `${ID}/plugin.js`)).toBe(ID)
})
afterAll(() => {
  unloadRuntimePlugin(ID)
  restoreBlobs()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
  openExternal.mockClear()
})

const ours = (area: string) => registry.getArea(area).filter(c => c.source === SRC)
const flush = () => new Promise(resolve => setTimeout(resolve, 0))
const storageKey = `hermes.plugin.${ID}.studioUrl`

function renderPage() {
  const page = ours('routes')[0]
  return render(<div style={{ height: '600px' }}>{page.render!()}</div>)
}

it('loads and registers its page and its sidebar row', () => {
  expect($pluginRecords.get()[ID]).toMatchObject({ status: 'loaded' })
  expect(ours('routes').map(c => c.data)).toEqual([{ path: '/gitradar' }])
  expect(ours('sidebar.nav').map(c => c.data)).toEqual([{ path: '/gitradar', label: 'GitRadar', codicon: 'telescope' }])
})

it('shows the studio in a sandboxed frame once the server answers', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(null))
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage()
  await flush()
  expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:8823/api/health', expect.objectContaining({ mode: 'no-cors' }))
  const frame = container.querySelector('iframe')
  expect(frame?.getAttribute('src')).toBe('http://127.0.0.1:8823/')
  expect(frame?.title).toBe('GitRadar Studio')
  // The SDK's posture: scripts and forms only, so the studio has an opaque origin and cannot reach the app.
  expect(frame?.getAttribute('sandbox')?.split(/\s+/).sort()).toEqual(['allow-forms', 'allow-scripts'])
  expect(container.textContent).not.toContain('not running')
})

it('says how to start the studio when nothing answers, and tries again on request', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('refused')).mockResolvedValue(new Response(null))
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage()
  await flush()
  expect(container.textContent).toContain('GitRadar Studio is not running at http://127.0.0.1:8823')
  ;(container.querySelector('button') as HTMLButtonElement).click()
  await flush()
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(container.textContent).not.toContain('not running')
})

it('never frames an address on another machine', async () => {
  localStorage.setItem(storageKey, JSON.stringify('http://10.0.0.5:8823'))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null)))
  const { container } = renderPage()
  await flush()
  expect(container.querySelector('iframe')?.getAttribute('src')).toBe('http://127.0.0.1:8823/')
})

it('follows a different loopback port when one is set in its storage', async () => {
  localStorage.setItem(storageKey, JSON.stringify('http://localhost:9000'))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null)))
  const { container } = renderPage()
  await flush()
  expect(container.querySelector('iframe')?.getAttribute('src')).toBe('http://localhost:9000/')
})

it('opens a web link the studio frame asks for, and nothing else', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null)))
  const { container } = renderPage()
  await flush()
  const frame = container.querySelector('iframe') as HTMLIFrameElement
  const ask = (data: unknown, source: MessageEventSource | null) =>
    window.dispatchEvent(new MessageEvent('message', { data, source }))
  ask({ type: 'gitradar-studio:open', url: 'https://github.com/owner/repo' }, frame.contentWindow)
  ask({ type: 'gitradar-studio:open', url: 'file:///etc/passwd' }, frame.contentWindow)
  ask({ type: 'gitradar-studio:open', url: 'javascript:alert(1)' }, frame.contentWindow)
  ask({ type: 'gitradar-studio:open', url: 'https://example.com/elsewhere' }, window)
  ask({ type: 'something-else', url: 'https://example.com/' }, frame.contentWindow)
  await flush()
  expect(openExternal.mock.calls.map(c => c[0])).toEqual(['https://github.com/owner/repo'])
})

it('logged no React key or render error', () => {
  const said = [...warn.mock.calls, ...error.mock.calls].map(c => String(c[0]))
  expect(said.filter(s => /Each child|key|failed to render|runtime load failed/.test(s))).toEqual([])
})
