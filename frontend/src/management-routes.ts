type AdminPage = 'overview' | 'messages' | 'message' | 'sign-ins' | 'tools' | 'mini-apps' | 'widgets' | 'students' | 'student' | 'cards' | 'card-registry' | 'card-series' | 'card-setup' | 'apps' | 'communities' | 'settings' | 'reports' | 'audit' | 'tribes' | 'deletions' | 'missing'

/** `redirect` is set when an old address was used and should be replaced by the current one. */
export type ManagementRoute =
  | { area: 'owner'; page: 'communities' | 'apps'; id?: string; redirect?: string }
  | { area: 'admin'; page: AdminPage; id?: string; redirect?: string }

const pages: Record<string, AdminPage> = {
  '/admin': 'overview',
  '/admin/messages': 'messages',
  '/admin/sign-ins': 'sign-ins',
  '/admin/settings/tools': 'tools',
  '/admin/apps/mini': 'mini-apps',
  '/admin/apps/widgets': 'widgets',
  '/admin/students': 'students',
  '/admin/cards': 'cards',
  '/admin/cards/registry': 'card-registry',
  '/admin/cards/series': 'card-series',
  '/admin/cards/setup': 'card-setup',
  '/admin/settings': 'settings',
  '/admin/settings/reports': 'reports',
  '/admin/settings/audit': 'audit',
  '/admin/settings/tribes': 'tribes',
  '/admin/settings/deletions': 'deletions',
}

const moved: Record<string, string> = {
  '/admin/settings/students': '/admin/students',
  '/admin/cards/settings': '/admin/cards/setup',
  '/admin/cards/legacy': '/admin/cards',
}

const sections: Record<string, string> = {
  students: '/admin/students',
  cards: '/admin/cards',
  apps: '/admin/apps',
  communities: '/admin/communities',
  audit: '/admin/settings/audit',
}

export function managementRoute(path: string, params: URLSearchParams, globalAdmin = false): ManagementRoute | undefined {
  const community = /^\/communities\/manage(?:\/([^/]+))?$|^\/communities\/([^/]+)$/.exec(path)
  if (community) return { area: 'owner', page: 'communities', id: community[1] ?? community[2] }
  const app = /^\/apps\/manage(?:\/([^/]+))?$/.exec(path)
  if (app) return { area: 'owner', page: 'apps', id: app[1] }
  if (path === '/admin') {
    const community = params.get('community')
    const id = community ? encodeURIComponent(community) : undefined
    const section = params.get('section')
    if (!globalAdmin && (!section || section === 'communities' || section === 'apps')) {
      const page = section === 'apps' ? 'apps' : 'communities'
      return { area: 'owner', page, id, redirect: `/${page}/manage${id ? '/' + id : ''}` }
    }
    if (id) return { area: 'admin', page: 'communities', id, redirect: `/admin/communities/${id}` }
    const redirect = section && Object.hasOwn(sections, section) ? sections[section] : undefined
    if (!redirect) return { area: 'admin', page: 'overview' }
    return { area: 'admin', page: pages[redirect] ?? (section as 'apps' | 'communities'), redirect }
  }
  if (!path.startsWith('/admin/')) return undefined
  if (Object.hasOwn(moved, path)) {
    const query = params.toString()
    return { area: 'admin', page: pages[moved[path]], redirect: moved[path] + (query ? '?' + query : '') }
  }
  if (path === '/admin/apps/mini' || path === '/admin/apps/widgets') return { area: 'admin', page: pages[path] }
  const message = /^\/admin\/messages\/([^/]+)$/.exec(path)
  if (message) return { area: 'admin', page: 'message', id: message[1] }
  const resource = /^\/admin\/(communities|apps|students)(?:\/([^/]+))?$/.exec(path)
  if (resource) {
    const [, kind, id] = resource
    if (kind === 'students') return { area: 'admin', page: id ? 'student' : 'students', id }
    return { area: 'admin', page: kind === 'apps' ? 'apps' : 'communities', id }
  }
  return { area: 'admin', page: Object.hasOwn(pages, path) ? pages[path] : 'missing' }
}
