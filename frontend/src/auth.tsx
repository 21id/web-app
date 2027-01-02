import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Moon, Send, Sun } from 'lucide-react'
import { api, nicknamePattern, RequestError, waitForSignIn } from './api'
import type { AuthStatus, Student, WebConfig } from './api'
import { loadTelegramLogin, openTelegramLogin } from './telegram-login'
import type { TelegramLoginApi, TelegramUser } from './telegram-login'
import { EmailCode, NicknameField } from './components/email-code'
import { HardwareLogin } from './pages/hardware'
import { TelegramSignIn } from './pages/telegram-signin'
import { FaceCapture } from './components/face'
import { Brand, Button, ErrorMessage, useTitle } from './components/ui'
import { useT } from './i18n'
import { applyTheme, effectiveTheme } from './theme'
import { startSignIn } from './signin-return'
import './signin.css'

declare global {
  interface Window {
    Telegram?: { Login?: TelegramLoginApi; WebApp?: {
      initData: string
      initDataUnsafe?: { start_param?: string }
      ready: () => void
      expand: () => void
      close?: () => void
      setHeaderColor?: (color: string) => void
      setBackgroundColor?: (color: string) => void
      openLink?: (url: string) => void
      isVersionAtLeast?: (version: string) => boolean
      showScanQrPopup?: (params: { text?: string }, callback: (value: string) => boolean | void) => void
      closeScanQrPopup?: () => void
      BackButton?: { show: () => void; hide: () => void; onClick: (handler: () => void) => void; offClick: (handler: () => void) => void }
    } }
  }
}

export function TelegramLogin({ signIn, label, disabled = false }: { signIn: (user: TelegramUser) => Promise<void>; label: string; disabled?: boolean }) {
  const t = useT()
  const [telegram, setTelegram] = useState<{ login: TelegramLoginApi; botId: number }>()
  const [error, setError] = useState('')
  const [configured, setConfigured] = useState(true)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    void Promise.all([loadTelegramLogin(), api<WebConfig>('/config')]).then(([login, { telegram_bot_id }]) => {
      if (!mounted.current) return
      if (telegram_bot_id) setTelegram({ login, botId: Number(telegram_bot_id) })
      else setConfigured(false)
    }).catch(() => { if (mounted.current) setError('Telegram login is unavailable. Please reload and try again.') })
    return () => { mounted.current = false }
  }, [])
  function open() {
    if (!telegram) return
    setError('')
    const opened = openTelegramLogin(telegram.login, telegram.botId, window, user => {
      if (!mounted.current) return
      if (user) void signIn(user)
      else setError('Telegram sign-in was cancelled.')
    })
    if (!opened) setError('Allow pop-ups for this site, then try again.')
  }
  if (!configured) return null
  return <><Button icon={Send} disabled={disabled || !telegram} onClick={open}>{label}</Button><ErrorMessage>{t(error)}</ErrorMessage></>
}

function Unavailable() {
  const t = useT()
  return <ErrorMessage>{t('This way to sign in is unavailable right now.')}</ErrorMessage>
}

export const signInMethods = ['email', 'face', 'passkey', 'id_card', 'telegram'] as const
export type SignInMethod = typeof signInMethods[number]

export const hostedSignIn = (challenge: string) => `/auth/login?login_challenge=${encodeURIComponent(challenge)}`

export function TelegramLink({ account }: { account: string }) {
  const t = useT()
  const [pending, setPending] = useState(false)
  const [linkData, setLinkData] = useState<{ url: string; expires_at: string }>()
  const [now, setNow] = useState(Date.now)
  const seconds = linkData ? Math.max(0, Math.ceil((Date.parse(linkData.expires_at) - now) / 1000)) : 0
  const active = seconds > 0
  useEffect(() => {
    if (!active) return
    const timer = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(timer)
  }, [active])
  const [error, setError] = useState('')
  async function link() {
    setError('')
    setPending(true)
    try {
      const response = await api<{ url: string; expires_at: string }>('/telegram-link', 'POST', {}, account)
      setNow(Date.now())
      setLinkData(response)
    } catch (error) {
      setError(error instanceof Error ? error.message : t('Could not create the link.'))
    } finally {
      setPending(false)
    }
  }

  return <div className="telegram-link">
    {linkData && seconds > 0 ? <><a href={linkData.url} className="button primary" target="_blank" rel="noreferrer"><Send size={17} aria-hidden />{t('Open 21ID bot')}</a><small>{t('Link expires in {time}', { time: `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` })}</small></> : <Button icon={Send} disabled={pending} onClick={() => { void link() }}>{pending ? t('Preparing…') : t('Link Telegram')}</Button>}
    <ErrorMessage>{t(error)}</ErrorMessage>
  </div>
}

