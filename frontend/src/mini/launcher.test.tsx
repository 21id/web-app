// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { button, calls, click, dialog, field, find, fire, page, refusal, routes, sent, setup, settle, show, shows, submit, type, until, writes } from '../../test/harness'
import { SlideConfirm } from '../components/slide-confirm'
import { MiniApps } from './apps'
import { MiniConsents } from './consents'
import { Hosting } from './hosting'
import { MiniOwner } from './owner'

setup()

const origin = 'https://demo.21app.uz'
const app = { id: 'a1', slug: 'demo', name: 'Demo', description: 'Food', url: `${origin}/`, position: 0, test: false, consent: 'granted' }
const other = { ...app, id: 'a2', slug: 'chess', name: 'Chess', description: 'Boards', position: 1, test: true, consent: 'none' }
const student = { nickname: 'neo' }
const launcher = async (path = '/mini', items: object[] = [app, other]) => {
  history.replaceState(null, '', path)
  routes['GET /mini-apps'] = { items }
  routes['POST /mini-apps/a1/launch'] ??= { url: app.url, data: 'signed' }
  await show(<MiniApps account="me" student={student} path={path} />)
}
const frame = () => document.querySelector('iframe')!
const message = (data: unknown) => fire(window, new MessageEvent('message', { data, origin, source: frame().contentWindow }))

describe('the launcher', () => {
  it('leads with one app, searches, filters and remembers what was used', async () => {
    await launcher()
    await shows('Featured')
    await click('Test', document.querySelector('.section-tabs')!)
    expect(document.querySelectorAll('.mini-grid a')).toHaveLength(1)
    await click('All', document.querySelector('.section-tabs')!)
    await type(field('Search apps'), 'nothing')
    await shows('No apps match your search')
    await type(field('Search apps'), '')
    await click(document.querySelector<HTMLElement>('.app-featured')!)
    await until(frame, 'window')
    expect(location.pathname).toBe('/mini/demo')
    await shows('Recently used')
    history.replaceState(null, '', '/mini')
    await fire(window, new PopStateEvent('popstate'))
    await until(() => !frame(), 'closed')
  })

  it('invites to build when there are no apps, and recovers a failed list', async () => {
    await launcher('/mini', [])
    await shows('Apps appear here after an administrator approves them.')
    routes['GET /mini-apps'] = refusal(500, 'List is down')
    await show(<MiniApps key="x" account="other" student={student} path="/mini" />)
    await shows('List is down')
    routes['GET /mini-apps'] = { items: [app] }
    await click('Try again')
    await shows('Featured')
  })

  it('says an app is unavailable', async () => {
    await launcher('/mini/gone')
    await shows('This app does not exist, is hidden, or is not approved yet.')
    await click('Close', dialog())
    expect(location.pathname).toBe('/mini')
  })
})

