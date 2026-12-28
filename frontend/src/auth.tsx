import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, LogIn, Moon, Send, Sun } from 'lucide-react'
import {
  api, nicknamePattern, RequestError, waitForSignIn,
} from './api'
import type { AuthStatus, Student, WebConfig } from './api'
import { loadTelegramLogin, openTelegramLogin } from './telegram-login'
import type { TelegramLoginApi, TelegramUser } from './telegram-login'
import { RecentSignIn } from './components/recent-sign-in'
import { HardwareLogin } from './pages/hardware'
import { FaceCapture } from './components/face'
import { Brand, Button, ErrorMessage } from './components/ui'
import { useT } from './i18n'
import { applyTheme, effectiveTheme } from './theme'
import './signin.css'

declare global {
  interface Window {
    Telegram?: { Login?: TelegramLoginApi; WebApp?: {
      initData: string
      initDataUnsafe?: { start_param?: string }
      ready: () => void
      expand: () => void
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

export function TelegramLogin({ signIn, primary = false }: { signIn: (user: TelegramUser) => Promise<void>; primary?: boolean }) {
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
  // Where it is the only way on the page, say why there is no button.
  if (!configured) return primary ? <Unavailable /> : null
  return <><Button icon={Send} variant={primary ? 'primary' : 'secondary'} disabled={!telegram} onClick={open}>{t('Sign in with Telegram')}</Button><ErrorMessage>{t(error)}</ErrorMessage></>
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
  const [reauth, setReauth] = useState(false)
  async function link() {
    setError('')
    setReauth(false)
    setPending(true)
    try {
      const response = await api<{ url: string; expires_at: string }>('/telegram-link', 'POST', {}, account)
      setNow(Date.now())
      setLinkData(response)
    } catch (error) {
      if (error instanceof RequestError && error.code === 'recent_sign_in_required') setReauth(true)
      else setError(error instanceof Error ? error.message : t('Could not create the link.'))
    } finally {
      setPending(false)
    }
  }

  return <div className="telegram-link">
    {linkData && seconds > 0 ? <><a href={linkData.url} className="button primary" target="_blank" rel="noreferrer"><Send size={17} aria-hidden />{t('Open 21ID bot')}</a><small>{t('Link expires in {time}', { time: `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` })}</small></> : <Button icon={Send} disabled={pending} onClick={() => { void link() }}>{pending ? t('Preparing…') : t('Link Telegram')}</Button>}
    {reauth && <RecentSignIn />}
    <ErrorMessage>{t(error)}</ErrorMessage>
  </div>
}

function NicknameField({ value, change }: { value: string; change: (nickname: string) => void }) {
  const t = useT()
  return <label>{t('School 21 nickname')}<input required pattern={nicknamePattern} maxLength={8} autoComplete="username" autoCapitalize="none" spellCheck={false} value={value} onChange={event => change(event.target.value)} /></label>
}

/** The nickname typed on the hosted page, which passes it in the fragment. */
export function carriedNickname(hash: string) {
  const nickname = new URLSearchParams(hash.slice(1)).get('nickname') ?? ''
  return new RegExp(`^${nicknamePattern}$`).test(nickname) ? nickname : ''
}

/** Without `editable` the code goes to the signed-in account's own address. */
export function EmailSignIn({ nickname: initial, editable = false, complete }: { nickname: string; editable?: boolean; complete: () => Promise<void> }) {
  const t = useT()
  const [nickname, setNickname] = useState(initial)
  const [challenge, setChallenge] = useState<{ id: string; demo_code?: string }>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const operation = useRef<AbortController>(null)

  useEffect(() => () => operation.current?.abort(), [])

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (operation.current) return
    const form = new FormData(event.currentTarget)
    const controller = new AbortController()
    operation.current = controller
    setBusy(true)
    setError('')
    try {
      if (!challenge) {
        setChallenge(await api('/email/start', 'POST', { nickname }))
      } else {
        const result = await api<AuthStatus>('/email/verify', 'POST', { id: challenge.id, code: String(form.get('code')).trim() })
        await waitForSignIn(challenge.id, result, controller.signal)
        if (!controller.signal.aborted) await complete()
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t('Sign-in failed. Try again.'))
    } finally {
      if (!controller.signal.aborted) setBusy(false)
      operation.current = null
    }
  }

  return <form className="form signin-form" onSubmit={submit}>
    {challenge ? <>
      <p>{t('Enter the code sent to')} <strong>{nickname}@student.21-school.ru</strong>.</p>
      {challenge.demo_code && <p>{t('Local demo code')} <strong>{challenge.demo_code}</strong></p>}
      <label>{t('Verification code')}<input name="code" className="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus spellCheck={false} /></label>
    </> : <>
      {editable && <NicknameField value={nickname} change={setNickname} />}
      <p>{t('We’ll send a 6-digit code to')} <strong>{nickname || '…'}@student.21-school.ru</strong></p>
    </>}
    <ErrorMessage>{t(error)}</ErrorMessage>
    <Button variant="primary" type="submit" disabled={busy}>{busy ? t('Please wait…') : challenge ? t('Verify code') : t('Send code')}</Button>
    {challenge && <button className="text-button" type="button" disabled={busy} onClick={() => { setChallenge(undefined); setError('') }}>{t('Request a new code')}</button>}
  </form>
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
export function SignIn({ method, challenge, appName, signIn, complete, error, waiting, retry, cards, hardware, faceAvailable }: {
  method: SignInMethod; challenge: string; appName: string;
  signIn: (user: TelegramUser) => Promise<void>; complete: () => Promise<void>; error: string; waiting: boolean;
  retry: () => void; hardware?: boolean; cards?: boolean; faceAvailable?: boolean
}) {
  const t = useT()
  const [nickname] = useState(() => carriedNickname(location.hash))
  const miniApp = Boolean(window.Telegram?.WebApp?.initData)
  const available = method === 'face' ? faceAvailable : method === 'passkey' ? hardware : method === 'id_card' ? hardware && cards : true

  return <SignInPage>
    <div><h1>{t(methodTitles[method])}</h1>
      <p>{t('to continue to {app}', { app: appName })}</p></div>
    <ErrorMessage>{t(error)}</ErrorMessage>
    {waiting ? <p role="status">{t('Signing in…')}</p>
      : !available ? <Unavailable />
      : method === 'email' ? <EmailSignIn editable nickname={nickname} complete={complete} />
      : method === 'face' ? <FaceSignIn nickname={nickname} complete={complete} />
      : <div className="signin-methods">
        {method !== 'telegram' ? <HardwareLogin card={method === 'id_card'} complete={complete} />
          : miniApp ? <Button icon={LogIn} variant="primary" onClick={retry}>{t('Sign in with Telegram')}</Button> : <TelegramLogin primary signIn={signIn} />}
      </div>}
    {!waiting && <a className="button secondary signin-back" href={hostedSignIn(challenge)}><ArrowLeft size={17} aria-hidden />{t('Other ways to sign in')}</a>}
  </SignInPage>
}

export function SignInHandoff({ student, challenge, appName, chooseAccount, switchAccount }: { student: Student; challenge: string; appName: string; chooseAccount: boolean; switchAccount: () => void }) {
  const t = useT()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const [selected, setSelected] = useState(chooseAccount && student.accounts.length > 1 ? '' : student.id)

  async function proceed() {
    setBusy(true)
    setError('')
    try {
      if (selected !== student.id) await api(`/accounts/${encodeURIComponent(selected)}/main`, 'POST', {}, student.id)
      const { token } = await api<{ token: string }>('/handoff', 'POST', { challenge }, selected)
      const handoff = form.current
      if (!handoff) return
      const tokenField = handoff.elements.namedItem('token')
      if (tokenField instanceof HTMLInputElement) tokenField.value = token
      handoff.submit()
    } catch (error) {
      setError(error instanceof Error ? error.message : t('Could not continue to this app.'))
      setBusy(false)
    }
  }

  return <SignInPage>
    <h1>{t('Continue to {app}', { app: appName })}</h1>{chooseAccount && student.accounts.length > 1 ? <fieldset className="signin-account-picker"><legend>{t('Choose a 21ID account')}</legend>
      {student.accounts.map(account => <label key={account.id}><input type="radio" name="account" value={account.id} checked={selected === account.id} onChange={() => setSelected(account.id)} />{account.nickname}</label>)}
    </fieldset> : <p>{t('You’re signed in as')} <strong>{student.nickname}</strong>.</p>}
    {student.telegram_linked === false && selected === student.id && <TelegramLink account={student.id} />}
    <ErrorMessage>{t(error)}</ErrorMessage>
    <div className="signin-methods"><Button icon={ArrowRight} variant="primary" disabled={busy || !selected} onClick={() => { void proceed() }}>{busy ? t('Continuing…') : t('Continue to {app}', { app: appName })}</Button><Button disabled={busy} onClick={switchAccount}>{t('Use another account')}</Button></div>
    <form ref={form} method="post" action="/auth/portal/complete" hidden><input type="hidden" name="token" /></form>
  </SignInPage>
}
