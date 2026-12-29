// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, field, find, host, offline, page, refusal, reply, routes, sent, settle, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { CardSeries } from './series'

setup()

const counts = { needs_refund: 0, photo_review: 0, photo_rejected: 0, unpaid: 0, to_print: 0, printed: 0, handed_over: 0, cancelled: 0 }
const row = { id: 's1', name: 'Autumn', limit: 5, reserved: 1, paid: 0, left: 4, price_tiyin: 6500000, pickup_campuses: ['Tashkent'], details_deadline: '2030-01-01T00:00:00Z', offer_url: 'https://x.example/v1/o.pdf', offer_version: 'v1', audience: 'all_verified', state: 'open', link: 'https://app.example/physical?series=s1', announced_at: null, opened_at: null, closed_at: null, counts }
const order = { id: 'o1', series_id: 's1', application_id: 'a1', status: 'paid', payment_status: 'paid', price_tiyin: 6500000, pickup_campus: 'Tashkent', offer_url: row.offer_url, offer_version: 'v1', created_at: '2026-01-01T00:00:00Z', ready_to_print: false, needs_refund: false, photo_status: 'approved', revision: 'r1', student: { id: 'u1', nickname: 'anna' }, card: { name: 'Anna', surname: 'Testova', nickname: 'anna', campus: 'Tashkent', photo_url: null, document: null } }
const past = '2020-01-01T00:00:00Z'

async function open(changes: object = {}, orders: object[] = [], search = '?series=s1') {
  history.replaceState(null, '', `/admin/cards/series${search}`)
  routes['GET /admin/issuance/series'] = [{ ...row, ...changes }]
  routes['GET /admin/issuance/orders'] = orders
  await show(<CardSeries account="boss" />)
}
const files = () => {
  Object.assign(URL, { createObjectURL: () => 'blob:file', revokeObjectURL: vi.fn() })
  const names: string[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { names.push(this.download) })
  return names
}
const part = (next?: string) => new Response('{}', { headers: next ? { 'X-Next-After': next } : {} })

describe('the list of series', () => {
  it('marks what needs a person and opens one', async () => {
    await open({ counts: { ...counts, photo_review: 2 } }, [], '')
    expect(page()).toContain('4 of 5 left')
    expect(page()).toContain('Check photo: 2')
    expect(host.querySelector('.row-copy a')!.getAttribute('href')).toBe('/admin/cards/series?series=s1')
  })

  it('says there is none and returns from the form for a new one', async () => {
    history.replaceState(null, '', '/admin/cards/series')
    routes['GET /admin/issuance/series'] = []
    routes['GET /admin/card-settings'] = { campuses: [], waves: [], missing: [] }
    await show(<CardSeries account="boss" />)
    expect(page()).toContain('No series yet')
    await click('New series')
    expect(page()).toContain('No campuses configured.')
    await click('All series')
    expect(page()).toContain('No series yet')
  })

  it('says when the linked series does not exist, and goes back', async () => {
    await open({}, [], '?series=other')
    expect(page()).toContain('This series does not exist.')
    await click('All series')
    expect(location.search).toBe('')
  })

  it('offers to retry without a connection', async () => {
    history.replaceState(null, '', '/admin/cards/series')
    routes['GET /admin/issuance/series'] = offline()
    await show(<CardSeries account="boss" />)
    await shows('Failed to fetch')
    routes['GET /admin/issuance/series'] = []
    await click('Try again')
    await shows('No series yet')
  })

  it('creates a series and shows it', async () => {
    routes['GET /admin/card-settings'] = { campuses: [{ name: 'Tashkent', number: 1, code: 'TAS' }], waves: [], missing: [] }
    // The reply to a creation has none of the fields only the list carries.
    const made = Object.fromEntries(Object.entries(row).filter(([name]) => !['link', 'counts', 'opened_at', 'closed_at'].includes(name)))
    routes['POST /admin/issuance/series'] = { ...made, id: 's2', audience: 'submitted' }
    await open({ counts }, [], '?new=1')
    await type('Name', 'Spring')
    await type('Number of cards', '10')
    await type('Orders and changes until', '2030-01-01T10:00')
    expect(field('Tashkent').checked).toBe(true)
    await click(field('Tashkent'))
    await submit(field('Name'))
    expect(page()).toContain('Choose at least one campus.')
    await click(field('Tashkent'))
    await type('Who gets the announcement', 'submitted')
    await submit(field('Name'))
    await click('Check again', dialog())
    expect(writes()).toEqual([])
    await submit(field('Name'))
    await click('Create series', dialog())
    expect(sent('POST')[0].body).toMatchObject({ name: 'Spring', audience: 'submitted', pickup_campuses: ['Tashkent'] })
    await until(() => location.search === '?series=s2')
  })
})

