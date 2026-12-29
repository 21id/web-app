// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { page, setup, show, find } from '../../test/harness'
import type { Student } from '../api'
import type { CardOrder, TimelineStep } from '../card-orders'
import { OrderStatus } from './card-order-status'

setup()

const student = { id: 'me', nickname: 'neo' } as Student
const step = (name: TimelineStep['step'], state: TimelineStep['state'], at: string | null = null) => ({ step: name, state, at }) as TimelineStep
const order = (extra: Partial<CardOrder> = {}) => ({
  id: 'o1', application_id: 'a1', series_id: 's1', status: 'bought', payment_status: 'paid', price_tiyin: 5_000_000, pickup_campus: 'Tashkent',
  offer_url: 'https://x.example/o.pdf', offer_version: 'v1', can_cancel: false, can_change_details: false, needs_refund: false, timeline: [], ...extra,
}) as unknown as CardOrder
const status = (extra: Partial<CardOrder>, active = false) =>
  show(<OrderStatus order={order(extra)} student={student} active={active} busy={false} run={vi.fn()} changePhoto={vi.fn()} />)

describe('the steps of a card order', () => {
  it.each([
    [step('photo', 'problem'), {}, 'Not accepted: No reason given.'],
    [step('photo', 'problem'), { photo_reason: 'Face hidden' }, 'Not accepted: Face hidden'],
    [step('photo', 'current'), {}, 'We are checking your photo.'],
    [step('printed', 'current'), { details_deadline: '2099-01-01T00:00:00Z' }, 'Printing starts after'],
    [step('printed', 'current'), { details_deadline: '2000-01-01T00:00:00Z' }, 'Your card is being printed.'],
    [step('printed', 'current'), {}, 'Your card is being printed.'],
    [step('handed_over', 'current'), {}, 'Pick it up at Tashkent'],
  ] as const)('explains where it stands: %o', async (row, extra, text) => {
    await status({ timeline: [row], ...extra })
    expect(document.querySelector('.timeline')!.textContent).toContain(text)
  })

  it('has no note for a step that is still to come', async () => {
    await status({ timeline: [step('handed_over', 'todo'), step('ordered', 'current')] })
    expect(document.querySelectorAll('.timeline small')).toHaveLength(0)
  })

  it.each([[false, 'An administrator activates it separately'], [true, 'The card is active.']])('tells whether the delivered card works: %s', async (active, text) => {
    await status({ status: 'delivered', series_name: 'Spring', payment_view_url: 'https://checkout.multicard.uz/r/1' }, active)
    expect(page()).toContain(text)
    expect(page()).toContain('Spring')
    expect(find('Receipt')?.getAttribute('href')).toBe('https://checkout.multicard.uz/r/1')
  })
})
