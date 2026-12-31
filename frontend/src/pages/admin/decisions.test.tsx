// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import type { Student } from '../../api'
import { answer, button, click, dialog, field, find, held, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { AppManagement } from './apps'
import { AppNotificationReview } from './templates'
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
    await show(<AppManagement student={boss} admin id="a 1" />)
    await shows('Lunch 2')
    await shows('lunch.21id.uz')
    await shows('No reason given')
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
    await show(<AppManagement student={boss} admin id="a 1" />)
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
    await show(<AppManagement student={boss} admin id="a 1" />)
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
    await show(<AppManagement student={boss} admin={false} id="a 1" />)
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

  it('lists applications by status, filters them and pages with the cursor in the address', async () => {
    history.replaceState(null, '', '/admin/apps')
    routes['GET /admin/apps'] = call => ({ items: call.query.get('q') === 'none' ? [] : [managed], next: call.query.get('after') ? null : 'n1', total: 1 })
    await show(<AppManagement student={boss} admin counts={{ apps: 3 }} />)
    await shows('lunch.example')
    const first = sent('GET', '/admin/apps')[0].query
    expect(Object.fromEntries(first)).toEqual({ scope: 'global', status: 'pending', sort: 'oldest' })
    await click('Next')
    expect(location.search).toBe('?after=n1')
    await click('Previous')
    await type(field('Application name'), 'none')
    await submit(field('Application name'))
    await shows('Nothing to review.')
  })

  it('shows an assigned developer their own apps and a way to create one', async () => {
    routes['GET /admin/apps'] = { items: [], next: null, total: 0 }
    await show(<AppManagement student={boss} admin={false} />)
    await shows('No applications to manage')
    expect(find('Create an app')?.getAttribute('href')).toBe('/apps/new')
    expect(sent('GET', '/admin/apps')[0].query.get('scope')).toBe('assigned')
  })

  it('reviews a custom action in every language and reloads when it changed meanwhile', async () => {
    history.replaceState(null, '', '/admin/apps?status=actions')
    const action = { id: 'lunch.pay', app_name: 'Lunch', name: 'Pay', titles: { en: 'Pay for lunch' }, descriptions: { en: 'Charges you' }, sensitive: true, status: 'approved', actions: ['reject'], revision: 'z' }
    routes['GET /admin/app-actions'] = call => call.query.get('status') === 'approved' ? { items: [action], next: 'c2' } : { items: [], next: null }
    routes['POST /admin/app-actions/lunch.pay'] = refusal(409, 'x', 'revision_changed')
    await show(<AppManagement student={boss} admin />)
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

describe('notification texts', () => {
  const template = { id: 't/1', app_id: 'lunch', text: 'Order {n} is ready', app_name: 'Lunch', fields: { n: { type: 'integer' } }, status: 'pending', revision: 'v1' }

  it('approves at once, but asks before rejecting or revoking', async () => {
    routes['GET /admin/notification-templates'] = call => call.query.get('status') === 'approved' ? [{ ...template, status: 'approved', revision: 'v2' }] : [template]
    for (const verb of ['approve', 'reject', 'revoke']) routes[`POST /admin/notification-templates/t%2F1/${verb}`] = template
    await show(<AppNotificationReview account="boss" />)
    await shows('Order {n} is ready')
    await click('Approve')
    expect(document.querySelector('dialog')).toBeNull()
    expect(sent('POST')[0].body).toEqual({ revision: 'v1' })
    await click('Reject')
    await answer(false)
    expect(sent('POST')).toHaveLength(1)
    await click('Reject')
    await answer(true)
    await click('approved')
    await click('Revoke approval')
    await answer(true)
    expect(sent('POST').map(call => call.path.split('/').pop())).toEqual(['approve', 'reject', 'revoke'])
    expect(sent('POST')[2].body).toEqual({ revision: 'v2' })
  })

  it('pages past a full page and says when the queue is empty', async () => {
    const full = Array.from({ length: 100 }, (_, index) => ({ ...template, id: `id${index}` }))
    routes['GET /admin/notification-templates'] = call => call.query.get('after') ? [] : full
    await show(<AppNotificationReview account="boss" />)
    await until(() => find('Next'))
    await click('Next')
    expect(sent('GET').at(-1)!.query.get('after')).toBe('id99')
    await shows('Nothing to review.')
    await click('Previous')
    await shows('Order {n} is ready')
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
