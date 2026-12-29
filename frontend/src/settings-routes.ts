/** The student's own pages: who they are under /profile, how the account works under /settings. */
const paths = {
  profile: '/profile',
  'public-profile': '/profile/public',
  preferences: '/settings/preferences',
  security: '/settings/security',
  accounts: '/settings/accounts',
  apps: '/settings/apps',
} as const
export type SettingsPage = keyof typeof paths

export const settingsTabs = ['preferences', 'security', 'accounts', 'apps'] as const

export const settingsHref = (page: SettingsPage) => paths[page]

/** Earlier addresses; the bot, bookmarks and old messages still use them. */
const moved: Record<string, SettingsPage> = {
  '/settings': 'preferences',
  '/settings/profile': 'profile',
  '/settings/public-profile': 'public-profile',
  '/public-profile': 'public-profile',
  '/devices': 'security',
  '/security': 'security',
  '/accounts': 'accounts',
  '/access': 'apps',
}

/** `redirect` is set when an old address was used and should be replaced by the current one. */
export function settingsRoute(path: string, search: string): { page: SettingsPage; redirect?: string; hash?: string } | undefined {
  const section = path === '/profile' && new URLSearchParams(search).get('section')
  if (section === 'security') return { page: 'security', redirect: paths.security }
  const current = (Object.keys(paths) as SettingsPage[]).find(page => path === paths[page])
  if (current) return { page: current }
  if (!Object.hasOwn(moved, path)) return undefined
  const page = moved[path]
  return { page, redirect: paths[page], ...(path === '/security' && { hash: '#history' }) }
}
