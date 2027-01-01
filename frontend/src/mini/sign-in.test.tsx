// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MiniApp } from './api'
import { promptGuard, readMessage } from './protocol'
import { MiniWindow } from './window'

const origin = 'https://demo.21app.uz'
const app: MiniApp = { id: 'a1', slug: 'demo', name: 'Demo app', description: 'x', url: `${origin}/`, position: 0, test: false, consent: 'required' }
const scope = { id: 'email', title: 'Email', description: 'Your email', sensitive: true, reason: 'Sends receipts', locked: true }
let agreed: boolean
let calls: { path: string; body?: Record<string, unknown> }[]
let root: Root
let host: HTMLDivElement
let post: ReturnType<typeof vi.fn>
const close = vi.fn()
const enter = vi.fn()

const json = (status: number, body: unknown) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const settle = (ms = 0) => act(() => new Promise(resolve => setTimeout(resolve, ms)))
const frame = () => host.querySelector('iframe')!
const sheet = () => host.querySelector('.mini-sheet')
const press = async (text: string) => {
  const target = [...host.querySelectorAll('button')].find(node => node.textContent === text)
  expect(target, text).toBeTruthy()
  await act(async () => { target!.click() })
  await settle()
}
/** The slider over a running app. A mouse click or tap has a count, Enter and Space have none. */
const knob = async (detail: number) => {
  const target = sheet()!.querySelector<HTMLButtonElement>('button.knob')!
  await act(async () => { target.dispatchEvent(new MouseEvent('click', { bubbles: true, detail })) })
  await settle()
}
const send = async (data: unknown, from = origin) => {
  await act(async () => { window.dispatchEvent(new MessageEvent('message', { data, origin: from, source: frame().contentWindow })) })
  await settle()
}
const sent = (type: string) => post.mock.calls.map(([message]) => message as { type: string }).filter(message => message.type === type)
const viewer = { account: 'me', student: { nickname: 'annaivan' } }
const open = async (signedIn = true) => {
  await act(async () => root.render(<MiniWindow app={app} viewer={signedIn ? viewer : undefined} enter={enter} close={close} />))
  await settle()
  post = vi.fn()
  frame().contentWindow!.postMessage = post as never
  await send({ type: '21id:ready' })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  window.matchMedia = () => ({ matches: false }) as MediaQueryList
  agreed = false
  calls = []
  close.mockClear()
  enter.mockClear()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const path = url.split('?')[0]
    const body = init.body ? JSON.parse(init.body as string) as Record<string, unknown> : undefined
    calls.push({ path, body })
    if (path.endsWith('/consent')) { agreed = true; return json(204, null) }
    if (!body?.sign_in) return json(200, { url: app.url, protocol: 2, consent: agreed ? 'granted' : 'required', scopes: agreed ? [] : [scope] })
    return agreed ? json(200, { url: app.url, data: 'signed' }) : json(409, { code: 'consent_required', scopes: [scope] })
  })
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

