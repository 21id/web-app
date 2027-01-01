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
  methods = ['email', 'push']
  confirmed = false
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace('/api', '')
    calls.push({ path, body: init.body && JSON.parse(String(init.body)) })
    if (path.startsWith('/me/reauth?')) return Response.json({ methods, valid_until: null })
    if (path === '/config') return Response.json({ telegram_bot_id: 42 })
    if (path === '/me/reauth/email/start') return Response.json({ id: 'c1' })
    if (path === '/me/reauth/email/verify') { confirmed = true; return Response.json({ valid_until: 'x' }) }
    if (path === '/me/reauth/telegram/start') return Response.json({ id: 'p1', number: 42 })
    if (path === '/me/reauth/telegram/status') { confirmed = true; return Response.json({ state: 'approved' }) }
    return confirmed ? Response.json({ url: 'done' }) : Response.json({ code: 'recent_sign_in_required', message: 'x' }, { status: 428 })
  }))
  root = createRoot(host)
  await act(async () => root.render(<ConfirmIdentity student={student} />))
})
afterEach(async () => {
  await act(async () => root.unmount())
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

  it('shows the number to tap and repeats the request once approved', async () => {
    vi.useFakeTimers()
    let request!: Promise<unknown>
    await act(async () => { request = act428() })
    await click('Approve in Telegram')
    expect(host.querySelector('dialog')?.textContent).toContain('42')
    await act(async () => { await vi.advanceTimersByTimeAsync(2100) })
    vi.useRealTimers()
    await expect(request).resolves.toEqual({ url: 'done' })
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

  const answering = (handlers: Record<string, () => Response>) => {
    const usual = fetch
    vi.stubGlobal('fetch', (url: string, init: RequestInit) => handlers[url.replace('/api', '').split('?')[0]] ? Promise.resolve(handlers[url.replace('/api', '').split('?')[0]]()) : usual(url, init))
  }
  const refused = (code: string, message: string) => () => Response.json({ code, message }, { status: 400 })
  const open = async () => { await act(async () => { act428() }) }
  const typeCode = async () => {
    await act(async () => {
      const field = host.querySelector('input')!
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, '123456')
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => { host.querySelector('form')!.requestSubmit() })
  }

  it('offers to load the ways again after a failure', async () => {
    let tries = 0
    answering({ '/me/reauth': () => tries++ ? Response.json({ methods: [] }) : refused('unavailable', 'Server is away')() })
    await open()
    expect(host.textContent).toContain('Server is away')
    await click('Try again')
    expect(host.textContent).toContain('There is no way to confirm here.')
  })

  it('says why a push could not be sent', async () => {
    answering({ '/me/reauth/telegram/start': refused('bot_blocked', 'Open the bot first') })
    await open()
    await click('Approve in Telegram')
    expect(host.textContent).toContain('Open the bot first')
    expect(button('Approve in Telegram')).toBeTruthy()
  })

  it('stays open after a wrong code and starts over once the code is spent', async () => {
    methods = ['code']
    let state = 'pending'
    let broken = false
    answering({ '/me/reauth/telegram/start': () => Response.json({ id: 'p1', number: null }), '/me/reauth/telegram/code': () => broken ? refused('failed', 'Slow down')() : Response.json({ state }) })
    await open()
    await click('Code from the 21ID bot')
    await typeCode()
    expect(host.textContent).toContain('That code did not work.')
    expect(host.querySelector('input')).toBeTruthy()
    broken = true
    await act(async () => { host.querySelector('form')!.requestSubmit() })
    expect(host.textContent).toContain('Slow down')
    broken = false
    state = 'expired'
    await act(async () => { host.querySelector('form')!.requestSubmit() })
    expect(host.querySelector('input')).toBeNull()
  })

  it.each([
    [() => Response.json({ state: 'rejected' }), 'It was not approved. Try again.'],
    [refused('gone', 'The request expired'), 'The request expired'],
  ])('reports a push that ends without approval: %#', async (status, message) => {
    answering({ '/me/reauth/telegram/status': status })
    await open()
    await click('Approve in Telegram')
    expect(host.textContent).toContain('42')
    await act(() => new Promise<void>(resolve => setTimeout(resolve, 2100)))
    expect(host.textContent).toContain(message)
  })

  it('names a passkey of another account', async () => {
    methods = ['passkey']
    vi.stubGlobal('PublicKeyCredential', class { static parseRequestOptionsFromJSON(value: unknown) { return value } static parseCreationOptionsFromJSON(value: unknown) { return value } toJSON() { return {} } })
    const credential = new (PublicKeyCredential as unknown as new () => object)()
    Object.defineProperty(navigator, 'credentials', { configurable: true, value: { get: async () => credential } })
    let wrong = true
    answering({
      '/me/reauth/passkey/options': () => Response.json({ ceremony: 'c', publicKey: {} }),
      '/me/reauth/passkey/verify': () => wrong ? refused('reauth_wrong_account', 'x')() : refused('failed', 'Passkey refused')(),
    })
    await open()
    await click('Confirm with a passkey')
    expect(host.textContent).toContain('That belongs to another account. Confirm as sample.')
    wrong = false
    await click('Confirm with a passkey')
    expect(host.textContent).toContain('Passkey refused')
    expect(host.textContent).not.toContain('another account')
  })
})
