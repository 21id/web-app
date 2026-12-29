// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { click, dialog, page, routes, sent, setup, show, shows, until, find, writes } from '../../../test/harness'
import { CardRegistry } from './cards'

setup()

const card = {
  id: 'c1', application_id: 'c1', user_id: 'u1', nickname: 'anna', name: 'Anna', surname: 'Testova', campus: 'Tashkent',
  document: 'DTAS 000001', status: 'delivered', payment_status: 'paid', card_status: 'production', order_id: 'o1', actions: ['issue'], revision: 'r1',
}
const detail = { ...card, photo_url: '', card_type: '21ID Original', technology: 'MIFARE Ultralight C', uid: '04A1B2C3D4E5F7', provisioned: true, review_reason: '', history: [] }

async function open({ provisioned = true, ...changes }: { provisioned?: boolean; [field: string]: unknown } = {}) {
  routes['GET /admin/card-registry'] = { kind: 'applications', offset: 0, limit: 25, total: 1, rows: [{ ...card, ...changes }] }
  routes['GET /admin/card-registry/c1'] = { ...detail, ...changes, provisioned }
  await show(<CardRegistry account="boss" />)
  await until(() => find('Review details'))
  await click('Review details')
  await shows('04A1B2C3D4E5F7')
}

describe('a card in the registry', () => {
  it('asks in the page before issuing, so no suppressed browser prompt can swallow the click', async () => {
    routes['POST /physical/c1'] = null
    await open()
    await click('issue')
    expect(writes()).toHaveLength(0)
    await click('issue', dialog())
    expect(sent('POST', '/physical/c1')[0].body).toEqual({ action: 'issue' })
    expect(window.confirm).not.toHaveBeenCalled()
  })

  it('does not say "Paid" twice for a paid order', async () => {
    await open({ status: 'paid', actions: [] })
    expect([...document.querySelectorAll('.manage-line .chip')].map(chip => chip.textContent)).toEqual(['Paid'])
  })

  it('shows how far the card itself is, apart from its order', async () => {
    await open({ card_status: 'issued', actions: ['activate'] })
    expect(page()).toContain('Card: Issued')
  })

  it.each([
    [{ status: 'reserved', card_status: 'approved', actions: [] }, 'The order is not paid yet.'],
    [{ status: 'printed', actions: [] }, 'The paid order is not finished.'],
    [{ status: 'submitted', order_id: null, card_status: 'approved', actions: ['revoke'] }, 'Waiting for the student to order a card in a series.'],
    [{ actions: ['revoke'], provisioned: false }, 'The chip of this card has no key, so it cannot be issued.'],
  ])('says what is missing when the next step is not offered', async (changes, reason) => {
    await open(changes)
    expect(page()).toContain(reason)
  })
})
