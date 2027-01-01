export const appTabs = ['overview', 'mini', 'statistics'] as const
export type AppTab = typeof appTabs[number]
export type AppsRoute =
  | { page: 'list' | 'new' }
  | { page: 'edit'; id: string }
  /** `redirect` replaces an address from before the mini-app settings moved into the app. */
  | { page: 'app'; id: string; tab: AppTab; redirect?: string }

export const appHref = (id: string, tab: AppTab = 'overview') => `/apps/${encodeURIComponent(id)}${tab === 'overview' ? '' : `?tab=${tab}`}`

export function appsRoute(path: string, search: string): AppsRoute | undefined {
  if (path === '/apps') return { page: 'list' }
  if (path === '/apps/new') return { page: 'new' }
  const [, encoded, rest] = /^\/apps\/([^/]+)(?:\/(edit|mini))?$/.exec(path) ?? []
  if (!encoded) return undefined
  let id: string
  try {
    id = decodeURIComponent(encoded)
  } catch {
    return undefined
  }
  if (rest === 'edit') return { page: 'edit', id }
  if (rest === 'mini') return { page: 'app', id, tab: 'mini', redirect: appHref(id, 'mini') }
  const asked = new URLSearchParams(search).get('tab')
  return { page: 'app', id, tab: appTabs.find(tab => tab === asked) ?? 'overview' }
}
