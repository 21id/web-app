// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import type { CardOrder, PublicSeries } from '../card-orders'
import { SeriesLanding } from './card-landing'
import { PhysicalCard } from './card-order'

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
HTMLDialogElement.prototype.showModal = function () { this.open = true }
HTMLDialogElement.prototype.close = function () { this.open = false }
vi.mock('./card-preview', () => ({ PrintPreview: ({ details }: { details: { name: string; photo_url: string | null } }) => <p>Preview {details.name} {details.photo_url}</p> }))

const id = '11111111-1111-4111-8111-111111111111'
const series: PublicSeries = { id, name: 'Spring', price_tiyin: 6500000, pickup_campuses: ['Tashkent', 'Samarkand'], details_deadline: '2030-01-01T10:00:00Z', offer_url: 'https://x.example/v1/offer.pdf', offer_version: 'v1', state: 'open', left: 3 }
const draft = { name: 'Anna', surname: 'Testova', nickname: 'anna', campus: 'Tashkent', student_id: '01 001 001', photo_url: 'https://s3.example/a.jpg', version: 'd1', missing: [] as string[], photo_rules: { min_width: 600, min_height: 800, ratio: '3:4', max_bytes: 5242880, formats: ['image/jpeg'] } }
const order: CardOrder = {
  id: 'o1', series_id: id, series_name: 'Spring', application_id: 'a1', status: 'reserved', payment_status: 'pending', price_tiyin: 6500000, pickup_campus: 'Tashkent', offer_url: series.offer_url, offer_version: 'v1',
  checkout_url: 'https://pay.example/o1', payment_view_url: null, can_cancel: true, expires_at: '2030-01-02T10:00:00Z', needs_refund: false, details_deadline: series.details_deadline, photo_status: 'pending', photo_reason: null, can_change_details: true,
  card: { name: 'Anna', surname: 'Testova', nickname: 'anna', campus: 'Tashkent', photo_url: null, document: null },
  timeline: [{ step: 'ordered', state: 'done', at: '2026-01-01T10:00:00Z' }, { step: 'paid', state: 'current', at: null }, { step: 'photo', state: 'todo', at: null }, { step: 'printed', state: 'todo', at: null }, { step: 'handed_over', state: 'todo', at: null }],
}
const student = { id: 'me', nickname: 'anna', name: 'Anna', surname: 'Testova', photo_url: '', wave: 'W', tribe_logo: '', card: null } as unknown as Student
const host = document.body.appendChild(document.createElement('div'))
let root: Root
let orders: CardOrder[]
let answers: Record<string, () => [number, unknown]>
let sent: { key: string; body?: unknown }[]

