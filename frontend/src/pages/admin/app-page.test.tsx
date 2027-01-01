// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import type { Student } from '../../api'
import { appTabs } from '../../api-admin-apps'
import type { AppTab } from '../../api-admin-apps'
import { click, dialog, field, find, page, refusal, routes, sent, setup, show, shows, submit, type, writes } from '../../../test/harness'
import { AppPage } from './app-page'

setup()

const boss = { id: 'boss', apps: [] } as unknown as Student
const app = {
  id: 'a1', name: 'Lunch', description: 'Food', url: 'https://lunch.example', domain: 'lunch.example', redirect_uri: 'https://lunch.example/cb', scopes: ['openid', 'phone'], scope_reasons: { phone: 'To call you' },
  status: 'approved', client_id: 'a1', privacy_url: '', tos_url: '', owner: false, managers: [], activity: [], actions: ['suspend'], revision: 'r', owner_name: 'neo', reports_open: 2, waiting_kinds: ['template', 'widget'],
  directory_hidden: false, submitted_at: '2026-01-01T00:00:00Z', reviewed_at: '2026-01-02T00:00:00Z',
}
const usage = {
  consents: 12, testers: 3, blocks: 4, limits: { per_sender: 10, per_app: 100, per_recipient: 3, notices_per_app: 100, notices_per_recipient: 3 },
  days: [{ day: '2026-01-02', accepted: 7, refused: 5, blocked: 1, delivered: 6, suppressed: 2 }],
}
const open = async (tab: AppTab, admin = true, extra: object = {}) => {
  routes['GET /admin/apps/a1'] = { ...app, ...extra }
  await show(<AppPage id="a1" tab={tab} student={boss} admin={admin} />)
}
const because = async (text: string) => {
  await type(field<HTMLTextAreaElement>('Reason', dialog()), text)
  await submit(dialog().querySelector('textarea')!)
}

describe('the page of an app', () => {
  it('links every tab and marks the ones where something waits', async () => {
    await open('overview')
    const tabs = [...document.querySelectorAll('.manage-tabs a')]
    expect(tabs.map(tab => tab.getAttribute('href'))).toEqual(appTabs.map(tab => `/admin/apps/a1${tab === 'overview' ? '' : `?tab=${tab}`}`))
    expect(tabs.map(tab => tab.querySelector('.manage-badge')?.textContent ?? '')).toEqual(['', '', '1', '', '1', '', '', '2', '', '', ''])
    expect(tabs[0].getAttribute('aria-current')).toBe('page')
  })

  it('shows a manager their part only: no tabs, no numbers, and what happens next', async () => {
    await open('history', false)
    expect(sent('GET').map(call => call.path)).toEqual(['/admin/apps/a1'])
    expect(sent('GET')[0].query.get('scope')).toBe('assigned')
    expect(document.querySelector('.manage-tabs')).toBeNull()
    expect(page()).toContain('To call you')
    expect(page()).toContain('Nothing to do: it works for everyone.')
  })

  it('hides an app from the directory after a question', async () => {
    routes['PATCH /apps/a1/directory'] = {}
    await open('overview')
    await click('Hide from the directory')
    expect(writes()).toHaveLength(0)
    await click('Confirm', dialog())
    expect(sent('PATCH')[0].body).toEqual({ hidden: true })
  })
})

describe('permissions', () => {
  const row = { reason: '', optional: false, sensitive: false, basic: false, titles: null, granted_count: null, origin: null }
  const special = (scope: string, extra: object = {}) => ({ ...row, scope, source: 'special', sensitive: true, granted: false, granted_by: null, granted_at: null, ...extra })
  const data = {
    items: [
      { ...row, scope: 'openid', source: 'login', basic: true, titles: { en: 'Sign in' }, granted_count: 9 },
      { ...row, scope: 'phone', source: 'login', sensitive: true, optional: true, reason: 'To call you', titles: { en: 'Your phone' }, granted_count: 5 },
      { ...row, scope: 'contacts:read', source: 'mini', titles: { en: 'Your contacts' } },
      { ...row, scope: 'app.bank.pay', source: 'action', origin: 'Bank', titles: { en: 'Pay' } },
      special('school:students:read'), special('messages:moderated', { granted: true, granted_by: 'trin', granted_at: '2026-01-02T00:00:00Z', reason: 'New Year tree' }), special('messages:images'),
    ],
    special_scopes: ['messages:moderated'], has_mini: false,
  }
  const load = async () => {
    routes['GET /admin/apps/a1/permissions'] = data
    routes['GET /admin/app-actions'] = { items: [], next: null }
    await open('permissions')
  }

  it('says where each permission is used, why, and whether a student can refuse', async () => {
    await load()
    const rows = [...document.querySelectorAll('tbody tr')].map(line => [...line.querySelectorAll('td')].map(cell => cell.textContent))
    expect(rows).toEqual([
      ['Sign inopenid', 'Sign-in with 21ID', 'Basic sign-in', 'No, required', '9'],
      ['Your phoneSensitivephone', 'Sign-in with 21ID', 'To call you', 'Yes, optional', '5'],
      ['Your contactscontacts:read', 'Mini-app', 'No reason given', 'No, required', 'Not asked separately'],
      ['Payapp.bank.pay', 'Through the app Bank', 'No reason given', 'No, required', 'Not asked separately'],
    ])
    expect(sent('GET', '/admin/app-actions')[0].query.get('app')).toBe('a1')
  })

  it('switches a special permission only with a reason and keeps the others', async () => {
    routes['PUT /admin/mini-apps/a1/special-scopes'] = {}
    await load()
    expect(page()).toContain('by trin')
    expect(page()).toContain('New Year tree')
    const [students, moderated, images] = [...document.querySelectorAll<HTMLButtonElement>('[role=switch]')]
    // Without a mini-app nothing can use it; what is already on can always be turned off.
    expect(students.disabled).toBe(true)
    await click(images)
    await because('no')
    expect(writes()).toHaveLength(0)
    await because('Checked the sender')
    await click(moderated)
    await because('Not used any more')
    expect(sent('PUT').map(call => call.body)).toEqual([
      { scopes: ['messages:moderated', 'messages:images'], reason: 'Checked the sender' }, { scopes: [], reason: 'Not used any more' },
    ])
  })
})

