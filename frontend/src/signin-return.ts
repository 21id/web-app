// Signing in leaves for the hosted pages and comes back to "/". The page the student wanted stays
// in this tab: its fragment may hold a QR code that must never reach a server.
const key = '21id:return'

export function rememberPage(page: Location = location, store: Storage = sessionStorage) {
  const wanted = page.pathname + page.search + page.hash
  if (page.pathname === '/' || page.pathname === '/signin') store.removeItem(key)
  else store.setItem(key, wanted)
}

export function takePage(store: Storage = sessionStorage): string | undefined {
  const wanted = store.getItem(key)
  store.removeItem(key)
  return wanted && /^\/(?![/\\])/.test(wanted) ? wanted : undefined
}
