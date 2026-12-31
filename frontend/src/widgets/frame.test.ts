// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { connectFrame, frameAddress } from './frame'
import { openPath, sendOpenPath, takeOpenPath } from './open-path'

let sent: { data: unknown; target: string; port: MessagePort }[]
let frame: HTMLIFrameElement
let inner: { postMessage: (data: unknown, target: string, ports: MessagePort[]) => void }
let stop: (() => void) | undefined
const on = { ready: vi.fn(), gone: vi.fn(), unsupported: vi.fn(), refresh: vi.fn(), open: vi.fn() }
const pause = (ms = 20) => new Promise(resolve => setTimeout(resolve, ms))
const say = (data: unknown, from: { source?: unknown; origin?: string } = {}) =>
  window.dispatchEvent(Object.assign(new Event('message'), { data, source: inner, origin: 'null', ...from }))
const start = (demo?: { data?: unknown }, wait?: number) => {
  const connection = connectFrame(frame, { size: 'small', theme: 'light', lang: 'ru' }, demo, on, wait)
  stop = connection.stop
  return connection
}
const hear = () => {
  const heard: { type: string; [key: string]: unknown }[] = []
  sent[0].port.onmessage = ({ data }) => heard.push(data)
  return heard
}

beforeEach(() => {
  sent = []
  vi.clearAllMocks()
  frame = document.createElement('iframe')
  inner = { postMessage: (data, target, [port]) => { sent.push({ data, target, port }) } }
  frame.src = 'https://demo.21app.uz/_21id/widget/1/pulse'
  Object.defineProperty(frame, 'contentWindow', { value: inner })
})
afterEach(() => { stop?.(); for (const { port } of sent) port.close() })

