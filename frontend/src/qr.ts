const tokenPattern = /^(?:[A-Za-z0-9_-]{43}|[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$/
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const portalOrigin = 'https://app.21id.uz'
const authOrigin = 'https://auth.21id.uz'

export function qrToken(fragment: string) {
  const token = fragment.slice(1)
  return fragment.startsWith('#') && tokenPattern.test(token) ? token : ''
}

export function scanToken(value: string, origin: string) {
  try {
    const url = new URL(value.trim())
    if (url.username || url.password || url.search) return ''
    if (url.origin === authOrigin) {
      if (url.pathname !== '/auth/scan') return ''
      const token = qrToken(url.hash)
      return uuidPattern.test(token) ? token : ''
    }
    if (url.origin === origin && url.pathname === '/auth/scan') {
      const token = qrToken(url.hash)
      return uuidPattern.test(token) ? token : ''
    }
    if ((url.origin !== portalOrigin && url.origin !== origin) || url.pathname !== '/scan') return ''
    return qrToken(url.hash)
  } catch {
    return ''
  }
}
