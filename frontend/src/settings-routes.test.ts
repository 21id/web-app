import { describe, expect, it } from 'vitest'
import { settingsHref, settingsRoute } from './settings-routes'

describe('settings addresses', () => {
  it('opens each section at its own address', () => {
    for (const page of ['profile', 'public-profile', 'preferences', 'security', 'accounts', 'apps'] as const) {
      expect(settingsRoute(settingsHref(page), '')).toEqual({ page })
    }
  })

  it.each([
    ['/settings', '', '/settings/preferences'],
    ['/settings/profile', '', '/profile'],
    ['/settings/public-profile', '', '/profile/public'],
    ['/profile', '?section=security', '/settings/security'],
    ['/public-profile', '', '/profile/public'],
    ['/devices', '', '/settings/security'],
    ['/accounts', '', '/settings/accounts'],
    ['/access', '', '/settings/apps'],
  ])('sends %s%s to %s', (path, search, target) => {
    expect(settingsRoute(path, search)?.redirect).toBe(target)
  })

  it('keeps the bot link to the sign-in history', () => {
    expect(settingsRoute('/security', '')).toEqual({ page: 'security', redirect: '/settings/security', hash: '#history' })
  })

  it('does not claim other addresses', () => {
    for (const path of ['/', '/settings/other', '/profiles', '/card']) expect(settingsRoute(path, '')).toBeUndefined()
  })
})
