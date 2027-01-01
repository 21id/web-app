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
  | { type: 'sign-in'; id: string; resume: boolean; reason: string }

/** The app's own words: one line of at most 120 characters, without marks that reorder or hide text. */
const plainReason = (value: unknown) => typeof value !== 'string' ? ''
  : Array.from(value.slice(0, 1000).replace(/[\p{C}\p{Zl}\p{Zp}]/gu, ' ').replace(/\s+/g, ' ').trim()).slice(0, 120).join('')

/** Accepts a message only from the app's own window on its own origin. */
export function readMessage(event: { source: unknown; origin: string; data: unknown }, frame: unknown, origin: string): MiniMessage | null {
  if (!frame || event.source !== frame || event.origin !== origin) return null
  const data = event.data as { type?: unknown; url?: unknown; canGoBack?: unknown; id?: unknown; resume?: unknown; reason?: unknown } | null
  if (!data || typeof data !== 'object') return null
  if (data.type === '21id:ready') return { type: 'ready' }
  if (data.type === '21id:close') return { type: 'close' }
  if (data.type === '21id:refresh-launch') return { type: 'refresh' }
  if (data.type === '21id:back-handled') return { type: 'back-handled' }
  if (data.type === '21id:back-state' && typeof data.canGoBack === 'boolean') return { type: 'back-state', canGoBack: data.canGoBack }
  if (data.type === '21id:sign-in' && typeof data.id === 'string' && /^[\w-]{1,100}$/.test(data.id) && typeof data.resume === 'boolean')
    return { type: 'sign-in', id: data.id, resume: data.resume, reason: plainReason(data.reason) }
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

/** How long a press counts as one; browsers use five seconds. */
const pressLasts = 5_500
const calm = 60_000

/**
 * Keeps an app from asking again and again: after a decline, one more prompt a minute unless the
 * student pressed something inside the app. A press in the app activates the portal's window too,
 * but so does one on the portal's own buttons, so those are noted with `pressed`.
 */
export function promptGuard(now: () => number = Date.now, active: () => boolean = () => navigator.userActivation?.isActive ?? false) {
  let declined = false
  let last = -Infinity
  let own = -Infinity
  return {
    pressed() { own = now() },
    declined() { declined = true },
    accepted() { declined = false },
    /** Whether a prompt may be shown now; asking counts it. */
    allow(): boolean {
      const at = now()
      const inApp = active() && at - own > pressLasts
      if (!declined || inApp) return true
      if (at - last < calm) return false
      last = at
      return true
    },
  }
}

const slugPath = /^\/mini\/([a-z0-9][a-z0-9-]{0,62})$/i

export function miniSlug(path: string): string | undefined {
  return slugPath.exec(path)?.[1].toLowerCase()
}
