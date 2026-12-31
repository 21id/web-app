/** Apps this account opened on this device, newest first. Only slugs are kept. */
const limit = 6
const key = (account: string) => `21id:recent-apps:${account}`

export function recentApps(account: string): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key(account)) ?? '[]')
    return Array.isArray(value) ? value.filter((slug): slug is string => typeof slug === 'string').slice(0, limit) : []
  } catch {
    return []
  }
}

export function rememberApp(account: string, slug: string) {
  try {
    localStorage.setItem(key(account), JSON.stringify([slug, ...recentApps(account).filter(item => item !== slug)].slice(0, limit)))
  } catch {
    // Without storage there is simply no recent row.
  }
}