/** The nickname typed on the hosted page, which passes it in the fragment. */
export function carriedNickname(hash: string) {
  const nickname = new URLSearchParams(hash.slice(1)).get('nickname') ?? ''
  return new RegExp(`^${nicknamePattern}$`).test(nickname) ? nickname : ''
}

function EmailSignIn({ nickname, complete }: { nickname: string; complete: () => Promise<void> }) {
  return <EmailCode editable nickname={nickname} complete={complete}
    start={value => api('/email/start', 'POST', { nickname: value })}
    verify={async (id, code, signal) => waitForSignIn(id, await api<AuthStatus>('/email/verify', 'POST', { id, code }), signal)} />
}

/** The personal link of an invitation: the nickname is filled in, the emailed code is still asked for. */
export function JoinPage({ complete }: { complete: () => Promise<void> }) {
  const t = useT()
  const [nickname] = useState(() => carriedNickname(location.hash))
  const [token] = useState(() => new URLSearchParams(location.hash.slice(1)).get('k') ?? '')
  // The secret leaves the address bar and the history at once.
  useEffect(() => { if (token) history.replaceState(history.state, '', location.pathname) }, [token])
  const [link, setLink] = useState<{ nickname?: string; error?: string; retry?: boolean }>({})
  // The secret stays in memory only, so asking again needs no new click on the mail.
  const [attempt, setAttempt] = useState(0)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!token) return
    setLink({})
    void api<{ nickname: string }>('/join/info', 'POST', { token })
      .then(setLink, (error: Error) => setLink({ error: error.message, retry: !(error instanceof RequestError) || error.status === 429 || error.status === 503 }))
  }, [token, attempt])
  const join = async () => {
    setBusy(true)
    try {
      await api('/join', 'POST', { token })
      await complete()
    } catch (error) {
      setLink(value => ({ ...value, error: (error as Error).message }))
      setBusy(false)
    }
  }
  useTitle(t('Join 21ID'))
  if (token) return <SignInPage>
    <div><h1>{t('Join 21ID')}</h1>{link.nickname && <p>{t('Create the account of {name}.', { name: link.nickname })}</p>}</div>
    <ErrorMessage>{link.error ? t(link.error) : ''}</ErrorMessage>
    {link.nickname ? <Button variant="primary" icon={ArrowRight} disabled={busy} onClick={() => { void join() }}>{t('Join')}</Button>
      : link.retry ? <Button variant="primary" onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button>
      : !link.error && <p role="status">{t('Loading…')}</p>}
    <a className="button secondary signin-back" href={startSignIn}><ArrowLeft size={17} aria-hidden />{t('Other ways to sign in')}</a>
  </SignInPage>
  return <SignInPage>
    <div><h1>{t('Join 21ID')}</h1><p>{t('Confirm your school email to create your account.')}</p></div>
    <EmailSignIn nickname={nickname} complete={complete} />
    <a className="button secondary signin-back" href={startSignIn}><ArrowLeft size={17} aria-hidden />{t('Other ways to sign in')}</a>
  </SignInPage>
}

function ThemeToggle() {
  const t = useT()
  return <button type="button" className="theme-toggle" aria-label={t('Switch theme')}
    onClick={() => applyTheme(effectiveTheme() === 'dark' ? 'light' : 'dark')}><Sun size={20} className="sun" aria-hidden /><Moon size={20} className="moon" aria-hidden /></button>
}

/** The frame of the hosted sign-in pages: logo and theme switch above a centred column. */
export function SignInPage({ children }: { children: React.ReactNode }) {
  return <main className="standalone signin-page"><div className="standalone-card">
    <header className="signin-top"><Brand /><ThemeToggle /></header>
    {children}
  </div></main>
}

const methodTitles: Record<SignInMethod, string> = {
  email: 'Sign in with school email',
  face: 'Sign in with Face ID',
  passkey: 'Sign in with a passkey',
  id_card: 'Sign in with a 21ID card',
  telegram: 'Sign in with Telegram',
}

/** Face ID starts without a nickname; typing one is the fallback. */
function FaceSignIn({ nickname: initial, complete }: { nickname: string; complete: () => Promise<void> }) {
  const t = useT()
  const [nickname, setNickname] = useState(initial)
  const [step, setStep] = useState<'search' | 'nickname' | 'check'>('search')
  if (step === 'nickname') return <form className="form signin-form" onSubmit={event => { event.preventDefault(); setStep('check') }}>
    <p>{t('Enter your nickname, then check your face.')}</p>
    <NicknameField value={nickname} change={setNickname} />
    <Button type="submit" variant="primary" icon={ArrowRight}>{t('Continue')}</Button>
  </form>
  return <FaceCapture key={step} nickname={step === 'check' ? nickname : undefined} complete={complete} typeNickname={() => setStep('nickname')} />
}

