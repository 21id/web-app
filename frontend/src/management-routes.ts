export type ManagementRoute =
  | { area: 'owner'; page: 'communities' | 'apps'; id?: string }
  | { area: 'admin'; page: 'home' | 'communities' | 'apps' | 'settings' | 'students' | 'audit' | 'cards' | 'card-settings' | 'legacy-cards' | 'missing'; id?: string }

export function managementRoute(path: string, params: URLSearchParams, globalAdmin = false): ManagementRoute | undefined {
  const community = /^\/communities\/manage(?:\/([^/]+))?$|^\/communities\/([^/]+)$/.exec(path)
  if (community) return { area: 'owner', page: 'communities', id: community[1] ?? community[2] }
  const app = /^\/apps\/manage(?:\/([^/]+))?$/.exec(path)
  if (app) return { area: 'owner', page: 'apps', id: app[1] }
  if (path === '/admin') {
    const id = params.get('community')
    const section = params.get('section')
    if (!globalAdmin && (!section || section === 'communities' || section === 'apps')) {
      return { area: 'owner', page: section === 'apps' ? 'apps' : 'communities', id: id ? encodeURIComponent(id) : undefined }
    }
    if (id) return { area: 'admin', page: 'communities', id: encodeURIComponent(id) }
    if (section === 'communities' || section === 'apps' || section === 'students' || section === 'cards' || section === 'audit') {
      return { area: 'admin', page: section }
    }
    return { area: 'admin', page: 'home' }
  }
  if (!path.startsWith('/admin/')) return undefined
  const resource = /^\/admin\/(communities|apps)(?:\/([^/]+))?$/.exec(path)
  if (resource) return { area: 'admin', page: resource[1] === 'apps' ? 'apps' : 'communities', id: resource[2] }
  const page = {
    '/admin/settings': 'settings',
    '/admin/settings/students': 'students',
    '/admin/settings/audit': 'audit',
    '/admin/cards': 'cards',
    '/admin/cards/settings': 'card-settings',
    '/admin/cards/legacy': 'legacy-cards',
  } as const
  return { area: 'admin', page: page[path as keyof typeof page] || 'missing' }
}
