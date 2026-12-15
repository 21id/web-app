import { useEffect, useRef, useState } from 'react'
import { LogIn, Send } from 'lucide-react'
import { api } from './api'
import { Brand, Button, ErrorMessage } from './components/ui'

type TelegramUser = Record<string, unknown>

declare global {
  interface Window {
    Telegram?: { WebApp?: {
      initData: string
      ready: () => void
      expand: () => void
      setHeaderColor?: (color: string) => void
      setBackgroundColor?: (color: string) => void
    } }
    signIn21id?: (user: TelegramUser) => void
  }
}

export function TelegramLogin({ signIn }: { signIn: (user: TelegramUser) => Promise<void> }) {
  const widget = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)
  const [bot, setBot] = useState('')
  useEffect(() => {
    let active = true
    void api<{bot_username: string}>('/config').then(({bot_username}) => {
      if (active) {
        setBot(bot_username)
        setFailed(!bot_username)
      }
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])
  useEffect(() => {
    const container = widget.current
    if (!container || !bot) return
    window.signIn21id = user => { void signIn(user) }
    const script = document.createElement('script')
    script.src = 'https://telegram.org/js/telegram-widget.js?22'
    script.async = true
    script.dataset.telegramLogin = bot
    script.dataset.size = 'large'
    script.dataset.userpic = 'false'
    script.dataset.onauth = 'signIn21id(user)'
    script.onerror = () => setFailed(true)
    container.append(script)
    return () => { container.replaceChildren(); delete window.signIn21id }
  }, [bot, signIn])
  return <><div ref={widget} className="telegram-widget" />{failed && <ErrorMessage>Telegram login is unavailable. Please reload and try again.</ErrorMessage>}</>
}

export function SignIn({ signIn, error, waiting, retry, scan = false }: { signIn: (user: TelegramUser) => Promise<void>; error: string; waiting: boolean; retry: () => void; scan?: boolean }) {
  const miniApp = Boolean(window.Telegram?.WebApp?.initData)
  return <main className="standalone"><div className="standalone-card"><Brand /><div className="tile-icon"><Send size={23} aria-hidden /></div><h1>{scan ? 'Review a sign-in request' : 'Your School 21 identity'}</h1><p>{scan ? 'Sign in to your 21ID account to continue.' : 'Sign in to view your student card and manage your 21ID account.'}</p>
    <ErrorMessage>{error}</ErrorMessage>
    {waiting ? <p role="status">Signing in…</p> : miniApp ? <Button icon={LogIn} variant="primary" onClick={retry}>Try again</Button> : <TelegramLogin signIn={signIn} />}
  </div></main>
}
