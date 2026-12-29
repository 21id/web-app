/** A rendered interface with the API faked at the network boundary. Import only from jsdom tests. */
import { act } from 'react'
import type { ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, vi } from 'vitest'
import { mismatch } from './contract'

export type Call = { method: string; path: string; query: URLSearchParams; body?: unknown; account: string | null; headers: Headers }
type Reply = ((call: Call) => unknown) | object | null

export const reply = (status: number, body: unknown = null) => new Response(status === 204 ? null : JSON.stringify(body), { status })
/** An error in the server's {code, message} shape. */
export const refusal = (status: number, message: string, code?: string, extra: object = {}) => () => reply(status, { message, code, ...extra })
export const offline = () => () => Promise.reject(new TypeError('Failed to fetch'))
/** A reply that waits until the test releases it. */
export function held(body: unknown = {}) {
  let release!: (value?: unknown) => void
  const promise = new Promise<unknown>(resolve => { release = resolve })
  return { route: () => promise.then(value => reply(200, value ?? body)), release: (value?: unknown) => act(async () => { release(value); await promise }) }
}

export let calls: Call[] = []
export let routes: Record<string, Reply> = {}
let root: Root | undefined
export let host: HTMLDivElement
/** Faked replies the backend could not have sent; any of them fails the test. */
let mismatches: string[] = []

export const settle = (ms = 0) => act(() => new Promise<void>(resolve => setTimeout(resolve, ms)))

export function setup() {
  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    HTMLDialogElement.prototype.showModal = function () { this.open = true }
    HTMLDialogElement.prototype.close = function () { this.open = false }
    Element.prototype.scrollIntoView = () => undefined
    window.scrollTo = () => undefined
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduce'), addEventListener() {}, removeEventListener() {} }))
    vi.stubGlobal('confirm', vi.fn(() => true))
    calls = []
    routes = {}
    mismatches = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
      const address = new URL(url, 'http://localhost')
      const headers = new Headers(init.headers)
      const call: Call = {
        method: init.method ?? 'GET', path: address.pathname.replace(/^\/api/, ''), query: address.searchParams, headers,
        body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body, account: headers.get('X-21ID-Account'),
      }
      calls.push(call)
      const key = `${call.method} ${call.path}`
      if (!(key in routes)) return reply(404, { message: `No fake for ${key}` })
      const route = routes[key]
      const value = await (typeof route === 'function' ? (route as (call: Call) => unknown)(call) : route)
      const response = value instanceof Response ? value : reply(200, value)
      // Only /api is in openapi.json; the sign-in service answers the rest.
      if (response.ok && address.pathname.startsWith('/api/')) {
        const wrong = mismatch(call.method, address.pathname, response.status, response.status === 204 ? null : await response.clone().json())
        if (wrong) mismatches.push(wrong)
      }
      return response
    }))
    history.replaceState(null, '', '/')
    host = document.body.appendChild(document.createElement('div'))
    root = createRoot(host)
  })
  afterEach(async () => {
    await act(async () => root?.unmount())
    root = undefined
    document.body.innerHTML = ''
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    vi.useRealTimers()
    sessionStorage.clear()
    localStorage.clear()
    expect(mismatches).toEqual([])
  })
}

export async function show(node: ReactNode) {
  await act(async () => root!.render(node))
  await settle()
}

export const page = () => document.body.textContent ?? ''

export async function until(ready: () => unknown, what = 'condition') {
  for (let turn = 0; turn < 200 && !ready(); turn += 1) await settle(10)
  expect(ready(), `${what}\n${page().slice(0, 1500)}`).toBeTruthy()
}
export const shows = (text: string) => until(() => page().includes(text), `shows "${text}"`)

const label = (node: Element) => node.getAttribute('aria-label') || node.textContent?.trim() || ''
export const find = (name: string, scope: ParentNode = document) => [...scope.querySelectorAll<HTMLElement>('button, a, summary')].find(node => label(node) === name)
export function button(name: string, scope: ParentNode = document) {
  const node = find(name, scope) as HTMLButtonElement | undefined
  expect(node, `button "${name}"\n${page().slice(0, 1500)}`).toBeTruthy()
  return node!
}
export async function click(target: string | HTMLElement, scope?: ParentNode) {
  const node = typeof target === 'string' ? button(target, scope) : target
  await act(async () => { node.click() })
  await settle()
}
/** The control inside (or named by) a label. */
export function field<T extends HTMLElement = HTMLInputElement>(name: string, scope: ParentNode = document): T {
  const labelled = [...scope.querySelectorAll('label')].find(node => node.textContent?.trim().startsWith(name))?.querySelector('input, select, textarea')
  const node = labelled ?? scope.querySelector(`[aria-label="${name}"], [name="${name}"]`)
  expect(node, `field "${name}"\n${page().slice(0, 1500)}`).toBeTruthy()
  return node as T
}
export async function type(target: string | Element, value: string, scope?: ParentNode) {
  const node = (typeof target === 'string' ? field(target, scope) : target) as HTMLInputElement
  const prototype = node instanceof HTMLSelectElement ? HTMLSelectElement : node instanceof HTMLTextAreaElement ? HTMLTextAreaElement : HTMLInputElement
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype.prototype, 'value')!.set!.call(node, value)
    node.dispatchEvent(new Event(node instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
  })
}
export async function submit(node: Element) {
  const form = node.closest('form')!
  await act(async () => { form.requestSubmit() })
  await settle()
}
export async function fire(node: EventTarget, event: Event) {
  await act(async () => { node.dispatchEvent(event) })
  await settle()
}
export const key = (node: EventTarget, name: string, extra: KeyboardEventInit = {}) => fire(node, new KeyboardEvent('keydown', { key: name, bubbles: true, ...extra }))
export const sent = (method: string, path?: string) => calls.filter(call => call.method === method && (!path || call.path === path))
export const writes = () => calls.filter(call => call.method !== 'GET')
export const dialog = () => document.querySelector('dialog')!
/** Answers the question asked in the page, and returns what it asked. */
export async function answer(yes: boolean) {
  const asked = [...document.querySelectorAll('dialog')].at(-1)!
  const question = asked.querySelector('p')?.textContent
  await click(yes ? 'Confirm' : 'Cancel', asked)
  return question
}
