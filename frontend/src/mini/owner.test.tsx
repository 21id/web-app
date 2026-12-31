// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MiniAdmin } from './admin'
import { MiniOwner } from './owner'

const live = { source: 'hosted', slug: 'live-name', scopes: ['openid'], scope_reasons: {}, status: 'approved', revision: 'r1' }
const mini = { ...live, change: { ...live, slug: 'next-name', revision: 'r2' } }
const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 0)))
let calls: { path: string; method: string; body?: unknown }[] = []
const host = document.body.appendChild(document.createElement('div'))
const root = createRoot(host)

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
HTMLDialogElement.prototype.showModal = function () { this.open = true }
HTMLDialogElement.prototype.close = function () { this.open = false }
Element.prototype.scrollIntoView = () => undefined
vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
  const path = url.split('?')[0]
  calls.push({ path, method: init.method!, body: init.body ? JSON.parse(init.body as string) : undefined })
  const body = path.endsWith('/mini') ? { mini, available_scopes: [], special_scopes: [], hosting_domain: '21app.uz', hosts_on: '' }
    : path.endsWith('/deployments') ? { items: [{ version: 2, created_at: '2026-01-02', by: 'peer', size: 10, active: true }, { version: 1, created_at: '2026-01-01', by: 'peer', size: 10, active: false }] }
    : path.endsWith('/usage') ? { running: false, db_bytes: 0, kv_bytes: 0, static_bytes: 0, versions: 2, requests_today: 0 }
    : path.endsWith('/admin/mini-apps') ? { items: [{ id: 'a1', name: 'Demo', owner: 'peer', app_status: 'approved', mini: { ...mini, scopes: ['openid', 'school:read'], scope_reasons: { 'school:read': '-' } }, special_scopes: ['messages:moderated'], actions: ['approve', 'reject'] }] }
    : { items: [] }
  return new Response(JSON.stringify(body))
})
const press = async (text: string) => {
  const button = [...host.querySelectorAll('button')].filter(node => node.textContent === text).at(-1)
  expect(button, text).toBeTruthy()
  await act(async () => button!.click())
  await settle()
}

afterEach(async () => {
  await act(async () => root.render(null))
  calls = []
})

describe('CLI quick start', () => {
  it('installs from source: no command may fetch a package from a registry', async () => {
    await act(async () => root.render(<MiniOwner id="a1" account="me" />))
    await settle()
    const commands = [...host.querySelectorAll('pre')].map(node => node.textContent).find(text => text!.includes('21id login'))!
    expect(commands).toContain('git clone https://github.com/21id/serverless\ncd serverless && bun install\ncd packages/cli && bun link')
    expect(commands).toContain('21id init my-app --app a1')
    expect(commands).not.toMatch(/(add|i|install|x) (-\S+ )*(21id|@21id)|bunx|npx|brew|curl/)
    expect(host.querySelector('a[href="https://docs.21id.uz/en/cli-sdk/cli#install"]')).toBeTruthy()
  })
})

describe('pending change of a live app', () => {
  it('shows both states to the owner and rolls back only after confirmation', async () => {
    await act(async () => root.render(<MiniOwner id="a1" account="me" />))
    await settle()
    expect(host.textContent).toContain('Live')
    expect(host.textContent).toContain('Changes waiting for review')
    expect(host.querySelector<HTMLInputElement>('input[maxlength="40"]')!.value).toBe('next-name')
    await press('Roll back')
    expect(calls.some(call => call.method === 'POST')).toBe(false)
    await press('Roll back')
    expect(calls.find(call => call.method === 'POST')).toEqual({ path: '/api/apps/a1/mini/rollback', method: 'POST', body: { version: 1 } })
  })

  it('shows the admin the change and decides on its revision', async () => {
    await act(async () => root.render(<MiniAdmin account="me" />))
    await settle()
    expect(host.textContent).toContain('next-name')
    await press('Approve')
    expect(calls.some(call => call.method === 'POST')).toBe(false)
    await press('Confirm')
    expect(calls.find(call => call.method === 'POST')?.body).toMatchObject({ decision: 'approve', revision: 'r2' })
  })

  it('says which permissions have no reason, which are optional and which grants are on', async () => {
    await act(async () => root.render(<MiniAdmin account="me" />))
    await settle()
    const rows = [...host.querySelector('dl.management-pairs')!.children].map(row => [row.querySelector('dt')!.textContent, row.querySelector('dd')!.textContent])
    expect(rows).toEqual([
      ['openid', 'Basic sign-in · Required: every student shares it'],
      ['school:read', 'No reason given · Optional: off unless the student ticks it'],
      ['school:students:read', 'Administrator grant: off'],
      ['messages:moderated', 'Administrator grant: on'],
    ])
  })
})
