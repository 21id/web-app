// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { click, find, page, refusal, routes, sent, setup, show, shows, field, type, button, held, submit } from '../../test/harness'
import type { Student } from '../api'
import { AppMessagesPreference, AppNotificationSettings } from './app-notification-settings'
import { categoryName, CommunitiesHub } from './communities-hub'
import { Management } from './management'
import { managementRoute } from '../management-routes'
import { Failure, Log } from './admin/shared'
import { RequestError } from '../api'

setup()

describe('the list of useful chats', () => {
  const chat = (id: string, extra: object = {}) => ({ id, title: 'Chat ' + id, description: '', category: null, names: null, campuses: [], visibility: 'public', link: 'none', url: null, logo_url: null, ...extra })

  it('marks own chats, labels tags and offers a way to each link', async () => {
    routes['GET /peers/useful'] = [{ category: 'study', names: { en: 'Study' }, chats: [chat('9', { campuses: ['Tashkent'] }), chat('8')] }, { category: 'Other', kind: 'other', chats: [] }]
    routes['GET /peers/chats'] = [chat('1')]
    routes['GET /communities/search'] = { items: [
      chat('1', { description: 'About', category: 'study', names: { en: 'Study' }, campuses: ['Tashkent'] }),
      chat('2', { url: 'https://t.me/chat2' }), chat('3', { link: 'open', visibility: 'private' }), chat('4', { link: 'request' }),
    ], next: null }
    await show(<CommunitiesHub account="me" />)
    await shows('Chat 4')
    for (const text of ['My chats (1)', 'Your chat', 'Study · Tashkent', 'Link for members only']) expect(page()).toContain(text)
    expect(find('Open Chat 2')?.getAttribute('href')).toBe('https://t.me/chat2')
  })

  it('explains an empty list, resets filters and retries a failure', async () => {
    routes['GET /communities/search'] = refusal(500, 'Search is down')
    await show(<CommunitiesHub account="me" />)
    await shows('Search is down')
    routes['GET /communities/search'] = { items: [], next: null }
    await click('Retry')
    await shows('No useful chats available yet.')
    await type(field('Search chats'), 'zzz')
    await shows('No chats match.')
    await click('Reset filters')
    await shows('No useful chats available yet.')
  })

  it('falls back to the Cyrillic Uzbek name, then to the raw category', () => {
    expect(categoryName('study', { uz: 'Oqish' }, 'uz_new')).toBe('Oqish')
    expect(categoryName('study', null, 'en')).toBe('study')
  })
})

describe('management', () => {
  const student = { id: 'me', global_admin: true } as Student
  const at = (path: string, who = student) => show(<Management student={who} route={managementRoute(path, new URLSearchParams(), true)!} />)

  it('is closed to a student who is not an administrator', async () => {
    await at('/admin', { ...student, global_admin: false })
    expect(page()).toContain('Administrator access required')
    expect(sent('GET')).toHaveLength(0)
  })

  it('shows what waits on the section tabs', async () => {
    routes['GET /admin/counts'] = { card_applications: 2, apps: 1, app_changes: 1, app_actions: 1, community_suggestions: 4, notification_templates: 5, reports: 100 }
    routes['GET /admin/review-queue'] = { items: [], next: null, total: 0 }
    await at('/admin/settings')
    expect(location.pathname + location.search).toBe('/admin/apps/review?kind=template')
    await shows('99+')
    const badges = [...document.querySelectorAll('.manage-badge')].map(node => node.textContent)
    // Sections, then the one number for apps again, then each kind.
    expect(badges).toEqual(['2', '8', '4', '99+', '8', '8', '1', '1', '1', '5'])
  })

  it('offers a way back from a page that does not exist', async () => {
    await at('/admin/nothing')
    expect(page()).toContain('Page unavailable')
    expect(document.querySelector('a.text-button')?.getAttribute('href')).toBe('/admin')
  })
})

describe('admin failures and logs', () => {
  it('words the refusals an administrator can act on', async () => {
    await show(<><Failure error={new RequestError(409, 'x', 'action_unavailable')} /><Failure error="boom" /></>)
    expect(page()).toContain('This review action is unavailable.')
    expect(page()).toContain('Request failed. Please try again.')
    await show(<Failure error={new RequestError(403, 'no')} retry={vi.fn()} />)
    expect(page()).toContain('You do not have access to this')
  })

  it('writes one line per event', async () => {
    await show(<Log rows={[{ action: 'sent', actor: 'neo', sent_count: 0, failed_count: 2, delivered: true, created_at: '2026-01-01T00:00:00Z' }, { method: 'email' }] as never} />)
    expect(page()).toContain('sent · by neo · 0 sent · 2 failed · Delivered')
    expect(page()).toContain('email')
    await show(<Log rows={[]} />)
    expect(page()).toContain('No activity yet.')
  })
})

describe('application notification templates', () => {
  const settings = () => show(<AppNotificationSettings appId="a1" account="me" />)
  const limits = { limits: { per_sender: 1, per_app: 2, per_recipient: 3 }, used_today: 0 }

  it('retries what failed to load and reports a failed submit', async () => {
    routes['GET /apps/a1/message-limits'] = refusal(500, 'No limits')
    routes['GET /apps/a1/notification-templates'] = refusal(500, 'No templates')
    await settings()
    await shows('No limits')
    await shows('No templates')
    routes['GET /apps/a1/message-limits'] = limits
    await click('Try again')
    await shows('0 of 2')
    await click('Refresh status')
    routes['POST /apps/a1/notification-templates'] = refusal(429, 'Five are waiting')
    await type(field('Message template'), 'Hello')
    await submit(button('Submit for approval'))
    await shows('Five are waiting')
    expect(field<HTMLTextAreaElement>('Message template').value).toBe('Hello')
  })

  it('refuses control characters and ignores answers after leaving', async () => {
    routes['GET /apps/a1/message-limits'] = limits
    routes['GET /apps/a1/notification-templates'] = []
    await settings()
    await type(field('Message template'), 'bad\u0007')
    expect(button('Submit for approval').disabled).toBe(true)
    await show(null)
    const slow = held([])
    routes['GET /apps/a1/notification-templates'] = slow.route
    await settings()
    await show(null)
    await slow.release()
    routes['GET /apps/a1/notification-templates'] = refusal(500, 'late')
    await settings()
    await show(null)
    const preference = held({ app_messages: true })
    routes['GET /app-notifications/preference'] = preference.route
    await show(<AppMessagesPreference account="me" />)
    await show(null)
    await preference.release()
    routes['GET /app-notifications/preference'] = refusal(500, 'late')
    await show(<AppMessagesPreference account="me" />)
    await show(null)
    expect(page()).toBe('')
  })

  it('keeps the message switch as it was when saving fails', async () => {
    routes['GET /app-notifications/preference'] = { app_messages: true }
    routes['PATCH /app-notifications/preference'] = refusal(500, 'Cannot save')
    await show(<AppMessagesPreference account="me" />)
    const toggle = () => document.querySelector<HTMLElement>('[role=switch]')!
    await click(toggle())
    await shows('Cannot save')
    expect(toggle().getAttribute('aria-checked')).toBe('true')
  })
})
