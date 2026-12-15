const tokenPattern = /^[A-Za-z0-9_-]{43}$/
const portalOrigin = 'https://app.21id.uz'

export function qrToken(fragment: string) {
  const token = fragment.slice(1)
  return fragment.startsWith('#') && tokenPattern.test(token) ? token : ''
}

export function scanToken(value: string, origin: string) {
  try {
    const url = new URL(value.trim())
    if ((url.origin !== portalOrigin && url.origin !== origin) || url.username || url.password || url.pathname !== '/scan' || url.search) return ''
    return qrToken(url.hash)
  } catch {
    return ''
  }
}
