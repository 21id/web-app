// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import { Home } from '../pages/home'
import { WidgetReview } from '../pages/admin/widgets'
import { WidgetMarket } from './market'
import { WidgetOwner } from './owner'

const student = { id: 'me', nickname: 'annaivan', name: 'Anna', surname: 'Ivan', photo_url: 'x', campus: 'Demo', wave: '1', tribe_name: '', card: null, communities: [], apps: [], grants: [], grants_available: true, telegram_linked: true } as unknown as Student
const widget = { id: 'w1', key: 'pulse', app: { id: 'a1', name: 'Pulse app', icon_url: '', slug: 'pulse' }, title: 'Campus pulse', description: 'Who is here', sizes: ['small', 'wide'], refresh_seconds: 120, has_data: true, frame_url: 'https://pulse.21app.uz/_21id/widget/1/pulse' }
const scope = { id: 'email', title: 'Email', description: 'Your email', sensitive: true, locked: false }
const open = { ...widget, scopes: [scope], demo: { today: 42 } }
const builtin = (ref: string) => ({ id: 'builtin:' + ref, kind: 'builtin', ref, size: 'wide' })
const placed = (extra: object = {}) => ({ id: 'app:w1', kind: 'app', ref: 'w1', size: 'small', widget: { ...widget, consent: 'none' }, ...extra })
type Body = { [key: string]: unknown; revision: number; items: { kind: string; ref: string }[] }
type Call = { path: string; method: string; body?: Body }

