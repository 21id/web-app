import { describe, expect, it, vi } from 'vitest'
import { loadTelegramLogin, openTelegramLogin } from './telegram-login'
import type { TelegramLoginApi } from './telegram-login'

const popupLogin = (result: Record<string, unknown> | false, host: Pick<Window, 'open'>): TelegramLoginApi => ({
  auth: vi.fn((_options, done) => { if (host.open('https://oauth.telegram.org/auth')) done(result) }),
})

describe('Telegram sign-in window', () => {
  it('passes the bot id and hands back the signed user or a cancellation', () => {
    for (const result of [{ id: 1 }, false as const]) {
      const open = vi.fn(() => ({}) as Window)
      const host = { open }
      const login = popupLogin(result, host)
      const done = vi.fn()
      expect(openTelegramLogin(login, 42, host, done)).toBe(true)
      expect(login.auth).toHaveBeenCalledWith({ bot_id: 42 }, done)
      expect(done).toHaveBeenCalledWith(result)
      expect(host.open).toBe(open)
    }
  })

  it('reports a blocked pop-up', () => {
    const host = { open: vi.fn(() => null) }
    const done = vi.fn()
    expect(openTelegramLogin(popupLogin({ id: 1 }, host), 42, host, done)).toBe(false)
    expect(done).not.toHaveBeenCalled()
  })

  it('rejects when Telegram’s script cannot load', async () => {
    const script = { remove: vi.fn() } as unknown as HTMLScriptElement
    const page = { createElement: () => script, head: { append: () => script.onerror?.(new Event('error')) } } as unknown as Document
    await expect(loadTelegramLogin(page, {} as Window)).rejects.toThrow('Telegram login is unavailable')
    expect(script.remove).toHaveBeenCalled()
  })
})
