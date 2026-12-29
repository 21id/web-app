/** The page of its app that a widget asks to open. The widget is not trusted, so this is checked
    where it is received and again where it is used. */
const key = '21id:open-path'

/** A path that surely stays on the app's own address, or undefined. */
export function openPath(path: unknown, app: string): string | undefined {
  if (typeof path !== 'string' || path.length > 200 || !path.startsWith('/')) return undefined
  try {
    // Checked as written and as decoded: "/%2Fhost" is as bad as "//host".
    for (const text of [path, decodeURIComponent(path)]) {
      // eslint-disable-next-line no-control-regex
      if (/\/\/|\\|\.\.|[\u0000-\u001f\u007f]/.test(text)) return undefined
    }
    if (/[\s<>"#]/.test(path)) return undefined
    const { origin } = new URL(app)
    return new URL(path, origin).origin === origin ? path : undefined
  } catch {
    return undefined
  }
}

/** Pages of the portal are separate documents. The address bar stays free of it, so no link can carry a path. */
export function sendOpenPath(slug: string, path: string | undefined) {
  try {
    if (path === undefined) sessionStorage.removeItem(key)
    else sessionStorage.setItem(key, JSON.stringify({ slug, path }))
  } catch {
    // The app then opens at its start page.
  }
}

export function takeOpenPath(slug: string): unknown {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? 'null') as { slug?: unknown; path?: unknown } | null
    sessionStorage.removeItem(key)
    return value?.slug === slug ? value.path : undefined
  } catch {
    return undefined
  }
}