let calls: Call[]
let server: Record<string, (call: Call) => [number, unknown]>
let root: Root
let host: HTMLDivElement
const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 5)))
const show = async (node: React.ReactNode) => { await act(async () => root.render(node)); await settle() }
const find = (text: string) => [...document.querySelectorAll<HTMLElement>('button, a')].find(node => node.getAttribute('aria-label') === text || node.textContent === text)
const press = async (text: string) => {
  expect(find(text), text).toBeTruthy()
  await act(async () => { find(text)!.click() })
  await settle()
}
const sent = (method: string, path: string) => calls.filter(call => call.method === method && call.path === path)
const order = () => [...host.querySelectorAll('[data-item]')].map(node => node.getAttribute('data-item'))
const dashboard = (revision: number, items: object[]) => { server['GET /api/me/dashboard'] = () => [200, { revision, items }] }

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  Element.prototype.scrollIntoView = () => undefined
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  window.matchMedia = () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }) as unknown as MediaQueryList
  calls = []
  server = {
    'GET /api/mini-apps': () => [200, { items: [{ id: 'a1', slug: 'pulse', name: 'Pulse app', description: '', url: 'https://pulse.21app.uz/', position: 0, test: false, consent: 'none' }] }],
    'GET /api/public/widgets': () => [200, { items: [open] }],
    'GET /api/me/notices': () => [200, { items: [] }],
  }
  dashboard(3, [builtin('card'), builtin('quick'), builtin('todo')])
  server['PUT /api/me/dashboard'] = ({ body }) => [200, { revision: body!.revision + 1, items: body!.items.map(item => item.kind === 'app' ? { ...placed(), ...item } : { id: 'builtin:' + item.ref, ...item }) }]
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const call = { path: url.split('?')[0], method: init.method ?? 'GET', body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined }
    calls.push(call)
    const [status, body] = server[call.method + ' ' + call.path]?.(call) ?? [404, { code: 'x', message: 'missing' }]
    return new Response(status === 204 ? null : JSON.stringify(body), { status })
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('home screen', () => {
  it('reorders with the buttons and saves with the revision it read', async () => {
    await show(<Home student={student} />)
    await press('Edit screen')
    await press('Move Quick actions up')
    expect(order()).toEqual(['builtin:quick', 'builtin:card', 'builtin:todo'])
    expect(document.activeElement?.getAttribute('aria-label')).toBe('Move Quick actions down')
    expect(sent('PUT', '/api/me/dashboard')).toEqual([])
    await press('Done')
    expect(sent('PUT', '/api/me/dashboard')[0].body).toEqual({ revision: 3, items: ['quick', 'card', 'todo'].map(ref => ({ kind: 'builtin', ref, size: 'wide' })) })
    expect(find('Edit screen')).toBeTruthy()
  })

  it('keeps the edit when another tab saved first, and lets the student choose', async () => {
    await show(<Home student={student} />)
    await press('Edit screen')
    await press('Remove To do')
    const save = server['PUT /api/me/dashboard']
    server['PUT /api/me/dashboard'] = () => [409, { code: 'stale_revision', message: 'x' }]
    dashboard(7, [builtin('todo'), builtin('card')])
    await press('Done')
    expect(host.textContent).toContain('Your screen was changed in another tab')
    expect(order()).toEqual(['builtin:card', 'builtin:quick'])
    server['PUT /api/me/dashboard'] = save
    await press('Save my version')
    expect(sent('PUT', '/api/me/dashboard').at(-1)!.body).toMatchObject({ revision: 7, items: [{ ref: 'card' }, { ref: 'quick' }] })
  })

  it('asks before it goes back to the default screen', async () => {
    server['DELETE /api/me/dashboard'] = () => [200, { revision: 0, items: [builtin('card')] }]
    await show(<Home student={student} />)
    await press('Edit screen')
    await press('Reset')
    expect(sent('DELETE', '/api/me/dashboard')).toEqual([])
    await press('Reset screen')
    expect(sent('DELETE', '/api/me/dashboard')).toHaveLength(1)
    expect(order()).toEqual(['builtin:card'])
  })

  it('shows an unavailable widget with a way to remove it', async () => {
    dashboard(3, [builtin('card'), placed({ widget: undefined, unavailable: true })])
    await show(<Home student={student} />)
    expect(host.textContent).toContain('This widget is not available now')
    await press('Remove')
    expect(sent('PUT', '/api/me/dashboard')[0].body!.items).toEqual([{ kind: 'builtin', ref: 'card', size: 'wide' }])
  })

  it('still shows the main blocks when the layout cannot be loaded', async () => {
    server['GET /api/me/dashboard'] = () => [500, { message: 'x' }]
    await show(<Home student={student} />)
    expect(order()).toEqual(['builtin:card', 'builtin:quick', 'builtin:todo', 'builtin:apps'])
    expect(find('Try again')).toBeTruthy()
    expect(find('Edit screen')).toBeFalsy()
  })

  it('asks for access in place of the widget, then loads it', async () => {
    dashboard(3, [placed({ widget: { ...widget, consent: 'required' } })])
    server['POST /api/widgets/w1/data'] = () => [409, { code: 'consent_required', scopes: [scope] }]
    server['POST /api/mini-apps/a1/consent'] = () => [204, null]
    await show(<Home student={student} />)
    expect(host.querySelector('iframe')).toBeNull()
    expect(sent('POST', '/api/widgets/w1/data')).toEqual([])
    await press('Allow access')
    await act(async () => { document.querySelector<HTMLInputElement>('input[name=scope]')!.click() })
    await press('Allow and add')
    expect(sent('POST', '/api/mini-apps/a1/consent')[0].body).toEqual({ scopes: ['email'], asked: ['email'] })
    expect(host.querySelector('iframe')?.getAttribute('sandbox')).toBe('allow-scripts')
  })
})

