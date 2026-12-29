// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CardSeries } from './series'

const host = document.createElement('div')
const counts = { needs_refund: 0, photo_review: 0, photo_rejected: 0, unpaid: 1, to_print: 0, printed: 0, handed_over: 0, cancelled: 0 }
const row = { id: 's1', name: 'Autumn', limit: 5, reserved: 1, paid: 0, left: 4, price_tiyin: 6500000, pickup_campuses: ['Tashkent'], details_deadline: '2030-01-01T00:00:00Z', offer_url: 'https://x.example/v1/o.pdf', offer_version: 'v1', audience: 'all_verified', state: 'open', link: 'https://app.example/physical?series=s1', announced_at: null, opened_at: 'x', closed_at: null, counts }
const order = { id: 'o1', application_id: 'a1', status: 'reserved', payment_status: 'pending', pickup_campus: 'Tashkent', ready_to_print: false, needs_refund: false, photo_status: 'pending', revision: 'r1', student: { id: 'u1', nickname: 'anna' }, card: { name: 'Anna', surname: 'Testova', nickname: 'anna', campus: 'Tashkent', photo_url: 'https://s3.example/a.jpg', document: null } }
let root: Root
let series: object[]
let orders: object[]
let sent: { path: string; body: unknown }[]
let answers: Record<string, () => Response>

const settle = () => act(() => new Promise(resolve => setTimeout(resolve, 5)))
const button = (text: string, scope: ParentNode = host) => [...scope.querySelectorAll('button')].find(node => node.textContent!.startsWith(text))
async function press(text: string, scope?: ParentNode) {
  expect(button(text, scope), text).toBeTruthy()
  await act(async () => button(text, scope)!.click())
  await settle()
}
async function show(search = '?series=s1') {
  history.replaceState(null, '', `/admin/cards/series${search}`)
  await act(async () => root.render(<CardSeries account="admin" />))
  await settle()
}
async function type(field: Element, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')!.set!.call(field, value)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
async function cancel(confirm = false) {
  await press('Cancel order')
  const dialog = host.querySelector('dialog')!
  await type(dialog.querySelector('textarea')!, 'student asked')
  if (confirm) await act(async () => dialog.querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
  await press('Cancel order', dialog)
}

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  document.body.append(host)
  series = [row]
  orders = [order]
  sent = []
  answers = {}
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace('/api/admin', '')
    if (init.method === 'POST') sent.push({ path, body: init.body ? JSON.parse(String(init.body)) : undefined })
    if (answers[path]) return answers[path]()
    if (path.endsWith('/cancel')) { orders = [{ ...order, status: 'cancelled' }]; return Response.json(orders[0]) }
    if (path.includes('/orders?')) return Response.json(orders)
    if (path === '/issuance/series') return Response.json(series)
    if (path === '/card-settings') return Response.json({ campuses: [{ name: 'Tashkent' }] })
    return Response.json({})
  }))
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it('cancels an unpaid order with a reason', async () => {
  await show()
  await cancel()
  expect(sent.filter(call => call.path.endsWith('/cancel')).map(call => call.body)).toEqual([{ reason: 'student asked' }])
  expect(host.querySelector('.order-row .chip')?.textContent).toBe('Cancelled')
  expect(button('Cancel order')).toBeUndefined()
})

it('needs an explicit word for an order whose payment was never confirmed', async () => {
  orders = [{ ...order, payment_status: 'unknown' }]
  await show()
  await cancel()
  expect(sent).toEqual([])
  await cancel(true)
  expect(sent.at(-1)!.body).toEqual({ reason: 'student asked', confirm_unknown: true })
})

it('tells the administrator about money to return', async () => {
  orders = [{ ...order, status: 'cancelled', needs_refund: true }]
  series = [{ ...row, counts: { ...counts, needs_refund: 1 } }]
  await show()
  expect(host.textContent).toContain('Paid after cancellation, refund needed')
  expect(host.textContent).toContain('Return it to the student')
  expect(button('Refund needed')).toBeTruthy()
})

it('announces only after showing how many people get the message', async () => {
  answers['/issuance/series/s1/audience'] = () => Response.json({ count: 42 })
  answers['/issuance/series/s1/announce'] = () => Response.json({ queued: 42 })
  await show()
  await press('Announce in Telegram')
  expect(host.querySelector('dialog')?.textContent).toContain('People who get the message: 42')
  expect(sent).toEqual([])
  await press('Send to 42')
  expect(sent).toEqual([{ path: '/issuance/series/s1/announce', body: { expected: 42 } }])
  expect(host.textContent).toContain('Messages queued: 42')
})