const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 5)))
const button = (text: string, scope: ParentNode = host) => [...scope.querySelectorAll<HTMLElement>('button, a, label')].find(node => node.textContent!.startsWith(text))
async function press(text: string, scope?: ParentNode) {
  expect(button(text, scope), text).toBeTruthy()
  await act(async () => button(text, scope)!.click())
  await settle()
}
async function open(search = `?series=${id}`) {
  history.replaceState(null, '', `/physical${search}`)
  await act(async () => root.render(<PhysicalCard student={student} />))
  await settle()
}
async function fill() {
  await act(async () => {
    const select = host.querySelector('select')!
    select.value = 'Tashkent'
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await press('Everything is right')
  await press('I accept the public offer')
}
const placed = () => sent.filter(call => call.key === 'POST /issuance/orders')

beforeEach(() => {
  root = createRoot(host)
  orders = []
  sent = []
  answers = { [`GET /issuance/series/${id}`]: () => [200, series], 'GET /issuance/card': () => [200, draft], 'GET /issuance/series': () => [200, [series]], 'GET /physical': () => [200, { rows: [] }], 'GET /issuance/orders': () => [200, orders], 'POST /issuance/orders/o1/refresh': () => [200, orders[0]] }
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace('/api', '')}`
    sent.push({ key, body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined })
    const [status, body] = answers[key]?.() ?? [404, { message: `no answer for ${key}` }]
    return new Response(JSON.stringify(body), { status })
  })
})
afterEach(async () => { await act(async () => root.unmount()); vi.unstubAllGlobals(); sessionStorage.clear() })

describe('shared link without a session', () => {
  const landing = async (search = `?series=${id}`) => { await act(async () => root.render(<SeriesLanding search={search} />)); await settle() }

  it('shows price, places and offer, and comes back after sign-in with the whole address', async () => {
    await landing(`?series=${id}&order=o1`)
    for (const text of ['Spring', '65,000 UZS', 'Places left3', 'Tashkent, Samarkand']) expect(host.textContent).toContain(text)
    expect(button('Read the public offer')!.getAttribute('href')).toBe(series.offer_url)
    const signIn = button('Sign in to order')!
    expect(signIn.getAttribute('href')).toBe('/api/signin/start')
    signIn.addEventListener('click', event => event.preventDefault())
    await press('Sign in to order')
    expect(sessionStorage.getItem('21id:return')).toBe(`/physical?series=${id}&order=o1`)
  })

  it.each([['full', 'No cards are left'], ['closed', 'Ordering is closed']] as const)('explains a %s series', async (state, text) => {
    answers[`GET /issuance/series/${id}`] = () => [200, { ...series, state, left: 0 }]
    await landing()
    expect(host.textContent).toContain(text)
    expect(button('Sign in to order')).toBeUndefined()
  })

  it('explains an unknown, an unopened and a broken link', async () => {
    answers[`GET /issuance/series/${id}`] = () => [404, { code: 'series_not_found', message: 'x' }]
    await landing()
    expect(host.textContent).toContain('This link does not work')
    await act(async () => root.unmount())
    root = createRoot(host)
    sent = []
    await landing('?series=oops')
    expect(host.textContent).toContain('This link does not work')
    expect(sent).toEqual([])
  })
})

describe('ordering', () => {
  it('starts with the offer unaccepted and sends nothing until everything is confirmed', async () => {
    await open()
    expect([...host.querySelectorAll<HTMLInputElement>('input[type=checkbox]')].map(input => input.checked)).toEqual([false, false])
    await press('Order and pay')
    expect(host.textContent).toContain('Choose where you will pick the card up.')
    expect(placed()).toEqual([])
    await fill()
    answers['POST /issuance/orders'] = () => { orders = [order]; return [200, { ...order, checkout_url: null }] }
    await press('Order and pay')
    expect(placed()[0].body).toEqual({ series_id: id, pickup_campus: 'Tashkent', offer_version: 'v1', details_version: 'd1', agree_offer: true, agree_print: true })
    expect(host.querySelector('[aria-current=step]')?.textContent).toContain('Pay before')
  })

  it('asks for a photo first', async () => {
    answers['GET /issuance/card'] = () => [200, { ...draft, photo_url: null, missing: ['photo'] }]
    await open()
    await press('Order and pay')
    expect(host.querySelector('[data-block=photo]')?.textContent).toContain('Add a photo for the card.')
    expect(placed()).toEqual([])
  })

  it('clears the confirmation when the details changed meanwhile', async () => {
    await open()
    await fill()
    answers['POST /issuance/orders'] = () => [409, { code: 'details_changed', message: 'x' }]
    await press('Order and pay')
    expect(host.querySelector('[data-block=details] [role=alert]')).toBeTruthy()
    expect(host.querySelector<HTMLInputElement>('[data-block=details] input')!.checked).toBe(false)
    expect(host.querySelector<HTMLInputElement>('[data-block=offer] input')!.checked).toBe(true)
  })

  it('says when ordering is possible again after the daily limit', async () => {
    await open()
    await fill()
    answers['POST /issuance/orders'] = () => [429, { code: 'order_limit', message: 'x', retry_after: 7200 }]
    await press('Order and pay')
    expect(host.textContent).toMatch(/You can order again after \d/)
    expect(host.textContent).not.toContain('Please wait a moment')
  })

  it('replaces the form when the last card was taken meanwhile', async () => {
    await open()
    await fill()
    answers['POST /issuance/orders'] = () => { answers[`GET /issuance/series/${id}`] = () => [200, { ...series, state: 'full', left: 0 }]; return [409, { code: 'series_full', message: 'x' }] }
    await press('Order and pay')
    expect(host.textContent).toContain('No cards are left')
    expect(host.querySelector('.series-row')).toBeNull()
    expect(button('Order and pay')).toBeUndefined()
  })
})

describe('an existing order', () => {
  it('cancels only after a confirmation', async () => {
    orders = [order]
    answers[`GET /issuance/series/${id}`] = () => [200, { ...series, left: orders[0].status === 'cancelled' ? 3 : 2 }]
    await open()
    expect(button('Order and pay')).toBeUndefined()
    await press('Cancel order')
    expect(sent.some(call => call.key.endsWith('/cancel'))).toBe(false)
    answers['POST /issuance/orders/o1/cancel'] = () => { orders = [{ ...order, status: 'cancelled', can_cancel: false }]; return [200, orders[0]] }
    await press('Cancel order', host.querySelector('dialog')!)
    expect(button('Order and pay')).toBeTruthy()
    // The place the order held is free again.
    expect(host.querySelector('.series-facts')?.textContent).toContain('Places left3')
    expect(host.querySelector('.past-orders')?.textContent).toContain('Payment: Unpaid')
  })

  it('offers neither payment nor cancellation when the payment was never confirmed', async () => {
    orders = [{ ...order, payment_status: 'unknown', can_cancel: false, expires_at: null }]
    await open()
    expect(host.textContent).toContain('Do not pay again.')
    expect(button('Continue to payment')).toBeUndefined()
    expect(button('Cancel order')).toBeUndefined()
  })

  it('shows money that has to be returned, also beside a new form', async () => {
    orders = [{ ...order, status: 'cancelled', can_cancel: false, needs_refund: true }]
    await open()
    expect(host.querySelector('[role=alert]')?.textContent).toContain('an administrator has to return the money')
    expect(button('Order and pay')).toBeTruthy()
  })

  it('names the reason of a rejected photo and offers another one', async () => {
    orders = [{ ...order, status: 'paid', payment_status: 'paid', can_cancel: false, photo_status: 'rejected', photo_reason: 'Face is hidden', timeline: order.timeline.map(step => step.step === 'photo' ? { ...step, state: 'problem' } : step) }]
    await open()
    expect(host.querySelector('[data-state=problem]')?.textContent).toContain('Not accepted: Face is hidden')
    await press('Choose another photo')
    expect(host.querySelector('dialog')?.textContent).toContain('At least 600×800 pixels')
  })

  it('opens the order a bot message names, and ignores a foreign one', async () => {
    orders = [{ ...order, id: 'old', status: 'cancelled', can_cancel: false, series_name: 'Autumn' }]
    await open(`?series=${id}&order=old`)
    expect(host.querySelector('.card-order h2')?.textContent).toBe('Autumn')
    await act(async () => root.unmount())
    root = createRoot(host)
    await open(`?series=${id}&order=foreign`)
    expect(host.querySelector('.physical-card > .card-order')).toBeNull()
  })
})
