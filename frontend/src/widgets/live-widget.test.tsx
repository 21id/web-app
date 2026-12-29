// @vitest-environment jsdom
import { act } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, calls, click, find, fire, page, refusal, routes, sent, settle, setup, show, shows, until, offline } from '../../test/harness'
import { LiveWidget } from './live-widget'
import { WidgetFrame } from './widget-frame'
import type { WidgetCard } from './layout'

setup()

const widget: WidgetCard = {
  id: 'w1', key: 'pulse', app: { id: 'a1', slug: 'pulse', name: 'Pulse app', icon_url: '' }, title: 'Campus pulse', description: 'What is on',
  sizes: ['small'], refresh_seconds: 300, has_data: true, frame_url: 'https://pulse.21app.uz/widget', open: '/today',
}
const scope = { id: 'email', title: 'Email', description: 'Your email', sensitive: false, locked: false }
const answer = (at = new Date().toISOString(), data: unknown = { n: 1 }) => ({ data, at, next_at: null })
const remove = vi.fn()
const live = (extra: Partial<WidgetCard> = {}) => <LiveWidget widget={{ ...widget, ...extra }} size="small" account="me" student={{ nickname: 'neo' }} remove={remove} />

type Heard = { type: string; code?: string; data?: unknown; theme?: string }
let heard: Heard[]
let port: MessagePort
const frame = () => document.querySelector('iframe')!
const say = (type: string) => act(async () => { window.dispatchEvent(new MessageEvent('message', { data: { type }, origin: 'null', source: frame().contentWindow })) })
/** The widget inside the frame announces itself and listens. */
async function ready() {
  const post = vi.spyOn(frame().contentWindow!, 'postMessage').mockImplementation(() => undefined)
  await say('21id:widget-ready')
  port = (post.mock.calls[0] as unknown as [unknown, string, MessagePort[]])[2][0]
  port.onmessage = ({ data }) => heard.push(data)
  await settle(5)
}
const fromWidget = async (message: object) => { port.postMessage(message); await settle(5) }
beforeEach(() => { heard = [] })

describe('a widget with data', () => {
  it('sends the answer to the frame and asks again on request', async () => {
    routes['POST /widgets/w1/data'] = answer()
    await show(live())
    expect(sent('POST')).toHaveLength(0)
    await ready()
    await until(() => heard.some(message => message.type === '21id:widget-data'), 'data')
    expect(sent('POST')[0].body).toEqual({ refresh: false })
    await click('Refresh Campus pulse')
    await until(() => sent('POST').length === 2, 'asked again')
    expect(sent('POST')[1].body).toEqual({ refresh: true })
    await fromWidget({ type: '21id:widget-refresh' })
    expect(sent('POST')).toHaveLength(2)
  })

  it.each([
    [refusal(504, 'x', 'widget_backend_timeout'), 'The app took too long to answer.'],
    [refusal(502, 'x', 'widget_backend_failed'), 'The app did not answer.'],
    [refusal(401, 'x'), 'The app did not answer.'],
  ])('says what went wrong before any data: %#', async (route, message) => {
    routes['POST /widgets/w1/data'] = route
    await show(live())
    await ready()
    await shows(message)
    routes['POST /widgets/w1/data'] = answer()
    await click('Try again')
    await until(() => !page().includes(message), 'recovers')
  })

  it('keeps old data with its time when the device goes offline', async () => {
    routes['POST /widgets/w1/data'] = answer('2020-05-01T10:00:00Z')
    await show(live())
    await ready()
    await shows('Data from')
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    routes['POST /widgets/w1/data'] = offline()
    await click('Refresh Campus pulse')
    await until(() => document.querySelector('.widget-note[title="You are offline"]'), 'offline')
    expect(find('Try again')).toBeUndefined()
    expect(heard.some(message => message.type === '21id:widget-error')).toBe(true)
  })

  it('says when the next update is allowed', async () => {
    routes['POST /widgets/w1/data'] = refusal(429, 'x', 'rate_limited', { retry_after: 120 })
    await show(live())
    await ready()
    await shows('Next update at')
  })

  it('offers to remove a widget that no longer exists', async () => {
    routes['POST /widgets/w1/data'] = refusal(404, 'x', 'widget_not_found')
    await show(live())
    await ready()
    await shows('This widget is not available now.')
    expect(find('Refresh Campus pulse')).toBeUndefined()
    await click('Remove')
    expect(remove).toHaveBeenCalled()
  })

  it('asks only while on screen in an open tab', async () => {
    let seen!: (visible: boolean) => Promise<void>
    const gone = vi.fn()
    vi.stubGlobal('IntersectionObserver', class {
      constructor(callback: (entries: { isIntersecting: boolean }[]) => void) { seen = visible => act(async () => callback([{ isIntersecting: visible }])) }
      observe() {}
      disconnect = gone
    })
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    routes['POST /widgets/w1/data'] = answer()
    await show(live())
    await ready()
    await seen(true)
    await settle(5)
    expect(sent('POST')).toHaveLength(0)
    hidden.mockReturnValue(false)
    await fire(document, new Event('visibilitychange'))
    await until(() => sent('POST').length === 1, 'asks')
    await show(null)
    expect(gone).toHaveBeenCalled()
  })

  it('needs no data for a static widget', async () => {
    await show(live({ has_data: false }))
    await ready()
    expect(calls).toHaveLength(0)
    expect(find('Refresh Campus pulse')).toBeUndefined()
  })
})