it('asks again when the audience has changed', async () => {
  let count = 42
  answers['/issuance/series/s1/audience'] = () => Response.json({ count })
  answers['/issuance/series/s1/announce'] = () => { count = 43; return Response.json({ code: 'audience_changed', message: 'x', count }, { status: 409 }) }
  await show()
  await press('Announce in Telegram')
  await press('Send to 42')
  expect(host.querySelector('dialog')?.textContent).toContain('People who get the message: 43')
})

it('opens and closes a series without a message', async () => {
  series = [{ ...row, state: 'draft' }]
  await show()
  expect(button('Copy link')).toBeUndefined()
  await press('Open without a message')
  expect(sent).toEqual([])
  await press('Open', host.querySelector('dialog')!)
  expect(sent.map(call => call.path)).toEqual(['/issuance/series/s1/open'])
})

it('refuses to create a series without a valid offer and says why', async () => {
  series = [{ ...row, offer_url: 'http://x.example/v1', name: 'Last' }]
  await show('?new=1')
  await type(host.querySelector('[name=name]')!, 'Spring')
  await type(host.querySelector('[name=limit]')!, '10')
  await type(host.querySelector('[name=deadline]')!, '2030-01-01T10:00')
  expect(host.querySelector<HTMLInputElement>('[name=price]')!.value).toBe('65000')
  await press('Create series')
  expect(host.querySelector('#series-offer_url')?.textContent).toContain('A series cannot open without a public offer.')
  await type(host.querySelector('[name=offer_url]')!, 'https://x.example/v1/o.pdf')
  await press('Create series')
  expect(sent).toEqual([])
  await press('Create series', host.querySelector('dialog')!)
  expect(sent[0].body).toMatchObject({ name: 'Spring', limit: 10, price_tiyin: 6500000, pickup_campuses: ['Tashkent'], offer_version: 'v1' })
})

it('rejects a photo only with a reason, then shows the next one', async () => {
  orders = [{ ...order, status: 'paid', payment_status: 'paid' }, { ...order, id: 'o2', status: 'paid', payment_status: 'paid', revision: 'r2', student: { id: 'u2', nickname: 'boris' } }]
  series = [{ ...row, counts: { ...counts, photo_review: 2 } }]
  await show()
  await press('Check photos (2)')
  await press('Reject')
  expect(button('Reject photo')!.disabled).toBe(true)
  await press('The photo is blurred')
  await press('Reject photo')
  expect(sent).toEqual([{ path: '/issuance/orders/o1/photo', body: { decision: 'reject', revision: 'r1', reason: 'The photo is blurred or too dark.' } }])
  expect(host.textContent).toContain('boris')
  await press('Approve')
  expect(sent[1].body).toEqual({ decision: 'approve', revision: 'r2' })
  expect(host.textContent).toContain('All photos are checked.')
})

it('names the orders a bulk step could not take', async () => {
  const paid = { ...order, status: 'paid', payment_status: 'paid', photo_status: 'approved' }
  orders = [paid, { ...paid, id: 'o2', student: { id: 'u2', nickname: 'boris' } }]
  series = [{ ...row, counts: { ...counts, unpaid: 0, to_print: 2 } }]
  answers['/issuance/orders/bulk'] = () => Response.json({ results: [{ id: 'o1', ok: true, code: null, message: null }, { id: 'o2', ok: false, code: null, message: 'Invalid fulfillment transition' }] })
  await show()
  await act(async () => host.querySelector<HTMLInputElement>('.bulk-bar input')!.click())
  await press('Mark blank bought (2)')
  expect(sent).toEqual([])
  await press('Confirm', host.querySelector('dialog')!)
  expect(sent[0].body).toEqual({ order_ids: ['o1', 'o2'], status: 'bought' })
  expect(host.textContent).toContain('done 1, not done 1')
  expect(host.querySelector('.bulk-failures')?.textContent).toContain('boris: Invalid fulfillment transition')
})

it('names the orders that keep the printing files from being made', async () => {
  series = [{ ...row, details_deadline: '2020-01-01T00:00:00Z', counts: { ...counts, to_print: 1 } }]
  answers['/issuance/series/s1/print-export'] = () => Response.json({ code: 'print_photo_missing', message: 'x', orders: [{ id: 'abcdef1234', nickname: 'anna' }] }, { status: 409 })
  await show()
  await press('Download for printing')
  expect(host.textContent).toContain('Nothing was downloaded: the stored photo is missing for anna (abcdef12).')
})
