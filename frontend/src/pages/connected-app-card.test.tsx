// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { AppBlock, ConnectedInfo, ScopeInfo } from '../api-platform'
import { button, find, page, setup, show } from '../../test/harness'
import { ConnectedAppCard, connectedApps } from './connected-apps'

setup()

const actions = { disconnect: vi.fn(), toggleBlock: vi.fn() }
const scope = (id: string, title: string, extra: object = {}) => ({ id, titles: { en: title }, descriptions: {}, sensitive: false, locked: false, ...extra }) as ScopeInfo
const info = { id: 'a1', name: 'Lunch', icon_url: '', reasons: {}, notices: false, moderated: false, reported: false } as ConnectedInfo

describe('what a student is told about an app', () => {
  it('says that an app which cannot send messages cannot, and that it was reported', async () => {
    const [app] = connectedApps([], [{ client_id: 'a1', name: 'Lunch', scopes: [] }])
    await show(<ConnectedAppCard app={app} catalog={[]} info={{ ...info, reported: true }} busy={false} report={vi.fn()} {...actions} />)
    expect(page()).toContain('Signed in only')
    expect(page()).toContain('Nothing. It cannot send messages.')
    expect(button('Reported').hasAttribute('disabled')).toBe(true)
  })

  it('separates what it sees, does through other apps and keeps, and offers to allow blocked messages', async () => {
    const [app] = connectedApps([{ client_id: 'a1', name: 'Lunch', scopes: ['phone', 'app.bank.pay', 'offline_access', 'messages:send'], devices: ['Laptop'] }], [])
    const catalog = [scope('phone', 'Your phone', { sensitive: true }), scope('app.bank.pay', 'Pay', { provider: { name: 'Bank' } })]
    await show(<ConnectedAppCard app={app} catalog={catalog} info={{ ...info, notices: true, moderated: true, reasons: { 'messages:send': 'To split the bill' } }}
      block={{ id: 'b1' } as AppBlock} busy={false} {...actions} />)
    for (const line of ['Your phoneSensitive', 'Through Bank', 'It keeps this access', 'Why: To split the bill', 'Messages from other students to you', 'Messages blocked', 'Authorized from Laptop']) expect(page()).toContain(line)
    expect(find('Allow messages')).toBeTruthy()
    expect(find('Report')).toBeUndefined()
  })

  it('names an app opened only inside 21ID from its own answer', async () => {
    const [app] = connectedApps([], [], [{ id: 'm1', name: '', granted_at: '2026-01-01T00:00:00Z', scopes: [{ id: 'contacts:read', title: 'Your contacts', sensitive: true }] }] as never)
    expect(app.name).toBe('m1')
    await show(<ConnectedAppCard app={app} catalog={[]} busy={false} {...actions} />)
    expect(page()).toContain('Your contactsSensitive')
    expect(page()).not.toContain('What it can send')
  })
})
