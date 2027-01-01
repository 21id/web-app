// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { click, dialog, field, find, offline, page, refusal, routes, sent, setup, show, shows, submit, type, writes } from '../../test/harness'
import { MiniOwner } from './owner'

setup()

const mini = { source: 'external', url: 'https://a.example', slug: 'demo', scopes: ['openid', 'email'], scope_reasons: null as Record<string, string> | null, change: null, status: 'draft', review_reason: '', hidden: false, hidden_reason: '', position: null, revision: 'r1' }
const scope = (id: string, extra: object = {}) => ({ id, title: id.toUpperCase(), description: `About ${id}`, sensitive: false, locked: false, ...extra })
const settings = (changes: object | null = {}) => ({ mini: changes && { ...mini, ...changes }, available_scopes: [scope('openid', { locked: true }), scope('email', { sensitive: true })], special_scopes: [] as string[], hosting_domain: '21app.uz', hosts_on: '' })
const base = '/apps/a1/mini'

async function open(data = settings()) {
  routes[`GET ${base}`] = data
  routes['GET /apps/a1/widgets'] = { items: [] }
  routes[`GET ${base}/api-logs`] = { items: [] }
  await show(<MiniOwner id="a1" account="me" />)
}

describe('the settings of a mini-app', () => {
  it('saves a new external app with a reason for each extra permission', async () => {
    routes[`PUT ${base}`] = settings({ scope_reasons: { email: 'To write' } })
    await open(settings(null))
    expect(page()).toContain('Put your app inside 21ID')
    await click(field('My own address'))
    await type('Short name (slug)', 'demo')
    await type('App address', ' https://a.example ')
    await click(field('EMAIL'))
    await click(field('EMAIL'))
    await click(field('EMAIL'))
    await type('Why does the app need', ' To write ')
    await submit(field('App address'))
    expect(sent('PUT', base)[0].body).toEqual({ source: 'external', url: 'https://a.example', slug: 'demo', scopes: ['openid', 'profile', 'email'], scope_reasons: { email: 'To write' }, optional_scopes: [] })
    expect(find('Submit for review')).toBeTruthy()
  })

  it('submits a draft and shows why a review was refused', async () => {
    routes[`POST ${base}/submit`] = settings({ status: 'pending' })
    await open({ ...settings({ status: 'rejected' }), special_scopes: ['roster'] })
    expect(page()).toContain('Rejected: No reason given.')
    expect(page()).toContain('Granted by an administrator: roster')
    await click('Submit for review')
    expect(sent('POST', `${base}/submit`)).toHaveLength(1)
    expect(find('Submit for review')).toBeUndefined()
  })

  it.each([
    [{ status: 'approved', review_reason: 'Broken link' }, 'Your changes were rejected: Broken link'],
    [{ status: 'approved', hidden: true }, 'Hidden by an administrator: No reason given.'],
    [{ hidden: true, hidden_reason: 'Spam', status: 'rejected', review_reason: 'Spam link' }, 'Hidden by an administrator: Spam'],
  ])('explains the state %o', async (changes, text) => {
    await open(settings(changes))
    expect(page()).toContain(text)
  })

  it('puts a taken name beside its field until it is changed', async () => {
    routes[`PUT ${base}`] = refusal(409, 'This name is taken', 'slug_taken')
    await open()
    await type('Why does the app need', 'To write')
    await submit(field('App address'))
    const slug = field('Short name (slug)')
    expect(slug.getAttribute('aria-invalid')).toBe('true')
    expect(document.activeElement).toBe(slug)
    expect(document.querySelectorAll('[role=alert]')).toHaveLength(1)
    await type(slug, 'other')
    expect(slug.getAttribute('aria-invalid')).toBeNull()
  })

  it('retries when the settings cannot be loaded', async () => {
    routes[`GET ${base}`] = offline()
    await show(<MiniOwner id="a1" account="me" />)
    expect(page()).toContain('Failed to fetch')
    routes[`GET ${base}`] = settings(null)
    await click('Try again')
    await shows('Mini-app settings')
  })
})

describe('own domains of a hosted app', () => {
  const domain = { domain: 'app.example.org', status: 'failing', txt_name: '_21id', txt_value: 'v', cname_target: 'apps.21app.uz', a_records: ['1.2.3.4'], error: 'txt_missing', checked_at: '2026-01-01T00:00:00Z', verified_at: null }
  async function hosted(items: object[] = [domain]) {
    routes[`GET ${base}/deployments`] = { items: [] }
    routes[`GET ${base}/usage`] = { running: true, db_bytes: 0, kv_bytes: 0, static_bytes: 0, versions: 0, requests_today: 0 }
    routes[`GET ${base}/logs`] = { items: [] }
    routes['GET /apps/a1/domains'] = { items }
    await open(settings({ source: 'hosted', url: null }))
  }

  it('shows what is wrong, checks again and removes only after a confirmation', async () => {
    routes['POST /apps/a1/domains/app.example.org/verify'] = domain
    routes['DELETE /apps/a1/domains/app.example.org'] = null
    await hosted()
    for (const text of ['Failing', 'The TXT record was not found yet.', 'Last checked', '1.2.3.4']) expect(page()).toContain(text)
    await click('Check now')
    await click('Remove')
    await click('Cancel', dialog())
    await click('Remove')
    await click('Close', dialog())
    expect(writes().map(call => call.method)).toEqual(['POST'])
    await click('Remove')
    await click('Remove', dialog())
    expect(sent('DELETE')).toHaveLength(1)
    expect(document.querySelector('dialog')).toBeNull()
  })

  it.each(['verified', 'pending'])('shows a %s domain without records it does not need', async status => {
    await hosted([{ ...domain, status, error: null, checked_at: null, a_records: [] }])
    expect(page()).toContain('app.example.org')
    expect(page()).not.toContain('Last checked')
    expect(page()).not.toContain('For a root domain')
  })

  it('adds a domain and keeps what was typed when it is refused', async () => {
    routes['POST /apps/a1/domains'] = refusal(409, 'This domain is already in use.')
    await hosted([])
    await type('Domain', ' App.Example.org ')
    await submit(field('Domain'))
    expect(sent('POST', '/apps/a1/domains')[0].body).toEqual({ domain: 'app.example.org' })
    expect(page()).toContain('This domain is already in use.')
    expect(field('Domain').value).not.toBe('')
    routes['POST /apps/a1/domains'] = domain
    await submit(field('Domain'))
    expect(field('Domain').value).toBe('')
  })
})

it('shows a developer what AI used, only when the app asks for it', async () => {
  routes['GET /apps/a1/ai'] = {
    enabled: false, budget_usd: 5, student_day: 20, models: ['21id-fast'], available: true, declared: true, own: { budget_usd: null, student_day: null },
    usage: { month: '2027-01', spent_usd: 1.25, requests: 40, input_tokens: 9, output_tokens: 8 }, days: [],
  }
  await open()
  expect(sent('GET', '/apps/a1/ai')).toHaveLength(0)
  await show(null)
  await open(settings({ scopes: ['openid', 'ai:use'], scope_reasons: { 'ai:use': 'To explain errors' } }))
  await shows('$1.25 of $5.00')
  expect(page()).toContain('An administrator turned AI off for this app.')
})