describe('a widget waiting for permission', () => {
  const locked = () => show(live({ consent: 'required' }))

  it('just opens when the permission was already given elsewhere', async () => {
    routes['POST /widgets/w1/data'] = answer()
    await locked()
    await click('Allow access')
    await until(() => document.querySelector('iframe'), 'opened')
  })

  it('says why it cannot ask', async () => {
    routes['POST /widgets/w1/data'] = refusal(500, 'Data is down')
    await locked()
    await click('Allow access')
    await shows('Data is down')
    routes['POST /widgets/w1/data'] = refusal(409, 'x', 'consent_required', { scopes: [scope] })
    routes['GET /public/widgets'] = { items: [] }
    await click('Allow access')
    await shows('This widget is not available now.')
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('locks again when the permission was taken back, and can be declined', async () => {
    routes['POST /widgets/w1/data'] = refusal(409, 'x', 'consent_required', { scopes: [scope] })
    routes['GET /public/widgets'] = { items: [{ ...widget, scopes: [{ id: 'email', title: 'Email', description: 'Your email', sensitive: false }], demo: {} }] }
    await show(live())
    await ready()
    await shows('The widget needs your permission')
    expect(find('Refresh Campus pulse')).toBeUndefined()
    await click('Allow access')
    await click('Cancel', document.querySelector('dialog')!)
    expect(document.querySelector('dialog')).toBeNull()
    expect(button('Allow access')).toBeTruthy()
  })
})

describe('the frame of a widget', () => {
  const bare = (props: Partial<Parameters<typeof WidgetFrame>[0]> = {}) => show(<WidgetFrame widget={widget} size="small" {...props} />)

  it('refuses an address that could be the portal itself', async () => {
    await bare({ widget: { ...widget, frame_url: 'http://localhost:3000/widget' } })
    expect(page()).toContain('This app has an address that 21ID will not open.')
    expect(find('Try again')).toBeUndefined()
  })

  it('offers a fresh frame after the widget goes away', async () => {
    const reload = vi.fn()
    await bare({ reload })
    await ready()
    expect(document.querySelector('.widget-loading')).toBeNull()
    await say('21id:widget-gone')
    expect(page()).toContain('The widget did not answer.')
    await click('Try again')
    expect(reload).toHaveBeenCalled()
    expect(frame().hasAttribute('data-ready')).toBe(false)
    await say('21id:widget-gone')
  })

  it('says when the browser cannot run widgets', async () => {
    const unsupported = vi.fn()
    await bare({ unsupported })
    await say('21id:widget-unsupported')
    expect(page()).toContain('This browser can’t show widgets yet.')
    expect(unsupported).toHaveBeenCalled()
  })

  it('tells the widget when the theme changes', async () => {
    await bare({ demo: { data: { n: 2 } } })
    await ready()
    document.documentElement.dataset.theme = 'light'
    await fire(window, new Event('21id:themechange'))
    await settle(5)
    delete document.documentElement.dataset.theme
    expect(heard.at(-1)).toMatchObject({ type: '21id:widget-init', theme: 'light' })
  })

  it('opens its app only after a click inside the frame', async () => {
    const assign = vi.fn()
    const real = location
    const active = { isActive: false }
    Object.defineProperty(navigator, 'userActivation', { configurable: true, value: active })
    await bare()
    await ready()
    vi.stubGlobal('location', { origin: real.origin, protocol: real.protocol, hostname: real.hostname, host: real.host, href: real.href, assign })
    await fromWidget({ type: '21id:widget-open', path: '/news' })
    expect(assign).not.toHaveBeenCalled()
    active.isActive = true
    frame().focus()
    await fromWidget({ type: '21id:widget-open', path: '//evil.example' })
    expect(assign).not.toHaveBeenCalled()
    await fromWidget({ type: '21id:widget-open' })
    expect(assign).toHaveBeenLastCalledWith('/mini/pulse')
    expect(JSON.parse(sessionStorage.getItem('21id:open-path')!)).toEqual({ slug: 'pulse', path: '/today' })
    await fromWidget({ type: '21id:widget-open', path: '/news' })
    expect(JSON.parse(sessionStorage.getItem('21id:open-path')!)).toEqual({ slug: 'pulse', path: '/news' })
  })

  it('lets a preview lead only to the start page of the app', async () => {
    const assign = vi.fn()
    const real = location
    Object.defineProperty(navigator, 'userActivation', { configurable: true, value: { isActive: true } })
    await bare({ demo: { data: {} } })
    await ready()
    vi.stubGlobal('location', { origin: real.origin, protocol: real.protocol, hostname: real.hostname, host: real.host, href: real.href, assign })
    sessionStorage.setItem('21id:open-path', 'old')
    frame().focus()
    await fromWidget({ type: '21id:widget-open', path: '/news' })
    expect(assign).toHaveBeenCalledWith('/mini/pulse')
    expect(sessionStorage.getItem('21id:open-path')).toBeNull()
  })
})
