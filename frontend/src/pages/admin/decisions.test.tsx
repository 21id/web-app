// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import type { Student } from '../../api'
import { answer, button, click, dialog, field, find, held, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { ActionReview, AppManagement } from './apps'
import { AppPage } from './app-page'
import { AppTemplates } from './templates'
import { Reports } from './settings'

setup()

const boss = { id: 'boss', apps: [{ id: 'a 1' }] } as unknown as Student
const managed = {
  id: 'a 1', name: 'Lunch', description: 'Food', url: 'https://lunch.example', domain: 'lunch.example', redirect_uri: 'https://lunch.example/cb',
  scopes: ['openid', 'phone'], scope_reasons: {}, hosting: true, subdomain: 'lunch', status: 'pending', client_id: '', login_url: 'https://lunch.example/in',
  privacy_url: 'https://lunch.example/p', tos_url: 'https://lunch.example/t', owner: false, managers: ['kim'], activity: [{ action: 'sign_in', actor: 'neo', at: '2026-01-01T00:00:00Z' }],
  actions: ['approve', 'reject'], revision: 'r7', review_reason: 'Wrong domain', security_reviewed: true,
  changes: [{ field: 'redirect_uri', old: null, new: ['a', 'b'] }, { field: 'device_flow', old: false, new: true }, { field: 'scope_reasons', old: {}, new: { phone: 'calls' } }, { field: 'name', old: [], new: 'Lunch 2' }],
}
const detail = '/admin/apps/a%201'
const reason = async (text: string) => {
  await type(field<HTMLTextAreaElement>('Reason', dialog()), text)
  await submit(dialog().querySelector('textarea')!)
}

describe('deciding about an app', () => {
  it('approves only after confirmation, once, with the revision that was reviewed', async () => {
    routes[`GET ${detail}`] = managed
    const slow = held()
    routes[`POST ${detail}/approve`] = slow.route
    await show(<AppPage student={boss} admin id="a 1" tab="overview" />)
    await shows('Lunch 2')
    await shows('lunch.21id.uz')
    await click('approve')
    await answer(false)
    expect(writes()).toHaveLength(0)
    await click('approve')
    expect(await answer(true)).toBe('Approve Lunch?')
    expect(button('reject').disabled).toBe(true)
    await click('approve')
    await slow.release()
    expect(sent('POST')).toHaveLength(1)
    expect(sent('POST')[0].body).toEqual({ revision: 'r7' })
    await shows('Saved')
    expect(sent('GET', detail).length).toBe(2)
  })

  it('never rejects without a reason of at least four characters', async () => {
    routes[`GET ${detail}`] = { ...managed, status: 'rejected', actions: ['reject', 'suspend'] }
    routes[`POST ${detail}/reject`] = {}
    await show(<AppPage student={boss} admin id="a 1" tab="overview" />)
    await until(() => find('reject'))
    await click('reject')
    await click('Cancel', dialog())
    await click('reject')
    await reason(' no ')
    expect(writes()).toHaveLength(0)
    await reason('Broken links')
    expect(sent('POST')[0].body).toEqual({ reason: 'Broken links', revision: 'r7' })
    expect(document.querySelector('dialog')).toBeNull()
  })

  it.each([
    [refusal(403, 'Not yours'), 'Not yours'],
    [refusal(409, 'x', 'revision_changed'), 'This changed since you opened it.'],
    [refusal(409, 'x', 'action_unavailable'), 'This review action is unavailable.'],
    [refusal(429, 'Too many requests'), 'Too many requests'],
    [offline(), 'Failed to fetch'],
  ])('keeps the decision on screen when the server does not take it: %#', async (route, message) => {
    routes[`GET ${detail}`] = managed
    routes[`POST ${detail}/approve`] = route
    await show(<AppPage student={boss} admin id="a 1" tab="overview" />)
    await until(() => find('approve'))
    await click('approve')
    await answer(true)
    await shows(message)
    expect(button('approve').disabled).toBe(false)
  })

  it('manages managers and sends an edit request with a reason per extra permission', async () => {
    routes[`GET ${detail}`] = { ...managed, status: 'approved', owner: true, actions: [], changes: [], review_reason: null, security_reviewed: false, hosting: true, subdomain: '' }
    routes[`POST ${detail}/manager`] = {}
    routes[`POST ${detail}/change`] = {}
    await show(<AppPage student={boss} admin={false} id="a 1" tab="overview" />)
    await until(() => find('Assign manager'))
    expect(find('Developer tools')?.getAttribute('href')).toBe('/apps/a 1')
    await click('Remove')
    await answer(false)
    expect(writes()).toHaveLength(0)
    await click('Remove')
    await answer(true)
    expect(sent('POST')[0].body).toEqual({ nickname: 'kim', remove: true })
    await type(field('School nickname or @Telegram username'), 'lee')
    await submit(field('School nickname or @Telegram username'))
    expect(sent('POST')[1].body).toEqual({ nickname: 'lee' })

    await type(field('scopes'), 'openid  email openid')
    await type(field('Why do you need email?'), 'receipts')
    await submit(button('Submit for review'))
    expect(sent('POST', `${detail}/change`)[0].body).toMatchObject({ scopes: ['openid', 'email'], scope_reasons: { email: 'receipts' }, client_type: 'public', device_flow: false, login_url: 'https://lunch.example/in', hosting: true })
  })

  it('lists every app in one list, filters it and keeps the cursor in the address', async () => {
    history.replaceState(null, '', '/admin/apps')
    const row = { ...managed, owner_name: 'neo', types: ['login', 'mini'], waiting: 2, reports_open: 1 }
    routes['GET /admin/apps'] = call => ({ items: call.query.get('q') === 'none' ? [] : [row], next: call.query.get('after') ? null : 'n1', total: 1 })
    await show(<AppManagement student={boss} admin />)
    await shows('lunch.example')
    expect(Object.fromEntries(sent('GET', '/admin/apps')[0].query)).toEqual({ scope: 'global', sort: 'name' })
    expect([...document.querySelectorAll('td')].map(cell => cell.textContent)).toEqual(['Lunchlunch.example', 'neo', 'Mini-app', 'Pending review', '2', '1'])
    expect(find('Open reports: 1')?.getAttribute('href')).toBe('/admin/apps/a%201?tab=reports')
    await click('Next')
    expect(location.search).toBe('?after=n1')
    await click('Previous')
    await type(field('Application name'), 'none')
    await type(field('Review'), 'yes')
    await type(field('Access'), 'special')
    await submit(field('Application name'))
    await shows('No apps match these filters.')
    expect(Object.fromEntries(sent('GET', '/admin/apps').at(-1)!.query)).toEqual({ scope: 'global', sort: 'name', q: 'none', waiting: 'yes', permission: 'special' })
  })

  it('shows an assigned developer their own apps and a way to create one', async () => {
    routes['GET /admin/apps'] = { items: [], next: null, total: 0 }
    await show(<AppManagement student={boss} admin={false} />)
    await shows('No applications to manage')
    expect(find('Create an app')?.getAttribute('href')).toBe('/apps/new')
    expect(sent('GET', '/admin/apps')[0].query.get('scope')).toBe('assigned')
  })

  it('reviews a custom action in every language and reloads when it changed meanwhile', async () => {
    const action = { id: 'lunch.pay', app_name: 'Lunch', name: 'Pay', titles: { en: 'Pay for lunch' }, descriptions: { en: 'Charges you' }, sensitive: true, status: 'approved', actions: ['reject'], revision: 'z' }
    routes['GET /admin/app-actions'] = call => call.query.get('status') === 'approved' ? { items: [action], next: 'c2' } : { items: [], next: null }
    routes['POST /admin/app-actions/lunch.pay'] = refusal(409, 'x', 'revision_changed')
    await show(<ActionReview account="boss" done={() => undefined} />)
    await shows('Nothing to review.')
    await click('approved')
    await shows('Pay for lunch')
    await shows('Sensitive')
    await click('Next')
    await click('Previous')
    const before = sent('GET', '/admin/app-actions').length
    await click('Withdraw')
    expect(dialog().textContent).toContain('Withdrawing is final.')
    await reason('unsafe action')
    expect(sent('POST')[0].body).toEqual({ decision: 'reject', reason: 'unsafe action', revision: 'z' })
    await shows('This changed since you opened it.')
    expect(sent('GET', '/admin/app-actions').length).toBeGreaterThan(before)
  })
})

describe('message texts of an app', () => {
  const template = {
    id: 't/1', app_id: 'lunch', app_name: 'Lunch', text: 'Order {{n}} is ready', fields: { n: { type: 'integer', max_length: 200, minimum: 1, maximum: 9 } }, status: 'pending', revision: 'v1',
    created_at: '2026-01-01T00:00:00Z', reviewed_at: null, reviewed_by: null, review_reason: null, replaces: null, created_by_admin: false,
  }
  const path = '/admin/apps/lunch/templates'
  const open = () => show(<AppTemplates account="boss" app="lunch" approved done={() => undefined} />)

  it('describes the fields in words, approves at once and asks why before refusing', async () => {
    routes[`GET ${path}`] = { items: [template, { ...template, id: 't2', status: 'approved', revision: 'v2', reviewed_at: '2026-01-02T00:00:00Z', reviewed_by: 'trin' }], next: null }
    for (const key of ['t%2F1/approve', 't%2F1/reject', 't2/revoke']) routes[`POST /admin/notification-templates/${key}`] = template
    await open()
    await shows('Whole number from 1 to 9')
    expect(page()).toContain('by trin')
    await click('Approve')
    expect(sent('POST')[0].body).toEqual({ revision: 'v1' })
    await click('Reject')
    await reason('no')
    expect(sent('POST')).toHaveLength(1)
    await reason('Not clear')
    await click('Revoke approval')
    await reason('Too many complaints')
    expect(sent('POST').slice(1).map(call => call.body)).toEqual([{ revision: 'v1', reason: 'Not clear' }, { revision: 'v2', reason: 'Too many complaints' }])
  })

  it('filters by status, pages, and says when an old refusal has no reason', async () => {
    routes[`GET ${path}`] = call => call.query.get('after') ? { items: [], next: null } : { items: [{ ...template, status: 'rejected' }], next: '40' }
    await open()
    await shows('No reason was recorded.')
    await click('Rejected')
    expect(sent('GET', path).at(-1)!.query.get('status')).toBe('rejected')
    await click('Next')
    await shows('No texts here.')
  })

  it('writes a text for the app with a reason', async () => {
    routes[`GET ${path}`] = { items: [], next: null }
    routes[`POST ${path}`] = { ...template, status: 'approved' }
    await open()
    await type(field('Message template'), 'Hello')
    await type(field('Why the app needs this text'), 'Asked by phone')
    await submit(field('Message template'))
    expect(sent('POST', path)[0].body).toEqual({ text: 'Hello', fields: {}, reason: 'Asked by phone' })
    expect(field<HTMLTextAreaElement>('Message template').value).toBe('')
  })
})

describe('abuse reports', () => {
  it('resolves a student and a mini-app report with a reason', async () => {
    let open = true
    routes['GET /admin/reports'] = () => open ? {
      items: [{ sender_id: 's 1', nickname: 'spam', count: 4, reporters: 3, last_report_at: '', paused: { reason: '', created_at: '', until: null }, entries: [{ id: 'e', reporter: 'neo', source: 'peer', app: null, created_at: '2026-01-01T00:00:00Z' }] }],
      mini_apps: [{ app_id: 'm 1', name: 'Bad app', count: 1, entries: [{ id: 'f', reporter: 'trin', reason: 'scam', created_at: '2026-01-01T00:00:00Z' }] }],
      next: null,
    } : { items: [], mini_apps: [], next: null }
    routes['POST /admin/reports/s%201/resolve'] = {}
    routes['POST /admin/mini-apps/m%201/reports/resolve'] = () => { open = false; return {} }
    await show(<Reports account="boss" />)
    await shows('Reports: 4, people: 3')
    await click('Resolve and unpause')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Resolve and unpause')
    await reason('warned them')
    expect(sent('POST')[0].body).toEqual({ reason: 'warned them' })
    await click('Resolve')
    await click('Close', dialog())
    await click('Resolve')
    await reason('app removed')
    await shows('No open reports.')
    expect(page()).not.toContain('Bad app')
  })
})
