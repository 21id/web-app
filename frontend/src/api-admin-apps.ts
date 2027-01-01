import type { Counts, CursorPage } from './api-admin'

/** What an app is made of; every app can sign students in, some also have a mini-app or widgets. */
export const appTypes = ['login', 'mini', 'widgets'] as const
export type AppType = typeof appTypes[number]
export const appStatuses = ['approved', 'pending', 'rejected', 'suspended'] as const

export const appListKeys = ['q', 'status', 'type', 'waiting', 'reports', 'permission', 'owner', 'reviewed', 'created_from', 'created_to'] as const
export type AppFilters = Record<typeof appListKeys[number], string>

export type AdminAppRow = {
  id: string
  name: string
  domain: string
  status: string
  /** The owner's nickname; `owner` of the same item only says whether the reader owns it. */
  owner_name?: string
  types?: AppType[]
  waiting?: number
  reports_open?: number
  created_at?: string
}
export type AdminAppPage = CursorPage<AdminAppRow> & { total: number }

/** Everything an administrator can be asked to approve about an app. */
export const queueKinds = ['app', 'app_change', 'mini', 'mini_change', 'action', 'widget', 'template', 'device'] as const
export type QueueKind = typeof queueKinds[number]
export type QueueItem = {
  kind: QueueKind
  id: string
  app_id: string
  app_name: string
  owner: string
  /** The name of the action or widget, or the start of the template text. */
  title?: string | null
  submitted_at: string | null
}
export type QueuePage = CursorPage<QueueItem> & { total: number }

export const queueKindNames: Record<QueueKind, string> = {
  app: 'New app', app_change: 'Change of an app', mini: 'New mini-app', mini_change: 'Change of a mini-app', action: 'Action for other apps', widget: 'Widget', template: 'Message text', device: 'Screen release',
}

/** The number `/admin/counts` keeps for each kind. */
export const queueCounts = {
  app: 'apps', app_change: 'app_changes', mini: 'mini_apps', mini_change: 'mini_changes',
  action: 'app_actions', widget: 'widgets', template: 'notification_templates', device: 'device_releases',
} as const satisfies Record<QueueKind, string>
export type AppCounts = Counts & Partial<Record<typeof queueCounts[QueueKind], number>>

/** The one number for app reviews: tabs, overview and queue all show this. */
export const waitingForReview = (counts: AppCounts) => queueKinds.reduce((total, kind) => total + (counts[queueCounts[kind]] ?? 0), 0)

export const appTabs = ['overview', 'permissions', 'mini', 'device', 'messages', 'ai', 'files', 'reports', 'users', 'statistics', 'history'] as const
export type AppTab = typeof appTabs[number]
export const appHref = (id: string, tab: AppTab = 'overview') => `/admin/apps/${encodeURIComponent(id)}${tab === 'overview' ? '' : `?tab=${tab}`}`

/** The tab of the app page that holds the decision for each kind. */
export const queueTab: Record<QueueKind, AppTab> = {
  app: 'overview', app_change: 'overview', mini: 'mini', mini_change: 'mini', action: 'permissions', widget: 'mini', template: 'messages', device: 'device',
}

// Data of the app page.

export const specialScopes = ['school:students:read', 'messages:moderated', 'messages:images'] as const
export type SpecialScope = typeof specialScopes[number]

export type AppPermission = {
  scope: string
  source: 'login' | 'mini' | 'special' | 'action' | 'widget'
  reason: string
  optional: boolean
  sensitive: boolean
  /** Part of the sign-in itself, so the developer explains nothing. */
  basic?: boolean
  titles: Record<string, string> | null
  granted_count: number | null
  /** Only for special permissions: whether it is on, which administrator turned it on, and when. */
  granted?: boolean
  granted_by?: string | null
  granted_at?: string | null
  origin?: string | null
}

export type AppPermissions = { items: AppPermission[]; special_scopes: string[]; has_mini: boolean }

