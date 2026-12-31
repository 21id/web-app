// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, field, find, fire, page, refusal, routes, sent, setup, show, shows, submit, type } from '../../../test/harness'
import type { AdminOrder } from '../../card-orders'
import { SeriesOrder } from './series-order'

setup()

const order = (extra: Partial<AdminOrder> = {}) => ({
  id: 'o1', application_id: 'a1', status: 'bought', payment_status: 'paid', pickup_campus: 'Tashkent', ready_to_print: false, needs_refund: false,
  photo_status: 'approved', revision: 'r1', uid: null, receipt_url: null, student: { id: 'u1', nickname: 'anna' }, card: null, ...extra,
}) as AdminOrder
const saved = { id: 'o1', series_id: 's1', application_id: 'a1', status: 'bought', payment_status: 'paid', price_tiyin: 100, pickup_campus: 'Tashkent', offer_url: 'https://x.example/o.pdf', offer_version: 'v1', created_at: '2026-01-01T00:00:00Z' }
const chipKey = 'AAAAAAAAAAAAAAAAAAAAAA=='
const done = vi.fn()
const select = vi.fn()
const row = (extra: Partial<AdminOrder> = {}, deadlinePassed = false) =>
  show(<ul><SeriesOrder order={order(extra)} account="admin" selected={false} select={select} deadlinePassed={deadlinePassed} done={done} /></ul>)
const box = () => document.querySelector<HTMLInputElement>('.order-row input[type=checkbox]')!

describe('one order of a card series', () => {
  it.each([
    [{ photo_status: 'pending' }, false, 'Waiting: photo check'],
    [{ photo_status: 'rejected' }, false, 'Waiting: new photo from the student'],
    [{ ready_to_print: true }, false, 'Waiting: end of ordering'],
    [{}, false, 'Waiting: chip UID'],
    [{ status: 'paid', photo_status: 'pending' }, false, 'Photo not checked'],
    [{ status: 'paid', photo_status: 'rejected' }, false, 'Photo rejected'],
  ] as const)('says why it waits: %o', async (extra, passed, text) => {
    await row(extra, passed)
    expect(page()).toContain(text)
  })

  it('shows the person on the card and lets a paid order be selected', async () => {
    await row({ card: { name: 'Anna', surname: 'Testova', photo_url: 'https://s3.example/a.jpg', document: 'DTAS 1' } as AdminOrder['card'], receipt_url: 'https://checkout.multicard.uz/r/1' })
    expect(document.querySelector('.row-copy strong')!.textContent).toBe('Anna Testova')
    expect(document.querySelector('.order-thumb img')!.getAttribute('src')).toBe('https://s3.example/a.jpg')
    expect(find('Payment receipt')?.getAttribute('href')).toBe('https://checkout.multicard.uz/r/1')
    await click(box())
    expect(select).toHaveBeenCalledWith(true)
  })

  it('flags money that arrived after cancellation and hides actions on a plain cancelled order', async () => {
    await row({ status: 'cancelled', needs_refund: true })
    expect(page()).toContain('The money arrived after the cancellation.')
    expect(box().disabled).toBe(true)
    expect(document.querySelector('details')).toBeNull()
  })

  it('points a delivered card to the registry', async () => {
    await row({ status: 'delivered', uid: '04abcdefabcdef' })
    expect(find('Activate in the registry')?.getAttribute('href')).toBe('/admin/cards/registry?kind=physical&q=anna')
    expect(page()).toContain('04abcdefabcdef')
    expect(find('Cancel order')).toBeUndefined()
  })

  it('prepares a chip and reports a refused one', async () => {
    routes['POST /admin/issuance/orders/o1/prepare'] = refusal(409, 'This chip is already used')
    await row({ ready_to_print: true, uid: '04aaaaaaaaaaaa' })
    expect(field('uid').value).toBe('04aaaaaaaaaaaa')
    expect(button('Chip is ready')).toBeTruthy()
    await submit(field('uid'))
    await shows('This chip is already used')
    expect(done).not.toHaveBeenCalled()
    routes['POST /admin/issuance/orders/o1/prepare'] = saved
    await type('uid', '04bbbbbbbbbbbb')
    await submit(field('uid'))
    expect(sent('POST')[1].body).toEqual({ uid: '04bbbbbbbbbbbb' })
    expect(done).toHaveBeenCalled()
  })

  it('hides a revealed key by hand, after 20 seconds and with the tab', async () => {
    routes['POST /admin/issuance/keys/a1/reveal'] = { key: chipKey }
    await row()
    await click('Reveal key · 20 seconds')
    await shows(chipKey)
    await click('Hide now')
    expect(page()).not.toContain(chipKey)
    await click('Reveal key · 20 seconds')
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
    await fire(document, new Event('visibilitychange'))
    expect(page()).toContain(chipKey)
    hidden.mockReturnValue(true)
    await fire(document, new Event('visibilitychange'))
    expect(page()).not.toContain(chipKey)
    vi.useFakeTimers()
    await act(async () => { button('Reveal key · 20 seconds').click(); await vi.advanceTimersByTimeAsync(10) })
    expect(page()).toContain(chipKey)
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000) })
    expect(page()).not.toContain(chipKey)
    vi.useRealTimers()
  })

  it('refreshes an order that turned out to be paid when cancelling it', async () => {
    routes['POST /admin/card-orders/o1/cancel'] = refusal(409, 'x', 'order_already_paid')
    await row({ status: 'reserved', payment_status: 'pending' })
    await click('Cancel order')
    await type('reason', 'student asked', dialog())
    await submit(field('reason'))
    expect(done).toHaveBeenCalledOnce()
    expect(document.querySelector('[role=alert]')?.textContent).toBeTruthy()
    routes['POST /admin/card-orders/o1/cancel'] = refusal(500, 'Server broke')
    await click('Cancel order')
    await type('reason', 'student asked', dialog())
    await submit(field('reason'))
    await shows('Server broke')
    expect(done).toHaveBeenCalledOnce()
  })

  it('names a student once when the order has no card to take the name from', async () => {
    await row({ status: 'cancelled', card: null })
    expect(document.querySelector('.row-copy')!.textContent!.match(/anna/g)).toHaveLength(1)
  })

  it('recovers an ambiguous payment only after a second confirmation', async () => {
    routes['POST /admin/issuance/orders/o1/reconcile'] = saved
    await row({ status: 'reserved', payment_status: 'creating' })
    await type('payment_uuid', '11111111-1111-4111-8111-111111111111')
    await type('merchant_match_reference', ' statement 7 ')
    await click(field('merchant_match_confirmed'))
    await submit(field('payment_uuid'))
    await click('Cancel', dialog())
    expect(sent('POST')).toHaveLength(0)
    await submit(field('payment_uuid'))
    await click('Confirm', dialog())
    expect(sent('POST')[0].body).toEqual({ payment_uuid: '11111111-1111-4111-8111-111111111111', merchant_match_reference: 'statement 7', merchant_match_confirmed: true })
    expect(done).toHaveBeenCalled()
  })
})
