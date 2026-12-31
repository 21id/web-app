export type TelegramUser = Record<string, unknown>
export interface TelegramLoginApi { auth: (options: { bot_id: number }, done: (user: TelegramUser | false) => void) => void }

const widget = 'https://telegram.org/js/telegram-widget.js?22'

export function loadTelegramLogin(page: Document = document, host: Window = window): Promise<TelegramLoginApi> {
  if (host.Telegram?.Login) return Promise.resolve(host.Telegram.Login)
  return new Promise((resolve, reject) => {
    const script = page.createElement('script')
    const fail = () => { script.remove(); reject(new Error('Telegram login is unavailable. Please reload and try again.')) }
    script.src = widget
    script.async = true
    script.onload = () => { if (host.Telegram?.Login) resolve(host.Telegram.Login); else fail() }
    script.onerror = fail
    page.head.append(script)
  })
}

/**
 * Opens Telegram's sign-in window; must run inside a click. Returns false when the browser blocked the window:
 * Telegram's script reports nothing then, so `window.open` is observed for the duration of the call.
 */
export function openTelegramLogin(login: TelegramLoginApi, botId: number, host: Pick<Window, 'open'>, done: (user: TelegramUser | false) => void): boolean {
  const open = host.open
  let blocked = false
  host.open = (...args) => {
    const popup = open.apply(host, args)
    blocked = !popup
    return popup
  }
  try {
    login.auth({ bot_id: botId }, done)
  } finally {
    host.open = open
  }
  return !blocked
}
