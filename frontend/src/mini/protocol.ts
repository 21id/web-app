/** Rules for framing a student app and listening to it. */
const local = (host: string) => host === 'localhost' || host === '127.0.0.1' || host.endsWith('.localhost')

/** The only origin the frame may talk from, or null when the address must not be framed at all. */
export function frameOrigin(url: string, self: { origin: string; hostname: string }): string | null {
  let target: URL
  try {
    target = new URL(url)
  } catch {
    return null
  }
  const host = target.hostname.replace(/\.$/, '')
  if (host === '21id.uz' || host.endsWith('.21id.uz') || target.origin === self.origin) return null
  // Plain http only for local development against a local portal.
  if (target.protocol !== 'https:' && !(target.protocol === 'http:' && local(host) && local(self.hostname))) return null
  return target.origin
}

type MiniMessage = { type: 'ready' } | { type: 'close' } | { type: 'refresh' } | { type: 'open-link'; url: string }
  | { type: 'back-state'; canGoBack: boolean } | { type: 'back-handled' }

/** Accepts a message only from the app's own window on its own origin. */
export function readMessage(event: { source: unknown; origin: string; data: unknown }, frame: unknown, origin: string): MiniMessage | null {
  if (!frame || event.source !== frame || event.origin !== origin) return null
  const data = event.data as { type?: unknown; url?: unknown; canGoBack?: unknown } | null
  if (!data || typeof data !== 'object') return null
  if (data.type === '21id:ready') return { type: 'ready' }
  if (data.type === '21id:close') return { type: 'close' }
  if (data.type === '21id:refresh-launch') return { type: 'refresh' }
  if (data.type === '21id:back-handled') return { type: 'back-handled' }
  if (data.type === '21id:back-state' && typeof data.canGoBack === 'boolean') return { type: 'back-state', canGoBack: data.canGoBack }
  if (data.type === '21id:open-link' && typeof data.url === 'string') {
    try {
      const url = new URL(data.url)
      return url.protocol === 'https:' ? { type: 'open-link', url: url.href } : null
    } catch {
      return null
    }
  }
  return null
}

const slugPath = /^\/mini\/([a-z0-9][a-z0-9-]{0,62})$/i

export function miniSlug(path: string): string | undefined {
  return slugPath.exec(path)?.[1].toLowerCase()
}
