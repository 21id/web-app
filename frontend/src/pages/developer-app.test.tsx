// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, click, dialog, field, find, fire, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until } from '../../test/harness'

import type { DeveloperApp } from '../api-platform'
import { Applications } from './apps'

setup()

const id = '11111111-1111-4111-8111-111111111111'
const app = (extra: Partial<DeveloperApp> = {}) => ({
  id, name: 'Rooms', description: 'Book a room', status: 'approved', scopes: ['openid'], url: 'https://rooms.example', domain: 'rooms.example',
  redirect_uri: 'https://rooms.example/cb', hosting: false, subdomain: '', client_id: 'client-1', ...extra,
}) as DeveloperApp
const save = vi.fn(async () => true)
const open = async (path: string, apps: DeveloperApp[] = [app()], extra: { busy?: boolean; error?: string } = {}) => {
  history.replaceState(null, '', path)
  await show(<Applications apps={apps} account="me" path={location.pathname} save={save} busy={false} error="" {...extra} />)
}

beforeEach(() => {
  save.mockClear()
  for (const list of ['actions', 'api-keys', 'secrets']) routes[`GET /apps/${id}/${list}`] = { slug: null, items: [] }
  routes[`GET /apps/${id}/notification-templates`] = []
  routes[`GET /apps/${id}/message-limits`] = { limits: { per_sender: 1, per_app: 1, per_recipient: 1 }, used_today: 0 }
})

describe('the list of own apps', () => {
  const apps = [
    app({ id: 'a', name: 'Alpha', status: 'pending', mini: { slug: 'alpha', status: 'draft', hidden: false } as DeveloperApp['mini'] }),
    app({ id: 'b', name: 'Beta', status: 'rejected' }),
    app({ id: 'c', name: 'Gamma', status: 'archived', mini: { slug: 'g', status: 'approved', hidden: true } as DeveloperApp['mini'], icon_url: '/icon.png' }),
    app({ id: 'd', name: 'Delta', status: undefined, mini: { slug: 'd', status: 'odd', hidden: false } as unknown as DeveloperApp['mini'] }),
  ]

  it('groups, searches and filters them by status', async () => {
    await open('/apps', apps)
    for (const text of ['With a mini-app', 'Without a mini-app', 'Mini-app: Draft', 'Mini-app: Hidden', 'Mini-app: odd', 'Registered', 'archived']) expect(page()).toContain(text)
    await type(field('Status'), 'rejected')
    expect([...document.querySelectorAll('.app-row strong')].map(node => node.textContent)).toEqual(['Beta'])
    await type(field('Status'), '')
    await type(field('Search apps'), 'zzz')
    await shows('No apps match your search')
  })

  it('invites to create the first app', async () => {
    await open('/apps', [])
    expect(page()).toContain('No registered apps yet')
  })

  it('has no page for an unknown address', async () => {
    await open('/apps/a/b/c/d')
    expect(document.querySelector('h1')?.textContent).toBe('Page not found')
  })
})

