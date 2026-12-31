export type AppTab = 'overview' | 'mini'
export type AppsRoute =
  | { page: 'list' | 'new' }
  | { page: 'edit'; id: string }
  /** `redirect` replaces an address from before the mini-app settings moved into the app. */
  | { page: 'app'; id: string; tab: AppTab; redirect?: string }

export const appHref = (id: string, tab: AppTab = 'overview') => `/apps/${encodeURIComponent(id)}${tab === 'mini' ? '?tab=mini' : ''}`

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
  return { page: 'app', id, tab: new URLSearchParams(search).get('tab') === 'mini' ? 'mini' : 'overview' }
}