describe('the app window', () => {
  it('opens a link only after asking', async () => {
    await launcher('/mini/demo')
    await until(frame, 'frame')
    await message({ type: '21id:open-link', url: 'https://elsewhere.example/a' })
    await shows('wants to open a page outside 21ID')
    await click('Cancel', dialog())
    expect(document.querySelector('dialog:not(.mini-window)')).toBeNull()
    const openLink = vi.fn()
    Object.assign(window, { Telegram: { WebApp: { initData: 'x', openLink } } })
    await message({ type: '21id:open-link', url: 'https://elsewhere.example/a' })
    await click('Open link')
    expect(openLink).toHaveBeenCalledWith('https://elsewhere.example/a')
    delete (window as { Telegram?: unknown }).Telegram
  })

  it('gets fresh launch data when the app asks or reloads, and never for another origin', async () => {
    let n = 0
    routes['POST /mini-apps/a1/launch'] = () => ({ url: app.url, data: `d${n++}` })
    await launcher('/mini/demo')
    await until(frame, 'frame')
    const post = vi.spyOn(frame().contentWindow!, 'postMessage').mockImplementation(() => undefined)
    await message({ type: '21id:ready' })
    await message({ type: '21id:ready' })
    await message({ type: '21id:refresh-launch' })
    expect(post.mock.calls.map(call => (call[0] as { data: string }).data)).toEqual(['d0', 'd1', 'd2'])
    routes['POST /mini-apps/a1/launch'] = { url: 'https://evil.example/', data: 'leak' }
    await message({ type: '21id:refresh-launch' })
    expect(post).toHaveBeenCalledTimes(3)
    routes['POST /mini-apps/a1/launch'] = refusal(403, 'You were signed out of this app')
    await message({ type: '21id:refresh-launch' })
    await shows('You were signed out of this app')
  })

  it('reports a failed launch, offline, and retries', async () => {
    routes['POST /mini-apps/a1/launch'] = refusal(500, 'Launch failed')
    const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    await launcher('/mini/demo')
    await shows('Launch failed')
    await shows('You are offline. The app may not work')
    online.mockReturnValue(true)
    await fire(window, new Event('online'))
    await shows('The app could not be opened')
    routes['POST /mini-apps/a1/launch'] = { url: app.url, data: 'x' }
    await click('Try again')
    await until(frame, 'frame')
    await click('Reload app')
    expect(sent('POST', '/mini-apps/a1/launch')).toHaveLength(3)
    await click('Close app')
  })

  it('gives up on an app that never answers', async () => {
    vi.useFakeTimers()
    history.replaceState(null, '', '/mini/demo')
    routes['GET /mini-apps'] = { items: [app] }
    routes['POST /mini-apps/a1/launch'] = { url: app.url, data: 'x' }
    await act(async () => { void show(<MiniApps account="me" student={student} path="/mini/demo" />); await vi.advanceTimersByTimeAsync(50) })
    await act(() => vi.advanceTimersByTimeAsync(20_100))
    expect(page()).toContain('The app did not answer in time.')
  })

  it('sends a report with a reason', async () => {
    routes['POST /mini-apps/a1/report'] = refusal(429, 'Already reported')
    await launcher('/mini/demo')
    await until(frame, 'frame')
    await click('Report app')
    await type(field('What is wrong?'), 'bad')
    await submit(field('What is wrong?'))
    expect(sent('POST', '/mini-apps/a1/report')).toHaveLength(0)
    await type(field('What is wrong?'), 'shows ads')
    await submit(field('What is wrong?'))
    await shows('Already reported')
    routes['POST /mini-apps/a1/report'] = {}
    await submit(field('What is wrong?'))
    await shows('An administrator will check the report.')
    expect(sent('POST', '/mini-apps/a1/report')[1].body).toEqual({ reason: 'shows ads' })
  })

  it('asks again when the permissions changed while consenting', async () => {
    const scope = (id: string) => ({ id, title: id, description: '', sensitive: false })
    routes['POST /mini-apps/a1/launch'] = refusal(409, 'consent', 'consent_required', { scopes: [scope('email')] })
    routes['POST /mini-apps/a1/consent'] = refusal(409, 'consent', 'consent_required', { scopes: [scope('phone')] })
    await launcher('/mini/demo')
    await until(() => find('Allow and open'), 'consent')
    await click('Allow and open')
    await shows('The app changed what it asks for.')
    await shows('phone')
    routes['POST /mini-apps/a1/consent'] = refusal(500, 'No luck')
    await click('Allow and open')
    await shows('No luck')
  })
})

describe('allowed mini-apps', () => {
  it('revokes only after confirmation', async () => {
    let items = [{ id: 'a1', name: 'Demo', granted_at: '2026-01-01T00:00:00Z', scopes: [{ id: 'e', title: 'Email' }] }]
    routes['GET /mini-apps/consents'] = () => ({ items })
    routes['DELETE /mini-apps/a1/consent'] = refusal(500, 'Cannot revoke')
    await show(<MiniConsents account="me" />)
    await shows('Email')
    await click('Revoke access')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Revoke access')
    await click('Revoke access', dialog())
    await shows('Cannot revoke')
    routes['DELETE /mini-apps/a1/consent'] = () => { items = []; return {} }
    await click('Revoke access', dialog())
    await shows('No mini-app has extra access')
  })
})

describe('hosting', () => {
  const base = '/apps/a1/mini'
  it('rolls back after confirmation and fetches only newer log lines', async () => {
    routes[`GET ${base}/deployments`] = { items: [{ version: 2, created_at: '2026-01-01T00:00:00Z', by: 'neo', size: 2_000_000, active: true }, { version: 1, created_at: '2026-01-01T00:00:00Z', by: 'neo', size: 100, active: false }] }
    routes[`GET ${base}/usage`] = { running: true, db_bytes: 1, kv_bytes: 1, static_bytes: 1, versions: 2, requests_today: 7 }
    routes[`GET ${base}/logs`] = call => ({ items: call.query.get('after') ? [] : [{ seq: 5, at: '2026-01-01T00:00:00Z', level: 'error', message: 'boom' }] })
    routes[`POST ${base}/rollback`] = {}
    await show(<Hosting id="a1" account="me" />)
    await shows('boom')
    await shows('1.9 MB')
    await click('Roll back')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Roll back')
    await click('Roll back', dialog())
    expect(sent('POST')[0].body).toEqual({ version: 1 })
    const logs = [...document.querySelectorAll('section')].find(node => node.textContent?.startsWith('Runtime logs'))!
    await click('Refresh', logs)
    expect(sent('GET', `${base}/logs`).at(-1)!.query.get('after')).toBe('5')
    expect(logs.querySelectorAll('li')).toHaveLength(1)
  })

  it('shows empty and failed states', async () => {
    routes[`GET ${base}/deployments`] = { items: [] }
    routes[`GET ${base}/usage`] = refusal(500, 'No usage')
    routes[`GET ${base}/logs`] = refusal(500, 'No logs')
    await show(<Hosting id="a1" account="me" />)
    await shows('No deployments yet.')
    await shows('No usage')
    await shows('No logs')
    expect(calls.length).toBe(3)
  })
})

