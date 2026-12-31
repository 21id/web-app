// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, find, fire, host, offline, page, refusal, reply, routes, sent, setup, show, shows } from '../../test/harness'
import { choose, fakeCanvas, fakeImages } from '../../test/media'
import type { Student } from '../api'
import type { CardOrder, PublicSeries } from '../card-orders'
import { PhysicalCard } from './card-order'

setup()
vi.mock('./card-preview', () => ({ PrintPreview: ({ number }: { number?: string }) => <p>Preview {number}</p> }))

const id = '11111111-1111-4111-8111-111111111111'
const series: PublicSeries = { id, name: 'Spring', price_tiyin: 6500000, pickup_campuses: ['Tashkent'], details_deadline: '2030-01-01T10:00:00Z', offer_url: 'https://x.example/v1/offer.pdf', offer_version: 'v1', state: 'open', left: 3 }
const listed = { ...series, limit: 5, reserved: 2, paid: 0 }
const draft = { name: 'Anna', surname: 'Testova', nickname: 'anna', campus: 'Tashkent', student_id: '01 001 001', photo_url: '/a.jpg', version: 'd1', missing: [] as string[], photo_rules: { min_width: 600, min_height: 800, ratio: '3:4', max_bytes: 5242880, formats: ['image/jpeg'] } }
const order: CardOrder & { created_at: string } = {
  id: 'o1', series_id: id, series_name: 'Spring', application_id: 'a1', status: 'reserved', payment_status: 'pending', price_tiyin: 6500000, pickup_campus: 'Tashkent', offer_url: series.offer_url, offer_version: 'v1', created_at: '2026-01-01T10:00:00Z',
  checkout_url: null, payment_view_url: null, can_cancel: true, expires_at: null, needs_refund: false, details_deadline: series.details_deadline, photo_status: 'pending', photo_reason: null, can_change_details: false, card: null, timeline: [],
}
const student = { id: 'me', nickname: 'anna', card: null } as unknown as Student

function serve(orders: object[] = []) {
  routes[`GET /issuance/series/${id}`] = series
  routes['GET /issuance/series'] = [listed]
  routes['GET /issuance/card'] = draft
  routes['GET /issuance/orders'] = orders
  routes['GET /physical'] = { rows: [] }
  routes['POST /issuance/orders/o1/refresh'] = orders[0] ?? order
}
async function open(search = `?series=${id}`) {
  history.replaceState(null, '', `/card${search}`)
  await show(<PhysicalCard student={student} />)
}
const boxes = () => [...host.querySelectorAll<HTMLInputElement>('input[type=checkbox]')]
const submit = () => click(host.querySelector<HTMLElement>('.order-submit')!)
async function fill() {
  for (const box of boxes()) await click(box)
}
const blocked = (block: string) => host.querySelector(`[data-block=${block}] [role=alert]`)?.textContent

describe('the order form', () => {
  it('names each thing that is still missing, in turn', async () => {
    serve()
    routes['GET /issuance/card'] = { ...draft, missing: ['name'], student_id: null }
    await open()
    expect(boxes()).toHaveLength(1)
    await submit()
    expect(blocked('details')).toContain('Add your name in the profile first.')
  })

  it('wants the print confirmation and then the offer', async () => {
    serve()
    await open()
    await submit()
    expect(blocked('details')).toContain('Check the card and confirm')
    await click(boxes()[0])
    expect(blocked('details')).toBeUndefined()
    await submit()
    expect(blocked('offer')).toContain('Read the public offer')
    expect(sent('POST', '/issuance/orders')).toEqual([])
  })

  it('shows the new offer and asks for it again when it changed', async () => {
    serve()
    await open()
    await fill()
    routes['POST /issuance/orders'] = () => { routes[`GET /issuance/series/${id}`] = { ...series, offer_version: 'v2' }; return refusal(409, 'x', 'offer_changed')() }
    await submit()
    expect(blocked('offer')).toBeTruthy()
    expect(page()).toContain('version v2')
    expect(boxes().map(box => box.checked)).toEqual([true, false])
  })

  it.each([
    ['order_exists', 409],
    ['card_exists', 409],
    ['payment_unavailable', 503],
  ])('shows the order that exists after %s', async (code, status) => {
    serve()
    await open()
    await fill()
    routes['POST /issuance/orders'] = () => { serve([order]); return refusal(status, 'x', code)() }
    await submit()
    await shows('Cancel order')
  })

  it('stays when the existing order cannot be loaded', async () => {
    serve()
    await open()
    await fill()
    routes['POST /issuance/orders'] = () => { routes['GET /issuance/orders'] = offline(); return refusal(409, 'x', 'order_exists')() }
    await submit()
    expect(find('Cancel order')).toBeUndefined()
    routes['POST /issuance/orders'] = refusal(503, 'The provider did not answer')
    await submit()
    expect(page()).toContain('The provider did not answer')
  })

  it('reads the wait of a daily limit sent as a detail, and falls back without one', async () => {
    serve()
    await open()
    await fill()
    routes['POST /issuance/orders'] = () => reply(429, { detail: { code: 'order_limit', retry_after: 3600 } })
    await submit()
    expect(page()).toContain('You started 5 orders in the last 24 hours.')
    routes['POST /issuance/orders'] = refusal(429, 'Too many orders', 'order_limit')
    await submit()
    expect(page()).not.toContain('You started 5 orders')
  })

  it('goes to the payment page only over HTTPS, after showing the order', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', Object.assign(new URL(`http://localhost/card?series=${id}`), { assign }))
    serve()
    await show(<PhysicalCard student={student} />)
    await fill()
    routes['POST /issuance/orders'] = () => { serve([order]); return { ...order, checkout_url: 'https://pay.example/o1' } }
    await submit()
    expect(assign).toHaveBeenCalledWith('https://pay.example/o1')
  })

  it('says why the draft cannot be loaded', async () => {
    serve()
    routes['GET /issuance/card'] = offline()
    await open()
    expect(host.querySelector('.order-form')).toBeNull()
    expect(page()).toContain('Failed to fetch')
  })

  it('uses a new photo and asks to check the card again', async () => {
    fakeCanvas()
    fakeImages(900, 1200)
    serve()
    routes['GET /issuance/card'] = { ...draft, photo_url: null, missing: ['photo'] }
    routes['PUT /issuance/photo'] = draft
    await open()
    await click('Add photo')
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
    await click('Add photo')
    const input = dialog().querySelector<HTMLInputElement>('input[type=file]')!
    await fire(input, choose(input, new File(['x'], 'me.jpg', { type: 'image/jpeg' })))
    await click('Save photo')
    expect(document.querySelector('dialog')).toBeNull()
    expect(find('Change photo')).toBeTruthy()
    expect(boxes().map(box => box.checked)).toEqual([false, false])
  })
})

