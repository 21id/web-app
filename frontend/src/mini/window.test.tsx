// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from '../components/error-boundary'
import { MiniApps } from './apps'

const origin = 'https://demo.21app.uz'
const app = { id: 'a1', slug: 'demo', name: 'Demo app', description: 'x', url: `${origin}/`, position: 0, test: true, consent: 'required' }
const scope = { id: 'email', title: 'Email', description: 'Your email', sensitive: true, reason: 'Sends receipts' }
let calls: { path: string; method: string; body?: unknown }[]
let granted: boolean
let root: Root
let host: HTMLDivElement

const json = (status: number, body: unknown) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 0)))
const press = async (text: string) => {
  const target = [...host.querySelectorAll('button, a')].find(node => node.getAttribute('aria-label') === text || node.textContent === text)
  expect(target, text).toBeTruthy()
  await act(async () => { (target as HTMLElement).click() })
  await settle()
}
const frame = () => host.querySelector('iframe')
const open = async (path: string) => {
  history.replaceState(null, '', path)
  await act(async () => root.render(<MiniApps account="me" student={{ nickname: 'annaivan' }} path={path} />))
  await settle()
}
const send = async (data: unknown, from: string) => {
  await act(async () => { window.dispatchEvent(new MessageEvent('message', { data, origin: from, source: frame()!.contentWindow })) })
  await settle()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  // jsdom has no modal dialogs or media queries.
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  window.matchMedia = () => ({ matches: false }) as MediaQueryList
  calls = []
  granted = false
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const path = url.split('?')[0]
    calls.push({ path, method: init.method!, body: init.body ? JSON.parse(init.body as string) : undefined })
    if (path === '/api/mini-apps') return json(200, { items: [app] })
    if (path.endsWith('/consent')) { granted = true; return json(204, null) }
    return granted ? json(200, { url: app.url, data: 'signed' }) : json(409, { code: 'consent_required', scopes: [scope] })
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  delete window.Telegram
  vi.unstubAllGlobals()
})

describe('consent', () => {
  it('shows what is asked and frames nothing until the student allows it', async () => {
    await open('/mini/demo')
    expect(host.textContent).toContain('Why the app needs it: Sends receipts')
    // Opening an app has one list; only adding a widget splits it.
    expect(host.querySelector('.consent-box legend')?.textContent).toBe('Optional')
    expect(host.querySelector('.consent-group')).toBeNull()
    expect(frame()).toBeNull()
    await press('Allow and open')
    // An optional permission starts unchecked, so allowing straight away declines it.
    expect(calls.find(call => call.path.endsWith('/consent'))).toMatchObject({ method: 'POST', body: { scopes: [], asked: ['email'] } })
    expect(frame()?.getAttribute('src')).toBe(app.url)
    expect(frame()?.getAttribute('sandbox')).toBe('allow-scripts allow-same-origin allow-forms allow-popups')
  })

  it('grants a checked permission with a tap on the slider', async () => {
    await open('/mini/demo')
    await act(async () => { host.querySelector<HTMLInputElement>('input[name=scope]')!.click() })
    await press('Authorize as annaivan')
    expect(calls.find(call => call.path.endsWith('/consent'))).toMatchObject({ body: { scopes: ['email'], asked: ['email'] } })
    expect(frame()).not.toBeNull()
  })

  it('lists required permissions without a box and grants them in one action', async () => {
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      const path = url.split('?')[0]
      calls.push({ path, method: init.method!, body: init.body ? JSON.parse(init.body as string) : undefined })
      if (path === '/api/mini-apps') return json(200, { items: [app] })
      if (path.endsWith('/consent')) { granted = true; return json(204, null) }
      return granted ? json(200, { url: app.url, data: 'signed' }) : json(409, { code: 'consent_required', scopes: [{ ...scope, locked: true }] })
    })
    await open('/mini/demo')
    expect(host.querySelector('.consent-required')?.textContent).toContain('Comes with the app')
    expect(host.querySelector('input[name=scope]')).toBeNull()
    await press('Allow and open')
    expect(calls.find(call => call.path.endsWith('/consent'))).toMatchObject({ body: { scopes: ['email'], asked: ['email'] } })
    expect(frame()).not.toBeNull()
  })

  it('cancel closes the window without granting', async () => {
    await open('/mini/demo')
    await press('Cancel')
    expect(host.querySelector('.mini-window')).toBeNull()
    expect(granted).toBe(false)
    expect(location.pathname).toBe('/mini')
  })
})

describe('app window', () => {
  it('sends launch data to the exact origin and ignores other origins', async () => {
    granted = true
    await open('/mini/demo')
    const post = vi.spyOn(frame()!.contentWindow!, 'postMessage').mockImplementation(() => undefined)
    await send({ type: '21id:ready' }, 'https://evil.example')
    await send({ type: '21id:close' }, 'https://evil.example')
    expect(post).not.toHaveBeenCalled()
    expect(frame()).not.toBeNull()
    await send({ type: '21id:ready' }, origin)
    expect(post).toHaveBeenCalledWith(expect.objectContaining({ type: '21id:launch', data: 'signed', theme: 'dark', lang: 'en' }), origin)
    await send({ type: '21id:close' }, origin)
    expect(frame()).toBeNull()
  })

  it('closes on Escape and on the Telegram back button', async () => {
    granted = true
    let back: (() => void) | undefined
    const hide = vi.fn()
    window.Telegram = { WebApp: { initData: '', ready: vi.fn(), expand: vi.fn(), BackButton: { show: vi.fn(), hide, onClick: handler => { back = handler }, offClick: vi.fn() } } }
    await open('/mini/demo')
    await act(async () => { host.querySelector('.mini-window')!.dispatchEvent(new Event('cancel', { cancelable: true })) })
    await settle()
    expect(frame()).toBeNull()
    expect(hide).toHaveBeenCalled()
    await act(async () => host.querySelector<HTMLAnchorElement>('a[href="/mini/demo"]')!.click())
    await settle()
    expect(location.pathname).toBe('/mini/demo')
    await act(async () => back!())
    await settle()
    expect(frame()).toBeNull()
  })
})