describe('widget frame', () => {
  it('stops at once and for good when the browser cannot run widgets', async () => {
    start(undefined, 5)
    frame.dispatchEvent(new Event('load'))
    say({ type: '21id:widget-unsupported' }, { source: window })
    expect(on.unsupported).not.toHaveBeenCalled()
    say({ type: '21id:widget-unsupported' })
    say({ type: '21id:widget-ready' })
    await pause()
    expect(on.unsupported).toHaveBeenCalledTimes(1)
    expect(on.gone).not.toHaveBeenCalled()
    expect(sent).toEqual([])
  })

  it('ignores messages from another window and from a page that has an origin', () => {
    start()
    say({ type: '21id:widget-ready' }, { source: window })
    say({ type: '21id:widget-ready' }, { origin: 'https://demo.21app.uz' })
    say({ type: '21id:widget-gone' }, { source: window })
    say(null)
    expect(sent).toEqual([])
    expect(on.gone).not.toHaveBeenCalled()
  })

  it('gives one private port, says how to look and sends live data only when told', async () => {
    const connection = start()
    say({ type: '21id:widget-ready' })
    say({ type: '21id:widget-ready' })
    expect(sent).toHaveLength(1)
    expect(sent[0]).toMatchObject({ data: { type: '21id:widget-port' }, target: '*' })
    const heard = hear()
    connection.update({ size: 'wide', theme: 'dark', lang: 'ru' })
    connection.data({ free: 1 }, '2026-01-01T00:00:00Z')
    connection.error('widget_backend_failed')
    await pause()
    expect(heard).toEqual([
      { type: '21id:widget-init', size: 'small', theme: 'light', lang: 'ru', demo: false },
      { type: '21id:widget-init', size: 'wide', theme: 'dark', lang: 'ru', demo: false },
      { type: '21id:widget-data', data: { free: 1 }, at: '2026-01-01T00:00:00Z' },
      { type: '21id:widget-error', code: 'widget_backend_failed' },
    ])
  })

  it('sends the demo by itself in demo mode, and nothing for a widget without data', async () => {
    start({ data: { free: 4 } })
    say({ type: '21id:widget-ready' })
    const heard = hear()
    await pause()
    expect(heard.map(message => message.type)).toEqual(['21id:widget-init', '21id:widget-data'])
    expect(heard[0].demo).toBe(true)
    expect(heard[1].data).toEqual({ free: 4 })
    stop!()
    sent[0].port.close()
    sent = []
    start({})
    say({ type: '21id:widget-ready' })
    const silent = hear()
    await pause()
    expect(silent.map(message => message.type)).toEqual(['21id:widget-init'])
  })

  it('closes the port when a second document takes the frame', async () => {
    const connection = start()
    say({ type: '21id:widget-ready' })
    const heard = hear()
    await pause()
    say({ type: '21id:widget-gone' })
    say({ type: '21id:widget-gone' })
    expect(on.gone).toHaveBeenCalledTimes(1)
    connection.data({ secret: 1 }, '2026-01-01T00:00:00Z')
    sent[0].port.postMessage({ type: '21id:widget-refresh' })
    await pause()
    expect(heard).toHaveLength(1)
    expect(on.refresh).not.toHaveBeenCalled()
  })

  it('reports a widget that never answers, counted from the load of its page', async () => {
    start(undefined, 10)
    await pause(40)
    expect(on.gone).not.toHaveBeenCalled()
    frame.dispatchEvent(new Event('load'))
    await pause(40)
    expect(on.gone).toHaveBeenCalledTimes(1)
  })

  it('passes on refresh, and open only with a path of the app', async () => {
    start()
    say({ type: '21id:widget-ready' })
    const { port } = sent[0]
    for (const path of ['//evil.example', '/\\evil.example', '/%2fevil.example', 'https://evil.example', 7]) port.postMessage({ type: '21id:widget-open', path })
    port.postMessage('x')
    port.postMessage({ type: '21id:widget-refresh' })
    await pause()
    expect(on.open).not.toHaveBeenCalled()
    expect(on.refresh).toHaveBeenCalledTimes(1)
    port.postMessage({ type: '21id:widget-open' })
    port.postMessage({ type: '21id:widget-open', path: '/peers' })
    await pause()
    expect(on.open.mock.calls).toEqual([[undefined], ['/peers']])
  })

  it('accepts only a path that stays in the app', () => {
    const app = 'https://demo.21app.uz/'
    for (const path of ['/', '/peers', '/peers/anna?tab=skills&x=1', '/a%20b', '/%D0%BF%D0%B8%D1%80']) expect(openPath(path, app), path).toBe(path)
    const bad = ['', 'peers', '//evil.example', '/\\evil.example', '\\\\evil.example', '/%2Fevil.example', '/%5Cevil.example', '/%2f%2fevil.example', '/a//b', '/../x', '/%2e%2e/x',
      'https://evil.example/', 'javascript:alert(1)', '/a\nb', '/%0d%0aSet-Cookie', '/a\u0000', '/a\tb', ' /a', '/a b', '/a#b', '/%', '/%zz', '/' + 'a'.repeat(300), null, 7, {}]
    for (const path of bad) expect(openPath(path, app), String(path)).toBeUndefined()
    expect(openPath('/x', 'not an address')).toBeUndefined()
  })

  it('hands the path to the next page once, and only to the same app', () => {
    sendOpenPath('demo', '/peers')
    expect(takeOpenPath('other')).toBeUndefined()
    sendOpenPath('demo', '/peers')
    expect(takeOpenPath('demo')).toBe('/peers')
    expect(takeOpenPath('demo')).toBeUndefined()
    sessionStorage.setItem('21id:open-path', '{')
    expect(takeOpenPath('demo')).toBeUndefined()
  })

  it('frames only addresses of apps', () => {
    expect(frameAddress('https://demo.21app.uz/_21id/widget/1/pulse')).toBe(true)
    for (const url of ['javascript:alert(1)', 'https://app.21id.uz/x', location.origin + '/x', '/x', '']) expect(frameAddress(url), url).toBe(false)
  })
})
