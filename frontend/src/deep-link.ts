import { RequestError } from './api'

const studentPath = /^\/students\/([a-z]{1,8})$/i
const studentStart = /^student_([a-z]{1,8})$/i

export function studentNickname(path: string): string | undefined {
  return studentPath.exec(path)?.[1]
}

/** A t.me ?startapp=student_<nickname> launch opens the Mini App at its root; send it to the student instead. */
export function startPath(path: string, search: string, startParam?: string): string {
  // Without an app's request there is nothing to continue: the start page signs in or opens the portal.
  if (path === '/signin' && !new URLSearchParams(search).get('challenge')) return '/'
  if (path !== '/') return path
  const nickname = studentStart.exec(startParam || new URLSearchParams(search).get('tgWebAppStartParam') || '')?.[1]
  return nickname ? `/students/${nickname.toLowerCase()}` : path
}

/** Session first; without one, Telegram launch data; otherwise the sign-in screen stays on the same address. */
export async function openSession(load: () => Promise<unknown>, telegram: () => Promise<void>): Promise<void> {
  try {
    await load()
  } catch (error) {
    if (error instanceof RequestError && error.status === 401) await telegram()
    else throw error
  }
}