describe('the mini-app settings of an owner', () => {
  const base = '/apps/a1/mini'
  const settings = { mini: null as object | null, available_scopes: [{ id: 'openid', title: 'Sign in', description: '', sensitive: false, locked: true }, { id: 'email', title: 'Email', description: '', sensitive: true }], special_scopes: ['school:students:read'], hosting_domain: '21app.uz', hosts_on: '' }

  it('creates an external mini-app with a reason, marking a taken name', async () => {
    routes[`GET ${base}`] = settings
    routes[`PUT ${base}`] = refusal(409, 'That short name is taken.', 'slug_taken')
    await show(<MiniOwner id="a1" account="me" />)
    await shows('Granted by an administrator')
    await click(document.querySelector<HTMLElement>('input[value=external]')!)
    await type(field('Short name (slug)'), 'demo')
    await type(field('App address'), 'https://demo.example')
    await click(field('Email'))
    await type(field('Why does the app need'), ' receipts ')
    await click(document.querySelector<HTMLElement>('button[role=switch]')!)
    await submit(button('Save'))
    expect(sent('PUT')[0].body).toEqual({ source: 'external', slug: 'demo', url: 'https://demo.example', scopes: ['openid', 'profile', 'email'], scope_reasons: { email: 'receipts' }, optional_scopes: ['email'] })
  })

  it('submits a draft and manages domains of a hosted app', async () => {
    const mini = { source: 'hosted', slug: 'demo', scopes: ['openid'], scope_reasons: {}, status: 'draft' }
    const domain = { domain: 'app.example.org', status: 'failing', txt_name: '_21id', txt_value: 'v', cname_target: 'apps.21id.uz', a_records: ['1.2.3.4'], error: 'txt_missing', checked_at: '2026-01-01T00:00:00Z' }
    routes[`GET ${base}`] = { ...settings, mini }
    routes[`POST ${base}/submit`] = { ...settings, mini: { ...mini, status: 'rejected', review_reason: 'Broken', hidden: true, hidden_reason: null } }
    for (const path of ['deployments', 'logs', 'api-logs']) routes[`GET ${base}/${path}`] = { items: path === 'api-logs' ? [{ api: 's21', method: 'me', status: 200, ms: 4, at: '2026-01-01T00:00:00Z' }] : [] }
    routes[`GET ${base}/usage`] = { running: false, db_bytes: 0, kv_bytes: 0, static_bytes: 0, versions: 0, requests_today: 0 }
    routes['GET /apps/a1/widgets'] = { items: [] }
    routes['GET /apps/a1/domains'] = { items: [domain] }
    routes['POST /apps/a1/domains'] = {}
    routes['POST /apps/a1/domains/app.example.org/verify'] = {}
    routes['DELETE /apps/a1/domains/app.example.org'] = {}
    await show(<MiniOwner id="a1" account="me" />)
    await shows('The TXT record was not found yet.')
    await shows('s21.me')
    await shows('For a root domain use A records')
    await click('Submit for review')
    await shows('Rejected: Broken')
    await shows('Hidden by an administrator')
    await type(field('Domain'), ' New.Example.org ')
    await submit(field('Domain'))
    expect(sent('POST', '/apps/a1/domains')[0].body).toEqual({ domain: 'new.example.org' })
    await click('Check now')
    await click('Remove')
    await click('Cancel', dialog())
    expect(sent('DELETE')).toHaveLength(0)
    await click('Remove')
    await click('Remove', dialog())
    expect(sent('DELETE')).toHaveLength(1)
  })
})

describe('slide to confirm', () => {
  const pointer = (node: Element, name: string, x: number) => fire(node, Object.assign(new MouseEvent(name, { bubbles: true, clientX: x, button: 0 }), { pointerId: 1, isPrimary: true }))

  it('confirms only a full drag, a tap or the keyboard', async () => {
    const confirmed = vi.fn()
    await show(<SlideConfirm label="Authorize" onConfirm={confirmed}>Slide</SlideConfirm>)
    const knob = button('Authorize')
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(208)
    knob.setPointerCapture = () => undefined
    await pointer(knob, 'pointerdown', 0)
    await pointer(knob, 'pointermove', 100)
    expect(knob.style.left).toBe('104px')
    await pointer(knob, 'pointerup', 100)
    await fire(knob, new MouseEvent('click', { bubbles: true, detail: 1 }))
    expect(knob.style.left).toBe('')
    await pointer(knob, 'pointerdown', 0)
    await pointer(knob, 'pointercancel', 0)
    await pointer(knob, 'pointerup', 300)
    expect(confirmed).not.toHaveBeenCalled()
    await pointer(knob, 'pointerdown', 0)
    await pointer(knob, 'pointerup', 300)
    await settle(20)
    expect(confirmed).toHaveBeenCalledTimes(1)
    await pointer(knob, 'pointerdown', 0)
    await pointer(knob, 'pointerup', 0)
    await act(async () => { knob.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 0 })) })
    expect(confirmed).toHaveBeenCalledTimes(2)
  })
})