describe('marketplace', () => {
  it('shows demo data and never asks for real data', async () => {
    await show(<WidgetMarket account="me" student={student} />)
    const frame = host.querySelector('iframe')!
    expect(frame.getAttribute('src')).toBe(widget.frame_url)
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts')
    expect(host.textContent).toContain('Demo data')
    expect(host.textContent).toContain('Email')
    const post = vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation(() => undefined)
    await act(async () => { window.dispatchEvent(new MessageEvent('message', { data: { type: '21id:widget-ready' }, origin: 'null', source: frame.contentWindow })) })
    const [port] = (post.mock.calls[0] as unknown as [unknown, string, MessagePort[]])[2]
    const heard: { type: string; demo?: boolean; data?: unknown }[] = []
    port.onmessage = ({ data }) => heard.push(data)
    port.postMessage({ type: '21id:widget-refresh' })
    await settle()
    expect(heard.map(message => message.type)).toEqual(['21id:widget-init', '21id:widget-data'])
    expect(heard[0].demo).toBe(true)
    expect(heard[1].data).toEqual({ today: 42 })
    expect(calls.filter(call => call.path.endsWith('/data'))).toEqual([])
    port.close()
  })

  it('takes consent first, then adds to the newest screen', async () => {
    server['GET /api/mini-apps'] = () => [200, { items: [{ id: 'a1', slug: 'pulse', name: 'Pulse app', consent: 'required' }] }]
    server['POST /api/mini-apps/a1/launch'] = () => [409, { code: 'consent_required', scopes: [{ ...scope, locked: true }] }]
    server['POST /api/mini-apps/a1/consent'] = () => [204, null]
    let tries = 0
    const save = server['PUT /api/me/dashboard']
    server['PUT /api/me/dashboard'] = call => ++tries === 1 ? [409, { code: 'stale_revision' }] : save(call)
    await show(<WidgetMarket account="me" student={student} />)
    await press('Add Campus pulse')
    expect(sent('PUT', '/api/me/dashboard')).toEqual([])
    await press('Allow and add')
    expect(sent('PUT', '/api/me/dashboard').at(-1)!.body!.items.at(-1)).toEqual({ kind: 'app', ref: 'w1', size: 'small' })
    expect(host.textContent).toContain('On your home screen')
  })

  it('the consent of an app keeps its own button', async () => {
    const { Consent } = await import('../mini/consent')
    const app = { id: 'a1', slug: 'pulse', name: 'Pulse app', description: '', url: '', position: 0, test: false, consent: 'required' as const }
    const props = { app, account: { nickname: 'annaivan' }, host: 'x', scopes: [], busy: false, error: '', agree: () => undefined, cancel: () => undefined }
    await show(<Consent {...props} />)
    expect(find('Allow and open')).toBeTruthy()
    await show(<Consent {...props} action="Allow and add" />)
    expect(find('Allow and add')).toBeTruthy()
    expect(find('Allow and open')).toBeFalsy()
  })

  it('cancelled consent adds nothing', async () => {
    server['GET /api/mini-apps'] = () => [200, { items: [{ id: 'a1', slug: 'pulse', name: 'Pulse app', consent: 'required' }] }]
    server['POST /api/mini-apps/a1/launch'] = () => [409, { code: 'consent_required', scopes: [scope] }]
    await show(<WidgetMarket account="me" student={student} />)
    await press('Add Campus pulse')
    await press('Cancel')
    expect(sent('PUT', '/api/me/dashboard')).toEqual([])
    expect(find('Add Campus pulse')).toBeTruthy()
  })
})

const managed = (extra: object) => ({ ...widget, scopes: ['email'], demo: { today: 1 }, status: 'draft', review_reason: '', live: false, hidden: false, hidden_reason: '', retired: false, deployment: 2, revision: 'r2', ...extra })