describe('what stands in place of the form', () => {
  it('lists the open series without a link, or says ordering is closed', async () => {
    serve()
    await open('')
    expect(page()).toContain('Places left: 3')
    routes['GET /issuance/series'] = []
    await fire(window, new Event('focus'))
    await shows('Ordering is not open now')
  })

  it('offers another series beside a closed one', async () => {
    serve()
    routes[`GET /issuance/series/${id}`] = { ...series, state: 'closed' }
    routes['GET /issuance/series'] = [{ ...listed, id: 'other', name: 'Summer' }]
    await open()
    expect(page()).toContain('Ordering is closed')
    expect(page()).toContain('Summer')
  })

  it('retries the linked series', async () => {
    serve()
    routes[`GET /issuance/series/${id}`] = offline()
    await open()
    await shows('Failed to fetch')
    routes[`GET /issuance/series/${id}`] = series
    await click('Try again')
    await shows('Order and pay')
  })

  it('retries the whole page, and does not load in a hidden tab', async () => {
    serve()
    routes['GET /issuance/orders'] = offline()
    await open()
    expect(page()).toContain('Failed to fetch')
    await click('Try again')
    expect(page()).toContain('Failed to fetch')
    routes['GET /issuance/orders'] = []
    await click('Try again')
    await shows('Order and pay')
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    const before = sent('GET', '/issuance/orders').length
    await fire(document, new Event('visibilitychange'))
    expect(sent('GET', '/issuance/orders')).toHaveLength(before)
  })

  it('shows a card the student already has', async () => {
    serve()
    routes['GET /physical'] = { rows: [{ id: 'a1', status: 'active', payment_status: 'paid', document: 'DTAS 000007' }] }
    await open()
    expect(page()).toContain('You already have a physical card')
    expect(page()).toContain('DTAS 000007')
    expect(find('Order and pay')).toBeUndefined()
  })

  it('keeps a handed-over order in the history until the card is known', async () => {
    serve([{ ...order, status: 'delivered', can_cancel: false }])
    await open()
    expect(host.querySelector('.past-orders summary')!.textContent).toContain('(1)')
    expect(button('Order and pay 65,000 UZS')).toBeTruthy()
    routes['GET /physical'] = { rows: [{ id: 'a1', status: 'active', payment_status: 'paid' }] }
    await fire(window, new Event('focus'))
    await shows('The card is active.')
  })

  it('says only one order can be open', async () => {
    serve([{ ...order, series_id: 'another' }])
    await open()
    expect(page()).toContain('You already have an open order.')
  })
})

describe('an open order', () => {
  it('keeps the last known state when the payment cannot be checked', async () => {
    serve([order])
    routes['POST /issuance/orders/o1/refresh'] = refusal(502, 'The provider did not answer')
    await open()
    expect(page()).toContain('The provider did not answer')
    expect(find('Cancel order')).toBeTruthy()
  })

  it('shows the paid order when the payment arrived before a cancellation', async () => {
    serve([order])
    await open()
    routes['POST /issuance/orders/o1/cancel'] = () => { serve([{ ...order, status: 'paid', payment_status: 'paid', can_cancel: false }]); return refusal(409, 'The order is already paid.', 'order_already_paid')() }
    await click('Cancel order')
    await click('Keep order', dialog())
    expect(sent('POST', '/issuance/orders/o1/cancel')).toEqual([])
    await click('Cancel order')
    await click('Cancel order', dialog())
    await shows('Payment: Paid')
    expect(find('Cancel order')).toBeUndefined()
  })

  it('reports a failed payment check', async () => {
    serve([order])
    await open()
    routes['POST /issuance/orders/o1/refresh'] = offline()
    await click('Check payment')
    expect(page()).toContain('Failed to fetch')
  })

  it('saves a new photo for the order', async () => {
    fakeCanvas()
    fakeImages(900, 1200)
    serve([{ ...order, status: 'paid', can_cancel: false, can_change_details: true }])
    routes['PUT /issuance/photo'] = draft
    routes['PATCH /physical/a1'] = null
    await open()
    await click('Change photo')
    const input = dialog().querySelector<HTMLInputElement>('input[type=file]')!
    await fire(input, choose(input, new File(['x'], 'me.jpg', { type: 'image/jpeg' })))
    await click('Save photo')
    expect(sent('PATCH', '/physical/a1')[0].body).toEqual({ approve: true, version: 'd1', card_type: '21ID Original' })
    expect(document.querySelector('dialog')).toBeNull()
  })
})
