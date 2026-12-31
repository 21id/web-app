import { describe, expect, it } from 'vitest'
import { cropArea, currentOrder, inBatches, inGroup, linkedSeries, nextStep, outputSize, paymentLabel, price, refusedBlock, secureLink, termsProblems } from './card-orders'
import type { CardOrder, SeriesTerms } from './card-orders'

const id = '11111111-1111-4111-8111-11111111111a'

describe('series link', () => {
  it('reads one valid id and says when the link is broken', () => {
    expect(linkedSeries(`?series=${id.toUpperCase()}`)).toEqual({ id })
    expect(linkedSeries('?tab=physical')).toEqual({})
    for (const search of ['?series=', '?series=abc', `?series=${id}&series=${id}`]) expect(linkedSeries(search)).toEqual({ broken: true })
  })
})

describe('payment addresses', () => {
  it('opens only HTTPS pages, and receipts only at the provider', () => {
    expect(secureLink('https://pay.example/x')).toBe('https://pay.example/x')
    for (const link of [null, 'http://pay.example/x', 'javascript:alert(1)', 'https://a@pay.example/']) expect(secureLink(link)).toBeUndefined()
    expect(secureLink('https://pay.example/x', true)).toBeUndefined()
    expect(secureLink('https://checkout.multicard.uz/check/1', true)).toBeTruthy()
  })

  it('writes the price in the chosen language', () => {
    expect(price(6500000, 'en')).toBe('65,000 UZS')
    expect(price(6500050, 'ru').replace(/\s/g, ' ')).toBe('65 000,5 UZS')
  })
})

describe('3:4 crop', () => {
  it('takes the largest 3:4 part and moves inside the picture', () => {
    expect(cropArea({ width: 1600, height: 1200 }, .75, 1, 50, 50)).toEqual({ width: 900, height: 1200, x: 350, y: 0 })
    expect(cropArea({ width: 900, height: 1600 }, .75, 2, 100, 0)).toEqual({ width: 450, height: 600, x: 450, y: 0 })
  })

  it('never enlarges: a small or zoomed photo stays small', () => {
    expect(outputSize(cropArea({ width: 640, height: 480 }, .75, 1, 50, 50), .75, 1600)).toEqual({ width: 360, height: 480 })
    expect(outputSize(cropArea({ width: 3000, height: 4000 }, .75, 1, 50, 50), .75, 1600)).toEqual({ width: 1200, height: 1600 })
    expect(outputSize(cropArea({ width: 600, height: 800 }, .75, 1, 50, 50), .75, 1600)).toEqual({ width: 600, height: 800 })
  })
})

describe('orders of a student', () => {
  const order = (status: string) => ({ id: status, status }) as CardOrder
  it('prefers the open order, then the card already handed over, never a cancelled one', () => {
    expect(currentOrder([order('cancelled'), order('delivered'), order('paid')])?.id).toBe('paid')
    expect(currentOrder([order('cancelled'), order('delivered')])?.id).toBe('delivered')
    expect(currentOrder([order('cancelled')])).toBeUndefined()
  })

  it('puts a refusal beside the part that caused it', () => {
    expect(refusedBlock('photo_too_small')).toBe('photo')
    expect(refusedBlock('offer_changed')).toBe('offer')
    expect(refusedBlock('order_limit')).toBeUndefined()
    expect(refusedBlock('toString')).toBeUndefined()
  })

  it('does not show a cancelled order as payable', () => {
    const t = (text: string) => text
    expect(paymentLabel(t, { status: 'cancelled', payment_status: 'pending' })).toBe('Unpaid')
    expect(paymentLabel(t, { status: 'cancelled', payment_status: 'pending', needs_refund: true })).toBe('Paid after cancellation, refund needed')
  })
})

describe('orders of a series', () => {
  const order = { status: 'paid', photo_status: 'pending', needs_refund: false, ready_to_print: false } as const
  it('groups orders as the server counts them', () => {
    expect(inGroup(order, 'photo_review')).toBe(true)
    expect(inGroup({ ...order, photo_status: null }, 'to_print')).toBe(true)
    expect(inGroup({ ...order, status: 'cancelled', needs_refund: true }, 'needs_refund')).toBe(true)
    expect(inGroup({ ...order, status: 'cancelled', needs_refund: true }, 'cancelled')).toBe(true)
    expect(inGroup({ ...order, status: 'delivered' }, 'handed_over')).toBe(true)
  })

  it('offers printing only for an approved photo, a prepared chip and a passed deadline', () => {
    const bought = { status: 'bought', photo_status: 'approved', ready_to_print: true } as const
    expect(nextStep(bought, true)).toBe('printed')
    expect(nextStep(bought, false)).toBeUndefined()
    expect(nextStep({ ...bought, ready_to_print: false }, true)).toBeUndefined()
    expect(nextStep({ ...bought, photo_status: 'rejected' }, true)).toBeUndefined()
    expect(nextStep({ ...bought, status: 'printed' }, false)).toBe('delivered')
  })

  it('sends at most a hundred orders at a time', () => {
    expect(inBatches(Array.from({ length: 201 }, (_, index) => index)).map(batch => batch.length)).toEqual([100, 100, 1])
    expect(inBatches([])).toEqual([])
  })
})

describe('terms of a new series', () => {
  const terms: SeriesTerms = { name: 'Spring', limit: '50', price: '65000', pickup_campuses: ['Tashkent'], deadline: '2030-01-01T10:00', audience: 'all_verified', offer_url: 'https://21id.uz/offers/v1/offer.pdf', offer_version: 'v1' }
  const fields = (change: Partial<SeriesTerms>) => termsProblems({ ...terms, ...change }, Date.parse('2026-01-01')).map(problem => problem.field)

  it('accepts complete terms', () => expect(fields({})).toEqual([]))

  it.each(['', 'http://21id.uz/v1/offer.pdf', 'https://21id.uz/offer.pdf', 'https://21id.uz/v1/offer#a', 'https://a@21id.uz/v1/x'])('refuses a series without a valid offer (%s)', offer_url => {
    expect(fields({ offer_url })).toEqual(['offer_url'])
  })

  it('names every wrong field', () => {
    expect(fields({ name: ' ', limit: '0', price: '1.234', pickup_campuses: [], deadline: '2020-01-01T10:00' })).toEqual(['name', 'limit', 'price', 'pickup_campuses', 'deadline'])
  })
})
