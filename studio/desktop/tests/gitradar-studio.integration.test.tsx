// @vitest-environment jsdom
// GitRadar Studio's desktop half, loaded through the real runtime loader: it registers a page and a
// sidebar row, the page frames the studio when the server answers, and says how to start it when not.
import { cleanup, render } from '@testing-library/react'
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest'

import { Slot as ContribSlot } from '@/contrib/react/slot'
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

beforeAll(async () => {
  restoreBlobs = routeBlobImportsToDataUrls()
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
})

const ours = (area: string) => registry.getArea(area).filter(c => c.source === SRC)
const flush = () => new Promise(resolve => setTimeout(resolve, 0))

function renderPage() {
  const page = ours('routes')[0]
  return render(<div style={{ height: '600px' }}>{page.render!()}</div>)
}

it('loads and registers its page and its sidebar row', () => {
  expect($pluginRecords.get()[ID]).toMatchObject({ status: 'loaded' })
  expect(ours('routes').map(c => c.data)).toEqual([{ path: '/gitradar' }])
  expect(ours('sidebar.nav').map(c => c.data)).toEqual([{ path: '/gitradar', label: 'GitRadar', codicon: 'telescope' }])
})

it('frames the studio once the server answers', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(null))
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage()
  await flush()
  expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:8823/api/health', expect.objectContaining({ mode: 'no-cors' }))
  const frame = container.querySelector('iframe')
  expect(frame?.getAttribute('src')).toBe('http://127.0.0.1:8823/')
  expect(frame?.title).toBe('GitRadar Studio')
})

it('says how to start the studio when nothing answers, and tries again on request', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('refused')).mockResolvedValue(new Response(null))
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage()
  await flush()
  expect(container.textContent).toContain('GitRadar Studio is not running at http://127.0.0.1:8823')
  expect(container.querySelector('iframe')).toBeNull()
  ;(container.querySelector('button') as HTMLButtonElement).click()
  await flush()
  expect(container.querySelector('iframe')).not.toBeNull()
})

it('never frames an address on another machine', async () => {
  localStorage.setItem('gitradar-studio.url', 'http://10.0.0.5:8823')
  const fetch = vi.fn().mockResolvedValue(new Response(null))
  vi.stubGlobal('fetch', fetch)
  const { container } = renderPage()
  await flush()
  expect(container.querySelector('iframe')?.getAttribute('src')).toBe('http://127.0.0.1:8823/')
})

it('follows a different loopback port when one is set', async () => {
  localStorage.setItem('gitradar-studio.url', 'http://localhost:9000')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null)))
  const { container } = renderPage()
  await flush()
  expect(container.querySelector('iframe')?.getAttribute('src')).toBe('http://localhost:9000/')
})

it('logged no React key or render error', () => {
  const said = [...warn.mock.calls, ...error.mock.calls].map(c => String(c[0]))
  expect(said.filter(s => /Each child|key|failed to render|runtime load failed/.test(s))).toEqual([])
})