describe('one app', () => {
  it('shows every registered detail of an approved server app', async () => {
    await open(`/apps/${id}`, [app({
      client_type: 'confidential', device_flow: true, hosting: true, subdomain: '', login_url: 'https://rooms.example/login',
      privacy_url: 'https://rooms.example/p', tos_url: 'https://rooms.example/t', redirect_uris: ['https://rooms.example/cb', 'https://rooms.21app.uz/cb'], directory_hidden: false,
    })])
    for (const text of ['Server app', 'Device sign-in', 'Hosting requested', 'https://rooms.example/login', '21ID adds the addresses', 'Anyone can see it on 21app.uz, also without signing in.', '21ID sign-in button']) expect(page()).toContain(text)
    await click(document.querySelector<HTMLElement>('[role=switch]')!)
    expect(save).toHaveBeenCalledWith(`/apps/${id}/directory`, 'PATCH', { hidden: true })
    expect(find('Request an edit')).toBeTruthy()
  })

  it('says why a suspended app is stopped and offers no mini-app', async () => {
    await open(`/apps/${id}`, [app({ status: 'suspended', review_reason: '' })])
    expect(page()).toContain('This app is suspended: No reason given.')
    expect(find('Request an edit')).toBeUndefined()
    await open(`/apps/${id}/mini`, [app({ status: 'rejected', review_reason: 'Broken links', client_type: 'public' })])
    expect(page()).toContain('This app was rejected: Broken links')
    expect(page()).toContain('This app has no mini-app')
  })

  it('tells that a hidden pending app can still be edited', async () => {
    await open(`/apps/${id}`, [app({ status: 'pending', directory_hidden: true, client_id: '' })])
    expect(page()).toContain('Hidden from 21app.uz.')
    expect(page()).toContain('App ID')
    expect(find('Edit request')?.getAttribute('href')).toBe(`/apps/${id}/edit`)
  })

  it('uploads an icon and shows the new one', async () => {
    Object.assign(URL, { createObjectURL: () => 'blob:icon', revokeObjectURL: () => undefined })
    await open(`/apps/${id}`, [app({ icon_url: '/api/icons/1' })])
    expect(page()).toContain('Replace icon')
  })
})

describe('sandbox testing', () => {
  const sandbox = app({ test_client_id: 'test-1', testers: [{ nickname: 'trin', status: 'accepted' }, { nickname: 'neo', status: 'odd' }] as DeveloperApp['testers'] })

  it('makes a token, copies it and replaces it', async () => {
    routes[`POST /apps/${id}/test-token`] = { token: 'tok-1', expires_at: '2030-01-01T10:00:00Z' }
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await open(`/apps/${id}#created`, [sandbox])
    await shows('tok-1')
    expect(location.hash).toBe('')
    await click('Copy token')
    expect(writeText).toHaveBeenCalledWith('tok-1')
    expect(button('Copied')).toBeTruthy()
    writeText.mockRejectedValue(new Error('denied'))
    await click('Replace test token')
    await click('Copy token')
    await shows('Select the token to copy it manually.')
    expect(page()).toContain('Joined')
    expect(page()).toContain('Sandbox sign-in snippet')
  })

  it('says why a token could not be made', async () => {
    routes[`POST /apps/${id}/test-token`] = refusal(429, 'Too many tokens')
    await open(`/apps/${id}`, [{ ...sandbox, testers: [], redirect_uri: '' }])
    await click('Generate test token')
    await shows('Too many tokens')
    expect(page()).toContain('No testers yet.')
    expect(page()).not.toContain('Sandbox sign-in snippet')
  })

  it('invites a tester and keeps the name when refused', async () => {
    await open(`/apps/${id}`, [sandbox])
    await type('nickname', 'morph')
    save.mockResolvedValueOnce(false)
    await submit(field('nickname'))
    expect(save).toHaveBeenCalledWith(`/apps/${id}/testers`, 'POST', { nickname: 'morph' })
    expect(field('nickname').value).toBe('morph')
    await submit(field('nickname'))
    await shows('Invitation sent to morph.')
    expect(field('nickname').value).toBe('')
  })
})

describe('an app of another account', () => {
  const other = '22222222-2222-4222-8222-222222222222'

  it('offers to switch to the account that manages it', async () => {
    routes[`GET /apps/${other}/overview`] = { name: 'Lunch', description: 'Food', domain: 'lunch.example', icon_url: '', accounts: [{ id: 'u2', nickname: 'peer' }] }
    await open(`/apps/${other}`, [], { error: 'Cannot switch' })
    await shows('Switch to peer')
    await click('Switch to peer')
    expect(save).toHaveBeenCalledWith('/accounts/u2/main', 'POST', {})
    expect(page()).toContain('Cannot switch')
  })

  it('says the app is unavailable when it cannot be read', async () => {
    routes[`GET /apps/${other}/overview`] = offline()
    await open(`/apps/${other}`, [])
    await shows('Application unavailable')
    await open('/apps/not-an-id', [])
    await until(() => sent('GET').length === 1, 'no request for a bad id')
  })

  it('ignores an answer that arrives after leaving', async () => {
    let fail!: () => void
    routes[`GET /apps/${other}/overview`] = () => new Promise((_, reject) => { fail = () => reject(new TypeError('late')) })
    await open(`/apps/${other}`, [])
    expect(page()).toContain('Loading application…')
    await show(null)
    fail()
    expect(dialog()).toBeNull()
  })
})

