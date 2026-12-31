// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DeveloperApp } from '../api-platform'
import { draftKey } from './apps-draft'
import { Applications } from './apps'

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
const scope = (id: string, locked = false) => ({ id, titles: { en: id }, descriptions: {}, sensitive: false, locked, provider: null })
const host = document.body.appendChild(document.createElement('div'))
let root: Root
let posted: Record<string, unknown>[]
let refusal: { status: number; code: string } | undefined
const save = vi.fn(async () => true)
const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 0)))

async function open(path: string, apps: DeveloperApp[] = []) {
  history.replaceState(null, '', path)
  root = createRoot(host)
  await act(async () => root.render(<Applications apps={apps} account="me" path={location.pathname} save={save} busy={false} error="" />))
  await settle()
}
async function reload(apps: DeveloperApp[] = []) {
  await act(async () => root.unmount())
  await open(location.pathname + location.search, apps)
}
const field = (name: string) => host.querySelector<HTMLInputElement>(`[name="${name}"]`)!
async function type(name: string, value: string) {
  const input = field(name)
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const find = (text: string) => [...host.querySelectorAll<HTMLElement>('button, a, label')].find(node => node.textContent!.startsWith(text))
async function press(text: string) {
  expect(find(text), text).toBeTruthy()
  await act(async () => find(text)!.click())
  await settle()
}
const step = () => new URLSearchParams(location.search).get('step')
async function traverse(move: () => void) {
  await act(async () => {
    const moved = new Promise(resolve => window.addEventListener('popstate', resolve, { once: true }))
    move()
    await moved
  })
}
async function fillHosted(slug = 'rooms') {
  await open('/apps/new')
  await type('name', 'Rooms')
  await type('description', 'Book a room')
  await press('Create a mini-app with it')
  await press('Continue')
  await type('slug', slug)
  await press('Continue')
  await type('privacy_url', 'https://example.org/privacy')
  await type('tos_url', 'https://example.org/terms')
  await press('Continue')
  await press('Continue')
  expect(step()).toBe('review')
}

beforeEach(() => {
  sessionStorage.clear()
  posted = []
  refusal = undefined
  save.mockClear()
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (url === '/auth/scopes') return new Response(JSON.stringify([scope('openid', true), scope('profile'), { ...scope('school:students:read'), admin_granted: true }]))
    if (init?.method === 'POST') {
      posted.push(JSON.parse(init.body as string))
      return refusal ? new Response(JSON.stringify({ code: refusal.code, message: 'server text' }), { status: refusal.status }) : new Response(JSON.stringify({ id: 'a1' }), { status: 201 })
    }
    if (url.endsWith('/notification-templates')) return new Response('[]')
    if (url.endsWith('/message-limits')) return new Response(JSON.stringify({ limits: { per_sender: 1, per_app: 1, per_recipient: 1 }, used_today: 0 }))
    if (/\/mini\?/.test(url)) return new Response(JSON.stringify({ mini: null, available_scopes: [], special_scopes: [], hosting_domain: '21app.uz', hosts_on: '' }))
    return new Response(JSON.stringify({ items: [] }))
  })
})
afterEach(async () => { await act(async () => root.unmount()); vi.unstubAllGlobals() })

describe('new app request', () => {
  it('creates an app and a hosted mini-app in one request, without address fields', async () => {
    await fillHosted()
    expect(host.textContent).toContain('rooms.21app.uz')
    await press('Submit for review')
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({ name: 'Rooms', mini: { source: 'hosted', slug: 'rooms', submit: true } })
    expect(posted[0]).not.toHaveProperty('url')
    expect(sessionStorage).toHaveLength(0)
  })

  it('loses nothing on Back, Forward and a reload', async () => {
    await fillHosted()
    await traverse(() => history.back())
    await traverse(() => history.back())
    expect(step()).toBe('addresses')
    expect(field('privacy_url').value).toBe('https://example.org/privacy')
    await reload()
    expect(step()).toBe('addresses')
    expect(field('tos_url').value).toBe('https://example.org/terms')
    expect(host.textContent).toContain('Your unfinished request is back.')
    await traverse(() => history.forward())
    expect(step()).toBe('permissions')
  })

  it('opens a step only when the steps before it are filled in', async () => {
    await open('/apps/new?step=review')
    expect(step()).toBe('basics')
  })

  it.each([['slug_taken', 409, 'This slug is taken.'], ['slug_reserved', 422, 'This short name is reserved. Choose another one.']])('goes back to the short name on %s', async (code, status, text) => {
    await fillHosted('stats')
    refusal = { status, code }
    await press('Submit for review')
    expect(step()).toBe('mini')
    expect(field('slug').getAttribute('aria-invalid')).toBe('true')
    expect(document.activeElement).toBe(field('slug'))
    expect(host.querySelector('#error-slug')?.textContent).toBe(text)
    // The draft is still there after a refusal.
    expect(sessionStorage.getItem(draftKey('me'))).toContain('stats')
  })

  it('does not show a draft to another account or for an app that has changed', async () => {
    const pending = { id: 'a1', name: 'Old', description: 'd', status: 'pending', scopes: ['openid'], url: '', domain: '', redirect_uri: '', hosting: false, subdomain: '', client_id: '' }
    await open('/apps/a1/edit', [pending])
    await type('name', 'Typed')
    await reload([pending])
    expect(field('name').value).toBe('Typed')
    await reload([{ ...pending, name: 'Changed elsewhere' }])
    expect(field('name').value).toBe('Changed elsewhere')
  })
})

describe('app list and tabs', () => {
  const app = { id: 'a1', name: 'Rooms', description: 'd', status: 'approved', scopes: ['openid'], url: '', domain: 'example.org', redirect_uri: '', hosting: false, subdomain: '', client_id: 'c1' }
  const mini = { source: 'hosted', slug: 'rooms', status: 'draft' } as const

  it('separates apps without a mini-app and offers to add one', async () => {
    await open('/apps', [{ ...app, mini }, { ...app, id: 'a2', name: 'Site' }, { ...app, id: 'a3', name: 'Stopped', status: 'suspended' }])
    const [first, second] = [...host.querySelectorAll('.panel')]
    expect(first.textContent).toContain('With a mini-app')
    expect(first.textContent).toContain('Mini-app: Draft')
    expect(first.textContent).not.toContain('Add a mini-app')
    expect([...second.querySelectorAll('a.button')].map(node => node.getAttribute('href'))).toEqual(['/apps/a2?tab=mini'])
  })

  it('moves the old settings address to the tab', async () => {
    await open('/apps/a1/mini', [app])
    expect(location.pathname + location.search).toBe('/apps/a1?tab=mini')
    expect(host.querySelector('.section-nav [aria-current]')?.textContent).toBe('Mini-app')
  })

  it('hides an app from the directory', async () => {
    await open('/apps/a1', [app])
    await act(async () => host.querySelector<HTMLElement>('[role=switch]')!.click())
    expect(save).toHaveBeenCalledWith('/apps/a1/directory', 'PATCH', { hidden: true })
  })

  it('puts a missing live secret first and says what to do', async () => {
    await open('/apps/a1', [{ ...app, client_type: 'confidential', secret_rotation_required: true }])
    expect(host.querySelector('.panel')?.textContent).toContain('Students cannot sign in yet.')
    expect(find('New live secret')?.className).toContain('primary')
  })
})