describe('an app that opens without sign-in', () => {
  it('opens at once and hears the same whether or not somebody is signed in', async () => {
    const heard: unknown[] = []
    for (const signedIn of [true, false]) {
      await open(signedIn)
      expect(host.querySelector('.mini-consent')).toBeNull()
      await send({ type: '21id:sign-in', id: 'r1', resume: true })
      await send({ type: '21id:refresh-launch' })
      heard.push(post.mock.calls)
      await act(async () => root.render(null))
    }
    expect(heard[0]).toEqual(heard[1])
    expect(heard[0]).toHaveLength(3)
    expect((heard[0] as [object, string][])[0]).toEqual([{ type: '21id:launch', protocol: 2, lang: 'en', theme: 'dark', safeArea: expect.anything() as unknown }, origin])
    expect((heard[0] as [object, string][])[1]).toEqual([{ type: '21id:sign-in-declined', id: 'r1', code: 'consent_needed' }, origin])
    // The refusal comes without asking the server, whose delay would tell them apart.
    expect(calls.some(call => call.body?.sign_in)).toBe(false)
  })

  it('shows the consent over the running app and signs in after it', async () => {
    await open()
    const running = frame()
    await send({ type: '21id:sign-in', id: 's1', resume: false, reason: 'Your name\u202E goes\non the note' })
    expect(sheet()?.textContent).toContain('Demo app says:')
    expect(sheet()?.querySelector('q')?.textContent).toBe('Your name goes on the note')
    expect(sheet()?.textContent).toContain('Your nickname, campus and wave')
    expect(frame()).toBe(running)
    // A press meant for the app does nothing at first.
    await knob(0)
    expect(calls.some(call => call.path.endsWith('/consent'))).toBe(false)
    await settle(650)
    // No button agrees with one press, and a tap on the slider is not a slide.
    expect([...sheet()!.querySelectorAll('button')].map(node => node.textContent)).toEqual(['', 'Cancel'])
    await knob(1)
    expect(calls.some(call => call.path.endsWith('/consent'))).toBe(false)
    await knob(0)
    expect(calls.find(call => call.path.endsWith('/consent'))?.body).toEqual({ scopes: ['email'], asked: ['email'] })
    expect(post).toHaveBeenLastCalledWith({ type: '21id:signed-in', id: 's1', data: 'signed' }, origin)
    expect(sheet()).toBeNull()
    expect(frame()).toBe(running)
  })

  it('resumes silently once agreed', async () => {
    agreed = true
    await open()
    await send({ type: '21id:sign-in', id: 'r1', resume: true })
    expect(post).toHaveBeenLastCalledWith({ type: '21id:signed-in', id: 'r1', data: 'signed' }, origin)
    expect(sheet()).toBeNull()
  })

  it('a decline keeps the app open, and asking again is limited', async () => {
    await open()
    for (const id of ['s1', 's2']) {
      await send({ type: '21id:sign-in', id, resume: false })
      expect(sheet(), id).not.toBeNull()
      await press('Cancel')
      expect(post).toHaveBeenLastCalledWith({ type: '21id:sign-in-declined', id, code: 'declined' }, origin)
    }
    await send({ type: '21id:sign-in', id: 's3', resume: false })
    expect(sheet()).toBeNull()
    expect(post).toHaveBeenLastCalledWith({ type: '21id:sign-in-declined', id: 's3', code: 'declined' }, origin)
    expect(close).not.toHaveBeenCalled()
    expect(calls.some(call => call.path.endsWith('/consent'))).toBe(false)
  })

  it('answers one request at a time and only its own frame and origin', async () => {
    await open()
    await send({ type: '21id:sign-in', id: 'x', resume: false }, 'https://evil.example')
    expect(sheet()).toBeNull()
    await send({ type: '21id:sign-in', id: 's1', resume: false })
    await send({ type: '21id:sign-in', id: 's2', resume: false })
    expect(sent('21id:sign-in-declined')).toEqual([{ type: '21id:sign-in-declined', id: 's2', code: 'declined' }])
    expect(sheet()).not.toBeNull()
  })

  it('leads somebody who is not signed in to the sign-in page, after a press', async () => {
    await open(false)
    await send({ type: '21id:sign-in', id: 's1', resume: false, reason: 'To save it' })
    expect(sheet()?.textContent).toContain('Sign in to 21ID first')
    expect(enter).not.toHaveBeenCalled()
    await settle(650)
    await press('Sign in with 21ID')
    expect(enter).toHaveBeenCalledOnce()
    expect(calls).toEqual([])
  })
})

describe('prompt guard', () => {
  it('needs a press inside the app after a decline, or a minute', () => {
    let at = 0
    let active = false
    const guard = promptGuard(() => at, () => active)
    const ask = (allowed: boolean) => { expect(guard.allow()).toBe(allowed) }
    ask(true); ask(true)
    // The Cancel button itself activates the window: it is no press in the app.
    at = 1000; active = true; guard.pressed(); guard.declined()
    ask(true)
    at = 3000; ask(false)
    at = 7000; ask(true)
    active = false; ask(false)
    at = 62_000; ask(true); ask(false)
    guard.accepted(); ask(true)
  })
})

describe('sign-in message', () => {
  const read = (data: object) => readMessage({ source: 1, origin, data }, 1, origin)
  it('takes a plain id and at most 120 characters of plain text', () => {
    expect(read({ type: '21id:sign-in', id: 'a-1_', resume: false, reason: 'x'.repeat(200) })).toEqual({ type: 'sign-in', id: 'a-1_', resume: false, reason: 'x'.repeat(120) })
    expect(read({ type: '21id:sign-in', id: 'a', resume: true, reason: { a: 1 } })).toMatchObject({ reason: '' })
    for (const bad of [{ id: '' }, { id: 5 }, { id: '<b>' }, { resume: 'yes' }, { id: 'x'.repeat(101) }]) expect(read({ type: '21id:sign-in', id: 'a', resume: true, ...bad })).toBeNull()
  })
})
