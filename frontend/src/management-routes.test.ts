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
    expect(route('/admin/apps/review?kind=widget')).toEqual({ area: 'admin', page: 'app-review' })
    expect(route('/admin/apps/catalogue')).toEqual({ area: 'admin', page: 'catalogue' })
    expect(route('/admin/settings/staff')).toEqual({ area: 'admin', page: 'staff' })
    expect(route('/admin/communities/group')).toEqual({ area: 'admin', page: 'communities', id: 'group' })
    expect(route('/admin/students/abc')).toEqual({ area: 'admin', page: 'student', id: 'abc' })
    expect(route('/admin/cards/setup')).toEqual({ area: 'admin', page: 'card-setup' })
    expect(route('/admin/settings/audit')).toEqual({ area: 'admin', page: 'audit' })
    expect(route('/admin/messages')).toEqual({ area: 'admin', page: 'messages' })
    expect(route('/admin/messages/new')).toEqual({ area: 'admin', page: 'message', id: 'new' })
    expect(route('/admin/sign-ins')).toEqual({ area: 'admin', page: 'sign-ins' })
    expect(route('/admin/nothing')?.page).toBe('missing')
  })

  it('redirects old admin addresses and keeps their filters', () => {
    expect(route('/admin/settings/students?q=ab', true)).toEqual({ area: 'admin', page: 'students', redirect: '/admin/students?q=ab' })
    expect(route('/admin/cards/settings', true)).toEqual({ area: 'admin', page: 'card-setup', redirect: '/admin/cards/setup' })
    expect(route('/admin/cards/legacy', true)).toEqual({ area: 'admin', page: 'cards', redirect: '/admin/cards' })
    expect(route('/admin', true)).toEqual({ area: 'admin', page: 'overview' })
    expect(route('/admin?section=audit', true)).toEqual({ area: 'admin', page: 'audit', redirect: '/admin/settings/audit' })
    expect(route('/admin?section=apps', true)).toEqual({ area: 'admin', page: 'apps', redirect: '/admin/apps' })
  })

  it.each([
    ['/admin/settings', 'app-review', '/admin/apps/review?kind=template'],
    ['/admin/apps?status=changes', 'app-review', '/admin/apps/review?kind=app_change'],
    ['/admin/apps?status=actions', 'app-review', '/admin/apps/review?kind=action'],
    ['/admin/apps/mini', 'app-review', '/admin/apps/review'],
    ['/admin/apps/mini?status=approved', 'catalogue', '/admin/apps/catalogue'],
    ['/admin/apps/mini?status=rejected', 'apps', '/admin/apps?type=mini'],
    ['/admin/apps/widgets', 'app-review', '/admin/apps/review?kind=widget'],
    ['/admin/apps/widgets?status=draft', 'apps', '/admin/apps?type=widgets'],
  ])('sends the old address %s to where it is now', (old, page, redirect) => {
    expect(route(old, true)).toEqual({ area: 'admin', page, redirect })
  })

  it('preserves legacy bookmarks in the signed-in account’s scope', () => {
    expect(route('/admin?community=group')).toEqual({ area: 'owner', page: 'communities', id: 'group', redirect: '/communities/manage/group' })
    expect(route('/admin?community=group', true)).toEqual({ area: 'admin', page: 'communities', id: 'group', redirect: '/admin/communities/group' })
    expect(route('/admin?section=cards')?.area).toBe('admin')
  })
})
