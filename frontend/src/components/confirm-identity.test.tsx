// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import type { Student } from '../api'
import { ConfirmIdentity } from './confirm-identity'

const student = { id: 'student-1', nickname: 'sample' } as Student
const host = document.createElement('div')
let root: Root
let methods: string[]
let confirmed: boolean
let calls: { path: string; body?: unknown }[]
const telegramUser = { id: 7, hash: 'x' }

const button = (text: string) => [...host.querySelectorAll('button')].find(node => node.textContent === text)
const click = (text: string) => act(async () => { expect(button(text), text).toBeTruthy(); button(text)!.click() })
const writes = (path: string) => calls.filter(call => call.path === path)
const act428 = () => {
  const request = api('/telegram-link', 'POST', { keep: 'this' }, student.id)
  request.catch(() => undefined)
  return request
}

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  document.body.append(host)
  methods = ['email', 'telegram']
  confirmed = false
  calls = []
  window.Telegram = { Login: { auth: (_options, done) => done(telegramUser) } }
  vi.stubGlobal('open', () => ({}))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace('/api', '')
    calls.push({ path, body: init.body && JSON.parse(String(init.body)) })
    if (path === '/me/reauth') return Response.json({ methods, valid_until: null })
    if (path === '/config') return Response.json({ telegram_bot_id: 42 })
    if (path === '/me/reauth/email/start') return Response.json({ id: 'c1' })
    if (path === '/me/reauth/email/verify') { confirmed = true; return Response.json({ valid_until: 'x' }) }
    if (path === '/me/reauth/telegram') return Response.json({ code: 'reauth_wrong_account', message: 'x' }, { status: 403 })
    return confirmed ? Response.json({ url: 'done' }) : Response.json({ code: 'recent_sign_in_required', message: 'x' }, { status: 428 })
  }))
  root = createRoot(host)
  await act(async () => root.render(<ConfirmIdentity student={student} />))
})
afterEach(async () => {
  await act(async () => root.unmount())
  delete window.Telegram
  vi.unstubAllGlobals()
})

async function byEmail() {
  await act(async () => { host.querySelector('form')!.requestSubmit() })
  await act(async () => {
    const field = host.querySelector('input')!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, '123456')
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { host.querySelector('form')!.requestSubmit() })
}

describe('confirming the active account', () => {
  it('repeats the interrupted request with the same input after a proof', async () => {
    let request!: Promise<unknown>
    await act(async () => { request = act428() })
    expect(host.querySelector('dialog')?.textContent).toContain('sample')
    await click('Code by school email')
    await byEmail()
    await expect(request).resolves.toEqual({ url: 'done' })
    expect(writes('/telegram-link').map(call => call.body)).toEqual([{ keep: 'this' }, { keep: 'this' }])
    expect(host.querySelector('dialog')).toBeNull()
  })

  it('waits out the short pause that the proof itself started', async () => {
    const answers = [Response.json({ code: 'recent_sign_in_required' }, { status: 428 }), Response.json({ code: 'rate_limited', retry_after: 0.01 }, { status: 429 }), Response.json({ url: 'done' })]
    const usual = fetch
    vi.stubGlobal('fetch', (url: string, init: RequestInit) => url === '/api/telegram-link' ? Promise.resolve(answers.shift()!) : usual(url, init))
    let request!: Promise<unknown>
    await act(async () => { request = act428() })
    await click('Code by school email')
    await byEmail()
    await expect(request).resolves.toEqual({ url: 'done' })
  })

  it('explains a proof of another account and stays open', async () => {
    await act(async () => { void act428() })
    await click('Confirm with Telegram')
    expect(host.querySelector('dialog')?.textContent).toContain('belongs to another account')
    expect(host.querySelector('dialog')?.textContent).toContain('sample')
    expect(writes('/telegram-link')).toHaveLength(1)
  })

  it('leaves the action undone when it is closed', async () => {
    let request!: Promise<unknown>
    await act(async () => { request = act428() })
    await act(async () => { host.querySelector<HTMLButtonElement>('dialog header button')!.click() })
    await expect(request).rejects.toMatchObject({ code: 'recent_sign_in_required' })
    expect(writes('/telegram-link')).toHaveLength(1)
  })

  it('asks once for requests refused together', async () => {
    const both: Promise<unknown>[] = []
    await act(async () => { both.push(act428(), act428()) })
    expect(host.querySelectorAll('dialog')).toHaveLength(1)
    await click('Code by school email')
    await byEmail()
    await expect(Promise.all(both)).resolves.toEqual([{ url: 'done' }, { url: 'done' }])
  })

  it('never offers the launch data of a Mini App as proof', async () => {
    window.Telegram!.WebApp = { initData: 'user=1&hash=h', ready() {}, expand() {} }
    await act(async () => { void act428() })
    expect(button('Confirm with Telegram')).toBeUndefined()
    // Email is the only way left, so it is already chosen.
    expect(button('Send code')).toBeTruthy()
    expect(JSON.stringify(calls)).not.toContain('init_data')
  })
})