describe('permissions when adding a widget', () => {
  const messages = { id: 'messages:send', title: 'Send messages', description: '', sensitive: true, locked: false }
  const profile = { id: 'profile', title: 'Name', description: '', sensitive: false, locked: true }
  const ask = async (needed: object[], asked: object[]) => {
    server['GET /api/public/widgets'] = () => [200, { items: [{ ...open, scopes: needed }] }]
    server['GET /api/mini-apps'] = () => [200, { items: [{ id: 'a1', slug: 'pulse', name: 'Pulse app', consent: 'required' }] }]
    server['POST /api/mini-apps/a1/launch'] = () => [409, { code: 'consent_required', scopes: asked }]
    server['POST /api/mini-apps/a1/consent'] = () => [204, null]
    await show(<WidgetMarket account="me" student={student} />)
    await press('Add Campus pulse')
  }
  const groups = () => [...document.querySelectorAll('.consent-group')].map(group => [group.querySelector('h4')?.textContent, [...group.querySelectorAll('.scope-title')].map(node => node.firstChild?.textContent)])

  it('shows what the widget needs apart from the rest of the app, with every box empty', async () => {
    await ask([scope, { ...scope, id: 'openid', title: 'Sign-in' }], [messages, scope, profile])
    expect(groups()).toEqual([['Needed by this widget', ['Email']], ['Other permissions this app asks for', ['Name', 'Send messages']]])
    expect(document.querySelectorAll('.widget-consent input:checked')).toHaveLength(0)
    const other = document.querySelectorAll('.consent-group')[1].textContent
    expect(other).toContain('You can decline those with a box')
    expect(other).toContain('Those without a box are needed to use the app')
    expect(other).toContain('Your answer also applies when you open the app')
    await act(async () => { document.querySelector<HTMLInputElement>('input[value=email]')!.click() })
    await press('Allow and add')
    // The server still gets the whole list that was on screen.
    expect(sent('POST', '/api/mini-apps/a1/consent')[0].body).toEqual({ scopes: ['profile', 'email'], asked: ['messages:send', 'email', 'profile'] })
  })

  it('says so when the widget needs none', async () => {
    await ask([{ ...scope, id: 'openid', title: 'Sign-in' }], [messages])
    expect(groups()).toEqual([['Needed by this widget', []], ['Other permissions this app asks for', ['Send messages']]])
    expect(document.querySelector('.consent-group')!.textContent).toContain('This widget needs no permissions')
    expect(document.body.textContent).not.toContain('Those without a box')
  })

  it('leaves out the second group when the app asks for nothing else', async () => {
    await ask([scope], [scope])
    expect(groups()).toEqual([['Needed by this widget', ['Email']]])
  })

  it('groups them on the home screen too', async () => {
    dashboard(3, [placed({ widget: { ...widget, consent: 'required' } })])
    server['POST /api/widgets/w1/data'] = () => [409, { code: 'consent_required', scopes: [messages, scope] }]
    await show(<Home student={student} />)
    await press('Allow access')
    expect(groups()).toEqual([['Needed by this widget', ['Email']], ['Other permissions this app asks for', ['Send messages']]])
  })
})

describe('owner and review', () => {
  it('explains how to add the first widget', async () => {
    server['GET /api/apps/a1/widgets'] = () => [200, { items: [] }]
    await show(<WidgetOwner id="a1" account="me" />)
    expect(host.querySelector('pre')?.textContent).toContain('"widgets"')
  })

  it('shows the reason of a rejection and sends the shown revision again', async () => {
    server['GET /api/apps/a1/widgets'] = () => [200, { items: [managed({ status: 'rejected', review_reason: 'Real names in the demo', live: true })] }]
    server['POST /api/apps/a1/widgets/pulse/submit'] = () => [422, { code: 'widget_scope_not_approved', message: 'x' }]
    await show(<WidgetOwner id="a1" account="me" />)
    expect(host.textContent).toContain('Real names in the demo')
    expect(host.textContent).toContain('Students still see the approved version')
    await press('Submit for review')
    expect(sent('POST', '/api/apps/a1/widgets/pulse/submit')[0].body).toEqual({ revision: 'r2' })
    expect(host.textContent).toContain('The mini-app does not have all permissions of this widget')
  })

  it('approves exactly the shown revision and rejects with a reason', async () => {
    const content = { entry: 'pulse.html', data: '/api/pulse', open: '/' }
    server['GET /api/admin/widgets'] = () => [200, { items: [managed({ status: 'pending', content, actions: ['approve', 'reject'], live_frame_url: null })], next: null, total: 1 }]
    server['POST /api/admin/widgets/w1/decision'] = () => [204, null]
    await show(<WidgetReview account="me" app="a1" done={() => undefined} />)
    expect(host.textContent).toContain('/api/pulse')
    await press('Approve')
    expect(sent('POST', '/api/admin/widgets/w1/decision')[0].body).toEqual({ decision: 'approve', revision: 'r2', reason: '' })
    await press('Reject')
    const area = document.querySelector('textarea')!
    area.value = 'Uses real names'
    await act(async () => { area.form!.requestSubmit() })
    await settle()
    expect(sent('POST', '/api/admin/widgets/w1/decision')[1].body).toEqual({ decision: 'reject', revision: 'r2', reason: 'Uses real names' })
    expect(calls.filter(call => call.path.endsWith('/data'))).toEqual([])
  })
})
