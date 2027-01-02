type AdminPage = 'overview' | 'messages' | 'message' | 'sign-ins' | 'tools' | 'app-review' | 'catalogue' | 'students' | 'student' | 'student-import' | 'not-joined' | 'cards' | 'card-registry' | 'card-series' | 'card-setup' | 'apps' | 'communities' | 'staff' | 'reports' | 'audit' | 'tribes' | 'deletions' | 'ai' | 'files' | 'terminals' | 'missing'

/** `redirect` is set when an old address was used and should be replaced by the current one. */
export type ManagementRoute =
  | { area: 'owner'; page: 'communities' | 'apps'; id?: string; redirect?: string }
  | { area: 'admin'; page: AdminPage; id?: string; redirect?: string }

const pages: Record<string, AdminPage> = {
  '/admin': 'overview',
  '/admin/messages': 'messages',
  '/admin/sign-ins': 'sign-ins',
  '/admin/settings/tools': 'tools',
  '/admin/apps': 'apps',
  '/admin/apps/review': 'app-review',
  '/admin/apps/catalogue': 'catalogue',
  '/admin/students': 'students',
  '/admin/cards': 'cards',
  '/admin/cards/registry': 'card-registry',
  '/admin/cards/series': 'card-series',
  '/admin/cards/setup': 'card-setup',
  '/admin/settings/staff': 'staff',
  '/admin/settings/reports': 'reports',
  '/admin/settings/audit': 'audit',
  '/admin/settings/tribes': 'tribes',
  '/admin/settings/deletions': 'deletions',
  '/admin/settings/ai': 'ai',
  '/admin/settings/files': 'files',
  '/admin/settings/terminals': 'terminals',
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

/** Mini-apps, widgets, actions and notification texts had pages of their own before the one list and the one queue. */
function movedApps(path: string, status: string | null): string | undefined {
  if (path === '/admin/settings') return '/admin/apps/review?kind=template'
  if (path === '/admin/apps') return status === 'changes' ? '/admin/apps/review?kind=app_change' : status === 'actions' ? '/admin/apps/review?kind=action' : undefined
  if (path === '/admin/apps/mini') return !status || status === 'pending' ? '/admin/apps/review' : status === 'approved' ? '/admin/apps/catalogue' : '/admin/apps?type=mini'
  if (path === '/admin/apps/widgets') return !status || status === 'pending' ? '/admin/apps/review?kind=widget' : '/admin/apps?type=widgets'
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
  const current = movedApps(path, params.get('status'))
  if (current) return { area: 'admin', page: pages[current.split('?')[0]], redirect: current }
  if (path === '/admin/apps/review' || path === '/admin/apps/catalogue') return { area: 'admin', page: pages[path] }
  const message = /^\/admin\/messages\/([^/]+)$/.exec(path)
  if (message) return { area: 'admin', page: 'message', id: message[1] }
  const resource = /^\/admin\/(communities|apps|students)(?:\/([^/]+))?$/.exec(path)
  if (resource) {
    const [, kind, id] = resource
    if (kind === 'students' && id === 'import') return { area: 'admin', page: 'student-import' }
    if (kind === 'students' && id === 'not-joined') return { area: 'admin', page: 'not-joined' }
    if (kind === 'students') return { area: 'admin', page: id ? 'student' : 'students', id }
    return { area: 'admin', page: kind === 'apps' ? 'apps' : 'communities', id }
  }
  return { area: 'admin', page: Object.hasOwn(pages, path) ? pages[path] : 'missing' }
}