describe('messages, users and reports', () => {
  it('shows the use of messages beside the texts', async () => {
    routes['GET /admin/apps/a1/usage'] = usage
    routes['GET /admin/apps/a1/templates'] = { items: [], next: null }
    await open('messages')
    expect([...document.querySelectorAll('tbody td')].map(cell => cell.textContent)).toEqual(['2026-01-02', '7', '6', '2', '5', '1'])
    await shows('Write a text for this app')
  })

  it('shows numbers of people, and a retry when they cannot be read', async () => {
    routes['GET /admin/apps/a1/usage'] = refusal(500, 'No numbers')
    await open('users')
    await shows('No numbers')
    routes['GET /admin/apps/a1/usage'] = usage
    await click('Try again')
    expect([...document.querySelectorAll('.facts dd')].map(cell => cell.textContent)).toEqual(['12', '3', '4'])
  })

  it('resolves reports about the app and about a sender, each with a reason', async () => {
    routes['GET /admin/apps/a1/reports'] = { mini: [{ id: 'r1', reporter: 'neo', reason: 'Asks for money', created_at: '2026-01-01T00:00:00Z' }], senders: [{ sender_id: 's 1', nickname: 'spam', count: 3, reporters: 2, paused: true }] }
    routes['POST /admin/mini-apps/a1/reports/resolve'] = {}
    routes['POST /admin/reports/s%201/resolve'] = {}
    await open('reports')
    await shows('Asks for money')
    await click('Resolve')
    await because('Developer fixed it')
    await click('Resolve and unpause')
    await because('Warned them')
    expect(sent('POST').map(call => [call.path, call.body])).toEqual([
      ['/admin/mini-apps/a1/reports/resolve', { reason: 'Developer fixed it' }], ['/admin/reports/s%201/resolve', { reason: 'Warned them' }],
    ])
  })
})

describe('history', () => {
  it('tells who decided what and why, with the values before and after', async () => {
    const row = { at: '2026-01-02T00:00:00Z', actor: 'trin', target: 'a1', reason: null, before: null, after: null }
    routes['GET /admin/apps/a1/history'] = call => call.query.get('after') ? { items: [], next: null } : { items: [
      { ...row, action: 'app.suspend', reason: 'Broke the rules', before: { status: 'approved' }, after: { status: 'suspended' } },
      { ...row, action: 'app.accept-change', before: { name: 'Lunch', scopes: ['openid'] }, after: { name: 'Lunch 2', scopes: ['openid', 'phone'] } },
      { ...row, action: 'app_notice.reject', actor: null, target: 't1' },
    ], next: '40' }
    await open('history')
    await shows('App suspended')
    const entries = [...document.querySelectorAll('.app-history > li')].map(entry => entry.textContent)
    expect(entries[0]).toContain('Reason: Broke the rules')
    expect(entries[0]).toContain('StatusBefore approvedAfter suspended')
    expect(entries[1]).toContain('PermissionsBefore openidAfter openid, phone')
    for (const text of ['Message text rejected', 'Name not recorded', 't1', 'No reason was recorded.', 'What exactly changed was not recorded.']) expect(entries[2]).toContain(text)
    await click('Next')
    await shows('Nothing has happened yet.')
    expect(find('Previous')).toBeTruthy()
  })
})

describe('empty and incomplete answers', () => {
  it('says that there is nothing to report on', async () => {
    routes['GET /admin/apps/a1/reports'] = { mini: [], senders: [] }
    await open('reports')
    await shows('No open reports.')
  })

  it('says that no messages were sent, beside the limits', async () => {
    routes['GET /admin/apps/a1/usage'] = { ...usage, days: [] }
    routes['GET /admin/apps/a1/templates'] = { items: [], next: null }
    await open('messages')
    await shows('No messages in this time.')
    expect(page()).toContain('Daily limits')
  })

  it('names a reporter and a sender that are no longer known with a dash', async () => {
    routes['GET /admin/apps/a1/reports'] = { mini: [{ id: 'r1', reporter: null, reason: 'Spam', created_at: '2026-01-01T00:00:00Z' }], senders: [{ sender_id: 's2', nickname: null, count: 1, reporters: 1, paused: false }] }
    await open('reports')
    await shows('—: Spam')
    expect(find('Resolve and unpause')).toBeUndefined()
  })

  it('offers to show a hidden app again and says since when a change waits', async () => {
    routes['PATCH /apps/a1/directory'] = {}
    await open('overview', true, { directory_hidden: true, waiting_kinds: ['app_change'], change_submitted_at: '2026-01-03T00:00:00Z' })
    expect(page()).toContain('Hidden from the public list')
    expect(page()).toContain('Waiting for review since')
    await click('Show in the directory')
    await click('Confirm', dialog())
    expect(sent('PATCH')[0].body).toEqual({ hidden: false })
  })
})