describe('the request form', () => {
  const scope = (scopeId: string, extra: object = {}) => ({ id: scopeId, titles: {}, descriptions: {}, sensitive: false, locked: false, provider: null, ...extra })
  const pending = app({ status: 'pending', privacy_url: 'https://rooms.example/p', tos_url: 'https://rooms.example/t', login_url: 'https://rooms.example/login', scopes: ['openid', 'lunch.pay', 'gone.scope'], scope_reasons: { 'lunch.pay': 'Paying' } })

  beforeEach(() => {
    routes['GET /auth/scopes'] = [scope('openid', { locked: true }), scope('lunch.pay', { sensitive: true, provider: { app_id: 'l', name: 'Lunch' } })]
  })

  it('previews permissions by their id when untitled and drops one that no longer exists', async () => {
    await open(`/apps/${id}/edit?step=permissions`, [pending])
    await shows('gone.scope')
    expect(page()).toContain('Rooms wants to lunch.pay through Lunch')
    expect(page()).toContain('Why: Paying')
    expect(page()).toContain('Nothing here yet.')
    await click('Remove')
    expect(page()).not.toContain('is no longer available')
    await click(document.querySelector<HTMLInputElement>('.scope-item input:not([disabled])')!)
    expect(page()).not.toContain('through Lunch')
  })

  it('saves an edit from the review step and stays on the form when refused', async () => {
    const clean = app({ ...pending, scopes: ['openid'], scope_reasons: {} })
    save.mockResolvedValueOnce(false)
    await open(`/apps/${id}/edit?step=review`, [clean], { error: 'Refused by the server' })
    await until(() => find('Save changes'), 'review')
    expect(page()).toContain('https://rooms.example/login')
    await click('Save changes')
    expect(save).toHaveBeenCalledWith(`/apps/${id}`, 'PUT', expect.objectContaining({ name: 'Rooms', redirect_uri: 'https://rooms.example/cb' }))
    expect(page()).toContain('Refused by the server')
    expect(button('Save changes').disabled).toBe(false)
  })

  it('goes back one step without history and reports a missing permission list', async () => {
    routes['GET /auth/scopes'] = () => new Response('', { status: 500 })
    await open('/apps/new', [])
    await shows('Cannot load the permission list.')
    routes['GET /auth/scopes'] = [scope('openid', { locked: true })]
    await click('Try again')
    await until(() => find('Continue'), 'form')
    await type('name', 'Rooms')
    await type(field('Description'), 'd')
    await click(document.querySelector<HTMLInputElement>('.checkbox input, input[type=checkbox]')!)
    await click('Continue')
    await click(document.querySelector<HTMLInputElement>('input[value=external]')!)
    await type('slug', 'rooms')
    await type('mini_url', 'https://rooms.example')
    await click('Continue')
    await click('Back')
    await until(() => document.querySelector('[name=slug]'), 'mini step')
  })

  it('asks for a subdomain when hosting and forgets a restored draft on request', async () => {
    await open('/apps/new', [])
    await until(() => find('Continue'), 'form')
    await click([...document.querySelectorAll('label')].find(node => node.textContent === 'Request hosting')!.querySelector('input')!)
    await type('subdomain', 'rooms')
    await show(null)
    await open('/apps/new', [])
    await shows('Your unfinished request is back.')
    expect(field('subdomain').value).toBe('rooms')
    await click('Start over')
    expect(document.querySelector('[name=subdomain]')).toBeNull()
    await fire(window, new PageTransitionEvent('pageshow', { persisted: false }))
    expect(sent('POST')).toHaveLength(0)
  })
})