describe('the head of a series', () => {
  it('copies the link, or shows it when the browser refuses', async () => {
    let allowed = true
    const writeText = vi.fn(async () => { if (!allowed) throw new Error('denied') })
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await open({ announced_at: '2026-01-01T00:00:00Z' })
    expect(page()).toContain('Announced ')
    expect(find('Announce in Telegram')).toBeUndefined()
    await click('Copy link')
    expect(page()).toContain('Link copied.')
    allowed = false
    await click('Copy link')
    expect(page()).toContain(row.link)
  })

  it.each([['Close ordering', 'close', 'open'], ['Open without a message', 'open', 'draft']])('%s only after a confirmation', async (name, action, state) => {
    const label = action === 'open' ? 'Open' : name
    routes[`POST /admin/issuance/series/s1/${action}`] = { ...row, state: action === 'open' ? 'open' : 'closed' }
    await open({ state })
    await click(name)
    await click('Cancel', dialog())
    await click(name)
    await click('Close', dialog())
    expect(writes()).toEqual([])
    await click(name)
    await click(label, dialog())
    expect(sent('POST', `/admin/issuance/series/s1/${action}`)).toHaveLength(1)
    expect(sent('GET', '/admin/issuance/series')).toHaveLength(2)
  })

  it('shows why closing was refused, and no actions for a closed series', async () => {
    routes['POST /admin/issuance/series/s1/close'] = refusal(409, 'The series is already closed.')
    await open({ state: 'full' })
    await click('Close ordering')
    await click('Close ordering', dialog())
    await shows('The series is already closed.')
  })

  it('offers only the link for a closed series', async () => {
    await open({ state: 'closed' })
    expect(find('Announce in Telegram')).toBeUndefined()
    expect(find('Close ordering')).toBeUndefined()
    expect(find('Copy link')).toBeTruthy()
  })

  it('does not announce to nobody, and says a draft will open', async () => {
    routes['GET /admin/issuance/series/s1/audience'] = { count: 0 }
    await open({ state: 'draft', audience: 'submitted' })
    await click('Announce in Telegram')
    expect(dialog().textContent).toContain('Students with submitted applications')
    expect(dialog().textContent).toContain('This also opens the series.')
    expect(button('Send to 0').disabled).toBe(true)
    await click('Cancel', dialog())
    await click('Announce in Telegram')
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('keeps the announcement dialog with the reason when sending fails', async () => {
    routes['GET /admin/issuance/series/s1/audience'] = { count: 3 }
    routes['POST /admin/issuance/series/s1/announce'] = offline()
    await open()
    await click('Announce in Telegram')
    await click('Send to 3')
    expect(dialog().textContent).toContain('Failed to fetch')
    expect(sent('GET', '/admin/issuance/series/s1/audience')).toHaveLength(1)
  })
})

describe('the orders of a series', () => {
  it('filters by what is waiting and selects only paid orders', async () => {
    const orders = [order, { ...order, id: 'o2', status: 'reserved', payment_status: 'pending', photo_status: 'pending', student: { id: 'u2', nickname: 'boris' } }]
    await open({ counts: { ...counts, unpaid: 1, to_print: 1 } }, orders)
    const names = () => [...host.querySelectorAll('.order-rows .order-row input')].map(node => node.getAttribute('aria-label'))
    await click(button('Not paid 1'))
    expect(names()).toEqual(['Select boris'])
    expect(host.querySelector('.bulk-bar')).toBeNull()
    await click(button('All 2'))
    expect(names()).toHaveLength(2)
    const all = () => host.querySelector<HTMLInputElement>('.bulk-bar input')!
    await click(all())
    expect(page()).toContain('Selected: 1')
    await click(all())
    expect(page()).toContain('Selected: 0')
    const one = () => host.querySelector<HTMLInputElement>('[aria-label="Select anna"]')!
    await click(one())
    expect(page()).toContain('Selected: 1')
    await click(one())
    expect(page()).toContain('Selected: 0')
  })

  it('keeps an emptied filter and says nothing is there', async () => {
    routes['POST /admin/issuance/orders/bulk'] = { results: [{ id: 'o1', ok: true }] }
    await open({ counts: { ...counts, to_print: 1 } }, [order])
    await click(button('To print 1'))
    routes['GET /admin/issuance/series'] = [{ ...row, counts }]
    routes['GET /admin/issuance/orders'] = [{ ...order, status: 'bought' }, { ...order, id: 'o2', status: 'cancelled' }].slice(1)
    await click(host.querySelector<HTMLElement>('.bulk-bar input')!)
    await click('Mark blank bought (1)')
    await click('Confirm', dialog())
    await shows('No orders here.')
    expect(button('To print 0').getAttribute('aria-pressed')).toBe('true')
  })

  it.each([
    [{ status: 'bought', ready_to_print: false }, 'The selected orders are waiting for something else first.'],
    [{ status: 'bought', ready_to_print: true }, 'Mark printed (1)'],
    [{ status: 'printed' }, 'Mark handed over (1)'],
  ])('offers the next step for %o', async (changes, text) => {
    await open({ details_deadline: past, counts: { ...counts, to_print: 1 } }, [{ ...order, ...changes }])
    await click(host.querySelector<HTMLElement>('.bulk-bar input')!)
    expect(host.querySelector('.bulk-bar')!.textContent).toContain(text)
  })

  it.each([
    [{ status: 'bought', ready_to_print: true }, 'Mark printed (1)', 'The students get a message that the card can be picked up.'],
    [{ status: 'printed' }, 'Mark handed over (1)', 'This does not activate the cards.'],
  ])('explains the step for %o and reports a lost connection', async (changes, name, warning) => {
    routes['POST /admin/issuance/orders/bulk'] = offline()
    await open({ details_deadline: past, counts: { ...counts, to_print: 1 } }, [{ ...order, ...changes }])
    await click(host.querySelector<HTMLElement>('.bulk-bar input')!)
    await click(name)
    expect(dialog().textContent).toContain(warning)
    await click('Cancel', dialog())
    await click(name)
    await click('Close', dialog())
    expect(writes()).toEqual([])
    await click(name)
    await click('Confirm', dialog())
    expect(page()).toContain('Failed to fetch')
    expect(page()).toContain('done 0')
    expect(page()).toContain('Selected: 0')
  })

  it('names an order it does not know and a failure without a reason', async () => {
    routes['POST /admin/issuance/orders/bulk'] = { results: [{ id: 'gone', ok: false, message: null }, { id: 'o1', ok: true }] }
    await open({ counts: { ...counts, to_print: 1 } }, [order])
    await click(host.querySelector<HTMLElement>('.bulk-bar input')!)
    await click('Mark blank bought (1)')
    await click('Confirm', dialog())
    expect(host.querySelector('.bulk-failures')!.textContent).toBe('gone: Request failed. Please try again.')
  })

  it('has no orders yet, and points at activation after a handover', async () => {
    await open({ counts: { ...counts, handed_over: 1 } })
    expect(page()).toContain('No orders yet')
    expect(page()).toContain('Activation is a separate step')
  })

  it('leaves the photo check back to the orders', async () => {
    await open({ counts: { ...counts, photo_review: 1 } }, [{ ...order, photo_status: 'pending' }])
    await click('Check photos (1)')
    await click('Back to orders')
    expect(find('Check photos (1)')).toBeTruthy()
  })
})

describe('printing files', () => {
  const ready = () => open({ details_deadline: past, counts: { ...counts, to_print: 1 } }, [order])
  const exportPath = 'POST /admin/issuance/series/s1/print-export'

  it('waits for the deadline', async () => {
    await open({ counts: { ...counts, to_print: 1 } }, [order])
    expect(button('Download for printing').disabled).toBe(true)
    expect(page()).toContain('Printing files are ready after')
  })

  it('downloads every part', async () => {
    const names = files()
    routes[exportPath] = call => part(call.query.get('after') ? undefined : 'next one')
    await ready()
    await click('Download for printing')
    await shows('Files downloaded: 2')
    expect(names).toEqual(['cards-s1-1.zip', 'cards-s1-2.zip'])
    expect(sent('POST', '/admin/issuance/series/s1/print-export')[1].query.get('after')).toBe('next one')
    await settle(1100)
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2)
  })

  it('says the set is incomplete when a later part is refused', async () => {
    files()
    routes[exportPath] = call => call.query.get('after') ? reply(409, { code: 'student_number_missing', message: 'x', orders: [{ id: 'abcdef1234', nickname: 'anna' }] }) : part('2')
    await ready()
    await click('Download for printing')
    await shows('no personal number for anna (abcdef12)')
    expect(page()).toContain('Files downloaded: 1')
  })

  it.each([
    [refusal(409, 'The printing files are not ready', 'student_number_missing'), 'The printing files are not ready'],
    [refusal(500, 'Server is busy'), 'Server is busy'],
    [offline(), 'Failed to fetch'],
  ])('passes on other refusals', async (answer, text) => {
    routes[exportPath] = answer
    await ready()
    await click('Download for printing')
    await shows(text)
    expect(page()).not.toContain('Files downloaded')
  })
})

describe('the encrypted key backup', () => {
  const backup = (cursor: string | null) => ({ algorithm: 'RSA-OAEP-256+A256GCM', encrypted_key: 'k', nonce: 'n', ciphertext: 'c', cursor })
  const key = () => host.querySelector<HTMLTextAreaElement>('textarea[name=public_key_pem]')!

  it('downloads page after page, then starts over', async () => {
    const names = files()
    routes['POST /admin/issuance/keys/backup'] = call => backup((call.body as { cursor: string | null }).cursor ? null : '0123456789abcdef01234567')
    await open({}, [], '')
    await type(key(), 'P'.repeat(80))
    await submit(key())
    expect(find('Download encrypted page 2')).toBeTruthy()
    await submit(key())
    expect(page()).toContain('All encrypted pages downloaded.')
    expect(names).toEqual(['21id-encrypted-key-backup-page-1.json', '21id-encrypted-key-backup-page-2.json'])
    expect(sent('POST').map(call => (call.body as { cursor: unknown }).cursor)).toEqual([null, '0123456789abcdef01234567'])
    await click('Start a new backup')
    expect(find('Download encrypted backup · page 1')).toBeTruthy()
  })

  it('says why a page was refused', async () => {
    routes['POST /admin/issuance/keys/backup'] = refusal(422, 'This is not a public key')
    await open({}, [], '')
    await type(key(), 'P'.repeat(80))
    await submit(key())
    await shows('This is not a public key')
  })
})
