// Signing in leaves for the hosted pages and comes back to "/". The page the student wanted stays
// in this tab: its fragment may hold a QR code that must never reach a server.
const key = '21id:return'
/** When the page was saved, and whose session it came from if that is known. */
const noteKey = '21id:return-note'
/** The student this tab was last signed in as. */
const accountKey = '21id:account'
/** Long enough for an email code, too short to take over a later visit. */
const lifetime = 15 * 60_000

export const startSignIn = '/api/signin/start'
export const signedInPath = '/signed-in'

export function clearPage(store: Storage = sessionStorage) {
  store.removeItem(key)
  store.removeItem(noteKey)
}

/** After signing out: never a page of another account linked in this browser. */
export function leaveSignedOut(store: Storage = sessionStorage) {
  clearPage(store)
  store.removeItem(accountKey)
  location.replace('/signin')
}

/** Sends the tab here once somebody has signed in. */
export function returnTo(page: string, store: Storage = sessionStorage, account?: string | null) {
  store.setItem(key, page)
  store.setItem(noteKey, JSON.stringify({ at: Date.now(), account }))
}

/** Keeps a page that needs a sign-in. The start and sign-in pages keep what is already saved. */
export function rememberPage(page: Location = location, store: Storage = sessionStorage) {
  if (page.pathname !== '/' && page.pathname !== '/signin') returnTo(page.pathname + page.search + page.hash, store, store.getItem(accountKey))
}

export function signedInAs(account: string, store: Storage = sessionStorage) {
  store.setItem(accountKey, account)
}

/** A page of this site that is not the start page or part of signing in. */
const allowed = (page: string) => /^\/(?![/\\])/.test(page) && !/^\/(?:$|[?#]|(?:signin|api|auth)(?:[/?#]|$))/.test(page)

/** Where `account` should be sent. Reading keeps it: only arriving there, or time, clears it. */
export function pendingPage(account: string, store: Storage = sessionStorage): string | undefined {
  const page = store.getItem(key)
  if (!page) return undefined
  let note: { at?: number; account?: string | null } = {}
  try {
    note = JSON.parse(store.getItem(noteKey) ?? '{}')
  } catch {
    // A damaged note counts as expired.
  }
  if (allowed(page) && Date.now() - (note.at ?? 0) < lifetime && (!note.account || note.account === account)) return page
  clearPage(store)
  return undefined
}

/** `address` is path, query and fragment as the app was opened. */
export function arrivedAt(address: string, store: Storage = sessionStorage) {
  if (store.getItem(key) === address) clearPage(store)
}
