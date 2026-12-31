// @vitest-environment jsdom
import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Student } from '../../api'
import type { Broadcast } from '../../api-admin'
import { Management } from '../management'
import { MessageEditor } from './message-editor'
import { SignInLog } from './sign-ins'
import { EditProfile } from './student-edit'

const message: Broadcast = {
  id: 'm1', title: 'Exam week', texts: { en: 'Good luck' }, buttons: [],
  audience: { campuses: [], waves: [], parallels: [] }, is_default: false, position: null, status: 'draft',
  created_by: 'boss', created_at: '2026-01-02T03:00:00Z', started_at: null, finished_at: null, revision: 3,
  counts: { total: 0, delivered: 0, failed: 0, blocked: 0 },
}
const facets = {
  campuses: [{ value: 'Tashkent', count: 30 }, { value: 'Samarkand', count: 12 }],
  waves: [{ value: 'tas_wave', campus: 'Tashkent', count: 30 }, { value: 'skd_wave', campus: 'Samarkand', count: 12 }],
  parallels: [],
}
let calls: { path: string; method: string; body?: Record<string, unknown> }[]
let stored: Broadcast
let root: Root
let host: HTMLDivElement

const respond = (status: number, body?: unknown) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const settle = (ms = 0) => act(() => new Promise(resolve => setTimeout(resolve, ms)))
const show = async (node: ReactNode) => {
  await act(async () => root.render(node))
  await settle()
}
const button = (text: string) => {
  const found = [...host.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent === text)
  expect(found, text).toBeTruthy()
  return found!
}
const click = async (node: HTMLElement) => {
  await act(async () => { node.click() })
  await settle()
}
const choice = (text: string) => [...host.querySelectorAll('label')].find(node => node.textContent?.startsWith(text))!.querySelector('input')!
const writes = () => calls.filter(call => call.method !== 'GET' && !call.path.endsWith('/audience-count'))

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  history.replaceState(null, '', '/admin')
  calls = []
  stored = { ...message }
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: { method: string; body?: string }) => {
    const path = url.replace('/api', '')
    const body = options.body ? JSON.parse(options.body) : undefined
    calls.push({ path, method: options.method, body })
    if (path === '/admin/students/facets') return respond(200, facets)
    if (path.endsWith('/audience-count')) return respond(200, { total: 42, telegram: 40, email: 0, portal_only: 2 })
    if (path.endsWith('/send')) return respond(200, stored = { ...stored, status: 'sent' })
    if (path.endsWith('/default')) return respond(200, stored = { ...stored, is_default: body.is_default })
    if (path === '/admin/broadcasts/m1') return respond(200, options.method === 'PATCH' ? (stored = { ...stored, ...body, revision: 4 }) : stored)
    if (path.startsWith('/admin/sign-ins')) return respond(200, { items: [], next: null })
    return respond(204)
  }))
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('message delivery', () => {
  const open = () => show(<MessageEditor account="me" id="m1" />)

  it('counts the chosen campus and drops a wave the choice excludes', async () => {
    await open()
    await click(choice('skd_wave'))
    await click(choice('Tashkent'))
    await settle(300)
    expect(calls.filter(call => call.path.endsWith('/audience-count')).at(-1)!.body).toEqual({ audience: { campuses: ['Tashkent'], waves: [], parallels: [] } })
    expect(host.textContent).not.toContain('skd_wave')
    expect(host.textContent).toContain('42 students match now')
  })

  it('sends only after a confirmation that shows the count, using the saved revision', async () => {
    await open()
    await click(choice('Tashkent'))
    await click(choice('Send to current students now'))
    await click(button('Review and send'))
    expect(writes().map(call => call.method + ' ' + call.path)).toEqual(['PATCH /admin/broadcasts/m1'])
    expect(host.querySelector('dialog')!.textContent).toContain('Tashkent')
    await click(button('Send to 42 students'))
    expect(writes().at(-1)).toEqual({ path: '/admin/broadcasts/m1/send', method: 'POST', body: { revision: 4 } })
    expect(writes().some(call => call.path.endsWith('/default'))).toBe(false)
    expect(host.querySelector('dialog')).toBeNull()
  })

  it('turns a message on for new students without sending it to anyone', async () => {
    await open()
    expect(button('Review and send').disabled).toBe(true)
    await click(choice('Show to new students when they join'))
    await click(button('Review and turn on'))
    expect(writes()).toEqual([])
    await click(button('Turn on'))
    expect(writes()).toEqual([{ path: '/admin/broadcasts/m1/default', method: 'PATCH', body: { is_default: true } }])
  })
})

describe('sign-in log', () => {
  it('asks for failed sign-ins only and keeps the filter in the address', async () => {
    history.replaceState(null, '', '/admin/sign-ins')
    await show(<SignInLog account="me" />)
    const select = host.querySelector<HTMLSelectElement>('select[name=outcome]')!
    select.value = 'failed'
    await click(button('Apply'))
    expect(calls.at(-1)!.path).toBe('/admin/sign-ins?outcome=failed')
    expect(location.search).toBe('?outcome=failed')
  })
})

describe('profile edit', () => {
  it('sends only what changed, with the reason', async () => {
    await show(<EditProfile account="me" student={{ id: 's1', name: 'Aziz', surname: 'Karim', phone_number: '' } as never} done={vi.fn()} />)
    host.querySelector<HTMLInputElement>('input[name=surname]')!.value = 'Karimov'
    await click(button('Save profile'))
    expect(writes()).toEqual([])
    host.querySelector<HTMLInputElement>('input[name=reason]')!.value = 'Passport spelling'
    await click(button('Save profile'))
    expect(writes()).toEqual([{ path: '/admin/students/s1/profile', method: 'PATCH', body: { reason: 'Passport spelling', surname: 'Karimov' } }])
  })
})

describe('administration access', () => {
  it('shows a student nothing and asks the server for nothing', async () => {
    const student = { id: 'me', global_admin: false } as Student
    for (const page of ['overview', 'messages', 'sign-ins', 'student'] as const) {
      await show(<Management student={student} route={{ area: 'admin', page, id: 's1' }} />)
      expect(host.textContent).toBe('AdministrationAdministrator access required')
    }
    expect(calls).toEqual([])
  })
})