/** One method of the hosted method list that runs on the portal; the list itself is at /auth/login. */
export function SignIn({ method, challenge, appName, complete, error, cards, hardware, faceAvailable }: {
  method: SignInMethod; challenge: string; appName: string;
  complete: () => Promise<void>; error: string;
  hardware?: boolean; cards?: boolean; faceAvailable?: boolean
}) {
  const t = useT()
  const [nickname] = useState(() => carriedNickname(location.hash))
  const miniApp = Boolean(window.Telegram?.WebApp?.initData)
  const [signedIn, setSignedIn] = useState(false)
  const title = t(signedIn ? 'You’re signed in' : methodTitles[method])
  useTitle(title)
  const available = method === 'face' ? faceAvailable : method === 'passkey' ? hardware : method === 'id_card' ? hardware && cards
    // Inside Telegram opening the app was already the Telegram sign-in, and its data works once.
    : method !== 'telegram' || !miniApp

  return <SignInPage>
    <div><h1>{title}</h1>
      <p>{t('to continue to {app}', { app: appName })}</p></div>
    <ErrorMessage>{t(error)}</ErrorMessage>
    {!available ? <Unavailable />
      : method === 'email' ? <EmailSignIn nickname={nickname} complete={complete} />
      : method === 'face' ? <FaceSignIn nickname={nickname} complete={complete} />
      : method === 'telegram' ? <TelegramSignIn challenge={challenge} complete={complete} signedIn={() => setSignedIn(true)} />
      : <div className="signin-methods"><HardwareLogin card={method === 'id_card'} complete={complete} /></div>}
    {!signedIn && <a className="button secondary signin-back" href={hostedSignIn(challenge)}><ArrowLeft size={17} aria-hidden />{t('Other ways to sign in')}</a>}
  </SignInPage>
}

/**
 * Passes the portal session on to the app that asked for a sign-in. With one account, or one that
 * has just signed in for this app, there is nothing to ask; otherwise the student picks an account.
 */
export function SignInHandoff({ student, challenge, appName, chosen, switchAccount }: { student: Student; challenge: string; appName: string; chosen: boolean; switchAccount: () => void }) {
  const t = useT()
  const direct = chosen || student.accounts.length < 2
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(direct)
  const [selected, setSelected] = useState(student.id)
  const form = useRef<HTMLFormElement>(null)
  const started = useRef(false)

  const proceed = useCallback(async (account: string) => {
    setBusy(true)
    setError('')
    try {
      if (account !== student.id) await api(`/accounts/${encodeURIComponent(account)}/main`, 'POST', {}, student.id)
      const { token } = await api<{ token: string }>('/handoff', 'POST', { challenge }, account)
      const handoff = form.current
      const field = handoff?.elements.namedItem('token')
      if (!handoff || !(field instanceof HTMLInputElement)) return
      field.value = token
      handoff.submit()
    } catch (error) {
      setError((error as Error).message)
      setBusy(false)
    }
  }, [challenge, student.id])
  useEffect(() => {
    if (!direct || started.current) return
    started.current = true
    void proceed(student.id)
  }, [direct, proceed, student.id])

  return <SignInPage>
    <h1>{t('Continue to {app}', { app: appName })}</h1>
    {direct ? <p role={busy ? 'status' : undefined}>{t('You’re signed in as')} <strong>{student.nickname}</strong>.</p>
      : <fieldset className="signin-account-picker"><legend>{t('Choose a 21ID account')}</legend>
        {student.accounts.map(account => <label key={account.id}><input type="radio" name="account" value={account.id} checked={selected === account.id} disabled={busy} onChange={() => setSelected(account.id)} />{account.nickname}</label>)}
      </fieldset>}
    <ErrorMessage>{error}</ErrorMessage>
    {direct && busy ? <p>{t('Continuing…')}</p>
      : <div className="signin-methods"><Button icon={ArrowRight} variant="primary" disabled={busy} onClick={() => { void proceed(selected) }}>{busy ? t('Continuing…') : t('Continue')}</Button><Button disabled={busy} onClick={switchAccount}>{t('Use another account')}</Button></div>}
    <form ref={form} method="post" action="/auth/portal/complete" hidden><input type="hidden" name="token" /></form>
  </SignInPage>
}
