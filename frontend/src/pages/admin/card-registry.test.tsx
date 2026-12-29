// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { click, dialog, field, find, host, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { CardRegistry, CardReview, CardSetup } from './cards'

setup()

const row = { id: 'c1', application_id: 'c1', user_id: 'u1', nickname: 'anna', name: 'Anna', surname: 'Testova', campus: 'Tashkent', document: 'DTAS 000001', status: 'submitted', payment_status: 'pending', legacy: false, card_status: 'submitted', order_id: null, actions: ['approve', 'reject'], revision: 'r1' }
const detail = { ...row, photo_url: '/print.jpg', card_type: '21ID Original', technology: 'MIFARE Ultralight C', uid: null, provisioned: false, review_reason: '', history: [] }
const list = (rows: object[], total = rows.length, offset = 0) => ({ kind: 'applications', offset, limit: 25, total, rows })
const detailPath = 'GET /admin/card-registry/c1'

async function open(changes: object = {}) {
  routes['GET /admin/card-registry'] = list([{ ...row, ...changes }])
  routes[detailPath] = { ...detail, ...changes }
  await show(<CardRegistry account="boss" />)
  await click('Review details')
  await shows('MIFARE')
}
const act = () => sent('POST', '/physical/c1').map(call => call.body)

describe('deciding on a card', () => {
  it('sends the revision with an approval, only after the confirmation', async () => {
    routes['POST /physical/c1'] = null
    await open()
    await click('approve')
    expect(dialog().textContent).toContain('Approve card for anna?')
    await click('Cancel', dialog())
    await click('approve')
    await click('Close', dialog())
    expect(writes()).toEqual([])
    await click('approve')
    await click('approve', dialog())
    expect(act()).toEqual([{ action: 'approve', revision: 'r1' }])
  })

  it('records why a card is rejected', async () => {
    routes['POST /physical/c1'] = null
    await open()
    await click('reject')
    await type('Reason', 'ab', dialog())
    await submit(dialog().querySelector('textarea')!)
    expect(writes()).toEqual([])
    await click('Close', dialog())
    await click('reject')
    await type('Reason', 'Blurred photo', dialog())
    await submit(dialog().querySelector('textarea')!)
    expect(act()).toEqual([{ action: 'reject', reason: 'Blurred photo', revision: 'r1' }])
  })

  it('reloads the card when it changed since it was opened', async () => {
    routes['POST /physical/c1'] = refusal(409, 'x', 'revision_changed')
    await open()
    await click('approve')
    await click('approve', dialog())
    await shows('This changed since you opened it.')
    expect(sent('GET', '/admin/card-registry/c1')).toHaveLength(2)
  })

  it('asks for the chip UID to start production', async () => {
    routes['POST /physical/c1'] = null
    await open({ actions: ['produce'], card_status: 'approved' })
    await click('produce')
    await click('Close', dialog())
    await click('produce')
    await type('Card UID', '04A1B2C3D4E5F7', dialog())
    await submit(field('Card UID', dialog()))
    expect(act()).toEqual([{ action: 'produce', uid: '04A1B2C3D4E5F7' }])
  })

  it('keeps what it knows when the card cannot be loaded, and retries', async () => {
    routes['GET /admin/card-registry'] = list([row])
    routes[detailPath] = offline()
    await show(<CardRegistry account="boss" />)
    await click('Review details')
    await shows('Failed to fetch')
    routes[detailPath] = { ...detail, photo_url: '', card_type: '', technology: '', document: null }
    await click('Try again')
    await shows('UID pending')
    expect(document.querySelector('.print-preview img')).toBeNull()
    await click('Hide details')
    expect(page()).not.toContain('UID pending')
  })
})

