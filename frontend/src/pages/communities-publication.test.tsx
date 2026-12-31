// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CommunityPublication } from './communities-publication'
import type { Publication } from './communities-publication'

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
HTMLDialogElement.prototype.showModal = function () { this.open = true }
HTMLDialogElement.prototype.close = function () { this.open = false }
const invite = 'https://t.me/+AbCdEfGhIjKlMnOp'
const start: Publication = { visibility: 'private', link: 'open', url: null, logo_url: null, has_link: true, revision: 'r1' }
const host = document.body.appendChild(document.createElement('div'))
const reload = vi.fn()
let root: Root
let calls: { path: string; method: string; body: unknown }[]
let answer: (path: string) => [number, unknown]

async function open(props: { saved?: Partial<Publication>; owner?: boolean } = {}) {
  root = createRoot(host)
  const saved = { ...start, ...props.saved }
  await act(async () => root.render(<CommunityPublication account="me" id="club" title="Chess club" saved={saved} owner={props.owner ?? true} reload={reload} />))
}
const button = (text: string) => [...host.querySelectorAll('button')].filter(node => node.textContent === text).at(-1)
async function press(text: string) {
  expect(button(text), text).toBeTruthy()
  await act(async () => { button(text)!.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
}
async function type(value: string) {
  const input = host.querySelector<HTMLInputElement>('dialog input')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  calls = []
  reload.mockClear()
  answer = () => [200, { ...start, visibility: 'public', revision: 'r2' }]
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    calls.push({ path, method: init.method!, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body })
    const [status, body] = answer(path)
    return new Response(JSON.stringify(body), { status })
  })
})
afterEach(async () => { await act(async () => root.unmount()); vi.unstubAllGlobals() })

describe('visibility', () => {
  it('explains the consequence before it changes anything, then uses the new revision', async () => {
    await open()
    await press('Make public')
    expect(host.textContent).toContain('Everyone signed in to 21ID will find it')
    expect(calls).toEqual([])
    await press('Make public')
    expect(calls).toEqual([{ path: '/api/communities/club/visibility', method: 'POST', body: { visibility: 'public', revision: 'r1' } }])
    await press('Make private')
    expect(host.textContent).toContain('People who already have the Telegram link can still use it')
    await press('Make private')
    expect(calls[1].body).toEqual({ visibility: 'private', revision: 'r2' })
  })

  it('offers the current settings when someone else was faster', async () => {
    answer = () => [409, { code: 'stale_revision', message: 'server text' }]
    await open()
    await press('Make public')
    await press('Make public')
    expect(host.textContent).toContain('Nothing was saved.')
    // The same revision would be refused again.
    expect(button('Make public')!.disabled).toBe(true)
    await press('Load the current settings')
    expect(reload).toHaveBeenCalledOnce()
    expect(host.querySelector('dialog')).toBeNull()
  })
})

describe('Telegram link', () => {
  it('asks for a private link only on request and never keeps it on the page', async () => {
    answer = () => [200, { url: invite }]
    await open()
    expect(calls).toEqual([])
    expect(host.textContent).not.toContain(invite)
    await press('Show link')
    expect(calls[0]).toMatchObject({ path: '/api/communities/club/link', method: 'GET' })
    expect(host.querySelector(`a[href="${invite}"]`)).toBeTruthy()
    await act(async () => host.querySelector<HTMLElement>('dialog .icon-button')!.click())
    expect(host.innerHTML).not.toContain(invite)
  })

  it('says why a person without membership gets no link', async () => {
    answer = () => [403, { code: 'community_link_restricted', message: 'server text' }]
    await open()
    await press('Show link')
    expect(host.textContent).toContain('Ask the owner for a 21ID join link.')
  })

  it('warns about invites and refuses them for a public community', async () => {
    await open()
    await press('Change link')
    expect(host.textContent).toContain('A 21ID join link checks each student.')
    await type(invite)
    await press('Save')
    expect(calls[0]).toEqual({ path: '/api/communities/club/telegram-link', method: 'PUT', body: { url: invite, revision: 'r1' } })
    // The answer made the community public.
    await press('Change link')
    await type(invite)
    expect(host.textContent).toContain('A public community needs a link like')
    expect(button('Save')!.disabled).toBe(true)
  })
})

describe('managers', () => {
  it('can change only the logo', async () => {
    await open({ owner: false, saved: { logo_url: '/api/icons/communities/a.jpg' } })
    for (const text of ['Make public', 'Change link']) expect(button(text)).toBeUndefined()
    expect(button('Replace logo')).toBeTruthy()
    await press('Remove')
    expect(calls).toEqual([])
    await press('Remove')
    expect(calls).toEqual([{ path: '/api/communities/club/logo', method: 'DELETE', body: undefined }])
  })
})
