import { describe, expect, it } from 'vitest'
import { appHref, appsRoute } from './apps-route'

describe('app addresses', () => {
  it('opens the list, the form, an app and its mini-app tab', () => {
    expect(appsRoute('/apps', '')).toEqual({ page: 'list' })
    expect(appsRoute('/apps/new', '?step=review')).toEqual({ page: 'new' })
    expect(appsRoute('/apps/a%20b/edit', '')).toEqual({ page: 'edit', id: 'a b' })
    expect(appsRoute('/apps/a1', '')).toEqual({ page: 'app', id: 'a1', tab: 'overview' })
    expect(appsRoute('/apps/a1', '?tab=mini')).toEqual({ page: 'app', id: 'a1', tab: 'mini' })
  })

  it('moves the old mini-app settings address to the tab', () => {
    expect(appsRoute('/apps/a%20b/mini', '')).toEqual({ page: 'app', id: 'a b', tab: 'mini', redirect: appHref('a b', 'mini') })
  })

  it('does not claim broken addresses', () => {
    for (const path of ['/apps/%E0%A4%A', '/apps/a/b/c', '/apps/a/other']) expect(appsRoute(path, '')).toBeUndefined()
  })
})