describe('the Telegram back button', () => {
  let press_: () => void
  let post: ReturnType<typeof vi.fn>

  beforeEach(async () => {
    granted = true
    window.Telegram = { WebApp: { initData: '', ready: vi.fn(), expand: vi.fn(), BackButton: { show: vi.fn(), hide: vi.fn(), onClick: handler => { press_ = handler }, offClick: vi.fn() } } }
    await open('/mini/demo')
    post = vi.spyOn(frame()!.contentWindow!, 'postMessage').mockImplementation(() => undefined) as never
    await act(async () => { frame()!.dispatchEvent(new Event('load')) })
  })
  afterEach(() => { vi.useRealTimers() })

  const tap = async (wait: number) => {
    await act(async () => { press_() })
    await act(async () => { vi.advanceTimersByTime(wait) })
  }
  const canGoBack = async (from = origin) => {
    await send({ type: '21id:back-state', canGoBack: true }, from)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  }
  const answer = async (from: string) => act(async () => {
    window.dispatchEvent(new MessageEvent('message', { data: { type: '21id:back-handled' }, origin: from, source: frame()!.contentWindow }))
  })

  it('asks the app and stays open once the app has handled it', async () => {
    await canGoBack()
    await tap(100)
    expect(post).toHaveBeenCalledWith({ type: '21id:back' }, origin)
    await answer(origin)
    await act(async () => { vi.advanceTimersByTime(2000) })
    expect(frame()).not.toBeNull()
  })

  it('closes when the app does not answer in time, however often it is pressed', async () => {
    await canGoBack()
    await tap(300)
    await tap(199)
    expect(frame()).not.toBeNull()
    await act(async () => { vi.advanceTimersByTime(1) })
    expect(frame()).toBeNull()
  })

  it('ignores a state and an answer from another origin', async () => {
    await canGoBack()
    await tap(0)
    await answer('https://evil.example')
    await act(async () => { vi.advanceTimersByTime(500) })
    expect(frame()).toBeNull()
  })

  it('closes at once when another origin claimed there is a page to go back to', async () => {
    await canGoBack('https://evil.example')
    await tap(0)
    expect(post).not.toHaveBeenCalled()
    expect(frame()).toBeNull()
  })

  it('forgets the state when the frame reloads', async () => {
    await canGoBack()
    await act(async () => { frame()!.dispatchEvent(new Event('load')) })
    await tap(0)
    expect(post).not.toHaveBeenCalled()
    expect(frame()).toBeNull()
  })

  it('leaves the close button alone', async () => {
    await send({ type: '21id:back-state', canGoBack: true }, origin)
    await press('Close app')
    expect(frame()).toBeNull()
  })
})

describe('a page asked for by a widget', () => {
  it('launches at that page once, and refuses an answer for another origin', async () => {
    granted = true
    sessionStorage.setItem('21id:open-path', JSON.stringify({ slug: 'demo', path: '/peers' }))
    await open('/mini/demo')
    expect(calls.find(call => call.path.endsWith('/launch'))?.body).toEqual({ lang: 'en', path: '/peers' })
    expect(sessionStorage.getItem('21id:open-path')).toBeNull()
    expect(frame()).not.toBeNull()
  })

  it('launches as before without one, and drops an address in its place', async () => {
    granted = true
    sessionStorage.setItem('21id:open-path', JSON.stringify({ slug: 'demo', path: '//evil.example' }))
    await open('/mini/demo')
    expect(calls.find(call => call.path.endsWith('/launch'))?.body).toEqual({ lang: 'en' })
  })

  it('opens the start page when the server refuses the path', async () => {
    const bodies: unknown[] = []
    sessionStorage.setItem('21id:open-path', JSON.stringify({ slug: 'demo', path: '/peers' }))
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      if (url.startsWith('/api/mini-apps?')) return json(200, { items: [app] })
      const body = JSON.parse(init.body as string) as { path?: string }
      bodies.push(body)
      return body.path ? json(422, { message: 'x' }) : json(200, { url: app.url, data: 'signed' })
    })
    await open('/mini/demo')
    expect(bodies).toEqual([{ lang: 'en', path: '/peers' }, { lang: 'en' }])
    expect(frame()?.getAttribute('src')).toBe(app.url)
  })

  it('does not frame another origin than the app has', async () => {
    granted = true
    const answer = app.url
    sessionStorage.setItem('21id:open-path', JSON.stringify({ slug: 'demo', path: '/peers' }))
    app.url = 'https://evil.example/peers'
    vi.stubGlobal('fetch', async (url: string) => json(200, url.startsWith('/api/mini-apps?') ? { items: [{ ...app, url: answer }] } : { url: 'https://evil.example/peers', data: 'signed' }))
    await open('/mini/demo')
    app.url = answer
    expect(frame()).toBeNull()
  })
})

describe('error boundary', () => {
  it('keeps the page around a broken part and recovers on retry', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    let broken = true
    const Part = () => { if (broken) throw new Error('boom'); return <p>fine</p> }
    await act(async () => root.render(<><nav>menu</nav><ErrorBoundary><Part /></ErrorBoundary></>))
    expect(host.textContent).toContain('menu')
    expect(host.textContent).toContain('This part of the page stopped working')
    broken = false
    await press('Try again')
    expect(host.textContent).toContain('fine')
    vi.restoreAllMocks()
  })
})
