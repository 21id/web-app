import { describe, expect, it } from 'vitest'
import { managementRoute } from './management-routes'

function route(url: string, globalAdmin = false) {
  const parsed = new URL(url, 'https://app.21id.uz')
  return managementRoute(parsed.pathname, parsed.searchParams, globalAdmin)
}

describe('management routing', () => {
  it('keeps application owner routes separate from student apps and administration', () => {
    expect(route('/apps/new')).toBeUndefined()
    expect(route('/apps/manage/app')).toEqual({ area: 'owner', page: 'apps', id: 'app' })
    expect(route('/communities')).toBeUndefined()
    expect(route('/communities/manage')).toEqual({ area: 'owner', page: 'communities', id: undefined })
    expect(route('/communities/group')).toEqual({ area: 'owner', page: 'communities', id: 'group' })
    expect(route('/admin/apps/app')).toEqual({ area: 'admin', page: 'apps', id: 'app' })
    expect(route('/admin/communities/group')).toEqual({ area: 'admin', page: 'communities', id: 'group' })
    expect(route('/admin/cards/settings')).toEqual({ area: 'admin', page: 'card-settings' })
    expect(route('/admin/settings/audit')).toEqual({ area: 'admin', page: 'audit' })
  })

  it('preserves legacy bookmarks in the signed-in account’s scope', () => {
    expect(route('/admin?community=group')).toEqual({ area: 'owner', page: 'communities', id: 'group' })
    expect(route('/admin?community=group', true)).toEqual({ area: 'admin', page: 'communities', id: 'group' })
    expect(route('/admin?section=apps')?.page).toBe('apps')
    expect(route('/admin?section=cards')?.area).toBe('admin')
    expect(route('/admin', true)?.page).toBe('home')
  })
})