describe('the registry list', () => {
  it('shows partial rows and an empty view', async () => {
    routes['GET /admin/card-registry'] = list([
      { ...row, id: 'c2', application_id: null, user_id: null, name: '', surname: '', document: null, legacy: true, status: 'active', actions: [] },
    ])
    await show(<CardRegistry account="boss" />)
    expect(page()).toContain('Number pending')
    expect(page()).toContain('No online payment recorded')
    expect(find('Review details')).toBeUndefined()
    expect(host.querySelector('.manage-line a')).toBeNull()
    routes['GET /admin/card-registry'] = list([])
    await type('Search', ' nobody ')
    await submit(field('Search'))
    await shows('No records in this view.')
    expect(location.search).toBe('?kind=applications&q=nobody&status=all')
    expect(sent('GET', '/admin/card-registry').at(-1)!.query.get('q')).toBe('nobody')
  })

  it('pages by offset and keeps the filters', async () => {
    history.replaceState(null, '', '/admin/cards/registry?offset=25&kind=physical')
    routes['GET /admin/card-registry'] = call => list([row], 60, Number(call.query.get('offset')))
    await show(<CardRegistry account="boss" />)
    await click('Next')
    await until(() => location.search.includes('offset=50'))
    await click('Previous')
    await click('Previous')
    await until(() => location.search === '?kind=physical')
  })

  it('takes a decided card off the review queue', async () => {
    history.replaceState(null, '', '/admin/cards')
    let decided = false
    routes['GET /admin/card-registry'] = call => decided ? list([]) : list([row], 30, Number(call.query.get('offset')))
    routes[detailPath] = detail
    routes['POST /physical/c1'] = () => { decided = true; return null }
    await show(<CardReview account="boss" />)
    await click('Next')
    expect(sent('GET', '/admin/card-registry').at(-1)!.query.get('offset')).toBe('25')
    await click('Review details')
    await click('approve')
    await click('approve', dialog())
    await shows('Nothing to review.')
    expect(page()).toContain('Records: 0')
  })
})

describe('card setup', () => {
  const settings = {
    campuses: [{ name: 'Tashkent', number: 1, code: 'TAS' }],
    waves: [{ campus: 'Tashkent', wave: 'May', number: 3, cards: 0, editable: true }, { campus: 'Tashkent', wave: 'June', number: 4, cards: 2, editable: false }],
    missing: [{ campus: 'Samarkand', wave: 'July', students: 7 }],
  }
  const link = (name: string) => [...document.querySelectorAll<HTMLAnchorElement>('a')].find(node => (node.getAttribute('aria-label') ?? node.textContent) === name)!

  it('fills the form for a missing or an unused wave and saves it', async () => {
    routes['GET /admin/card-settings'] = settings
    routes['POST /admin/card-settings/waves'] = null
    await show(<CardSetup account="boss" />)
    await click(link('Set up'))
    expect([field('Campus code').value, field('Wave number').value]).toEqual(['', ''])
    await click(link('Edit May · Tashkent'))
    expect([field('Campus code').value, field('Wave number').value]).toEqual(['TAS', '3'])
    expect(link('Edit June · Tashkent')).toBeUndefined()
    await type('Wave number', '5')
    await submit(field('Wave number'))
    expect(sent('POST')[0].body).toEqual({ campus: 'Tashkent', wave: 'May', number: 5, code: 'TAS' })
    expect(field('Wave').value).toBe('')
    expect(sent('GET', '/admin/card-settings')).toHaveLength(2)
  })

  it('keeps the draft when the wave is refused, and shows an empty setup', async () => {
    routes['GET /admin/card-settings'] = { campuses: [], waves: [], missing: [] }
    routes['POST /admin/card-settings/waves'] = refusal(409, 'This number is in use')
    await show(<CardSetup account="boss" />)
    expect(page()).toContain('Every detected wave is set up.')
    expect(page()).toContain('No campuses configured.')
    for (const [name, value] of [['Campus', 'Tashkent'], ['Campus code', 'TAS'], ['Wave', 'May'], ['Wave number', '2']]) await type(name, value)
    await submit(field('Wave'))
    await shows('This number is in use')
    expect(field('Wave').value).toBe('May')
  })
})