export type TemplateField = { type: 'string' | 'integer' | 'number' | 'boolean'; max_length?: number; minimum?: number | null; maximum?: number | null }
export type AppTemplate = {
  id: string
  app_id: string
  app_name?: string
  text: string
  fields: Record<string, TemplateField>
  status: 'pending' | 'approved' | 'rejected' | 'revoked'
  revision: string
  created_at: string | null
  reviewed_at: string | null
  reviewed_by: string | null
  review_reason: string | null
  replaces: string | null
  created_by_admin?: boolean
}

export type AppHistoryRow = {
  at: string
  actor: string | null
  action: string
  target: string
  reason: string | null
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
}

export type AppUsage = {
  consents: number
  testers: number
  blocks: number
  limits: Record<string, number>
  days: { day: string; accepted: number; refused: number; blocked: number; delivered: number; suppressed: number }[]
}

export type AppReports = {
  mini: { id: string; reporter: string; reason: string; created_at: string }[]
  senders: { sender_id: string; nickname: string; count: number; reporters: number; paused: boolean | object | null }[]
}

/** Plain names of what changes in a decision; `before` and `after` use the server's names. */
export const fieldNames: Record<string, string> = {
  status: 'Status', security_reviewed: 'Security review', name: 'App name', description: 'Description', url: 'Address', domain: 'Domain', redirect_uri: 'Address after sign-in',
  privacy_url: 'Privacy policy URL', tos_url: 'Terms of use URL', login_url: 'Sign-in page', scopes: 'Permissions', scope_reasons: 'Reasons for permissions', client_type: 'App type',
  device_flow: 'Device sign-in', hosting: 'Hosting requested', subdomain: 'Subdomain', source: 'Where it runs', slug: 'Short name (slug)', optional_scopes: 'Permissions students can refuse',
  special_scopes: 'Special permissions', hidden: 'Hidden', hidden_reason: 'Why it is hidden', position: 'Place in the catalogue', directory_hidden: 'Hidden from the app directory', managers: 'Manager',
  text: 'Message text', fields: 'Fields', titles: 'Name in each language', descriptions: 'Description in each language', sensitive: 'Sensitive', title: 'Title', entry: 'Page file', sizes: 'Sizes',
  enabled: 'AI allowed', budget_usd: 'US dollars a month', student_day: 'Requests per student a day', models: 'Models',
  refresh_seconds: 'Updates every, seconds', data: 'Data comes from', open: 'Opens the page', key: 'Short name (slug)',
}

/** What happened, as a sentence of its own: joined words read wrong in every language. */
export const historyNames: Record<string, string> = {
  'app.submit': 'App sent for review', 'app.update': 'App corrected before the review', 'app.change_request': 'Change of the app requested', 'app.approve': 'App approved', 'app.reject': 'App rejected',
  'app.suspend': 'App suspended', 'app.restore': 'App restored', 'app.accept-change': 'Change of the app approved', 'app.reject-change': 'Change of the app rejected',
  'app.reviewed': 'Marked as security reviewed', 'app.unreviewed': 'Security review mark removed', 'app.directory': 'Place in the app directory changed',
  'web_apps.add_manager': 'Manager added', 'web_apps.remove_manager': 'Manager removed',
  'mini_app.submit': 'Mini-app sent for review', 'mini_app.approve': 'Mini-app approved', 'mini_app.reject': 'Mini-app rejected', 'mini_app.change': 'Mini-app hidden, shown or moved',
  'app.ai': 'AI limits changed', 'mini_app.special_scopes': 'Special permissions changed', 'mini_app.reports.resolve': 'Reports resolved',
  'app_action.submit': 'Action sent for review', 'app_action.approve': 'Action approved', 'app_action.reject': 'Action rejected or withdrawn',
  'widget.submit': 'Widget sent for review', 'widget.approve': 'Widget approved', 'widget.reject': 'Widget rejected', 'widget.hide': 'Widget hidden', 'widget.show': 'Widget shown again',
  'app_notice.submit': 'Message text sent for review', 'app_notice.create': 'Message text written by an administrator', 'app_notice.approve': 'Message text approved',
  'app_notice.reject': 'Message text rejected', 'app_notice.revoke': 'Approval of a message text withdrawn',
}
