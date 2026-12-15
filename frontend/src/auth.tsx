import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, LogIn, Mail, ScanFace, Send } from 'lucide-react'
import {
  api, nicknamePattern, waitForSignIn,
} from './api'
import type { AuthStatus, Student } from './api'
import { HardwareLogin } from './pages/hardware'
import { FaceCapture, FaceIntro } from './components/face'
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

type SignInMethod = 'email' | 'face' | 'telegram'

export function TelegramLink({ account }: { account: string }) {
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
      setError(error instanceof Error ? error.message : 'Could not create the link.')
    } finally {
      setPending(false)
    }
  }

  return <div className="telegram-link">
    {linkData && seconds > 0 ? <><a href={linkData.url} className="button primary" target="_blank" rel="noreferrer"><Send size={17} aria-hidden />Open 21ID bot</a><small>Link expires in {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</small></> : <Button icon={Send} disabled={pending} onClick={() => { void link() }}>{pending ? 'Preparing…' : 'Link Telegram'}</Button>}
    <ErrorMessage>{error}</ErrorMessage>
  </div>
}

export function EmailSignIn({ nickname, complete }: { nickname: string; complete: () => Promise<void> }) {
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
      setError(reason instanceof Error ? reason.message : 'Sign-in failed. Try again.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
      operation.current = null
    }
  }

  return <form className="form signin-form" onSubmit={submit}>
    {challenge ? <>
      <p>Enter the code sent to <strong>{nickname}@student.21-school.ru</strong>.</p>
      {challenge.demo_code && <p>Local demo code <strong>{challenge.demo_code}</strong></p>}
      <label>Verification code<input name="code" autoComplete="one-time-code" required maxLength={12} spellCheck={false} /></label>
    </> : <p>Get a verification code at <strong>{nickname}@student.21-school.ru</strong>.</p>}
    <ErrorMessage>{error}</ErrorMessage>
    <Button variant="primary" type="submit" disabled={busy}>{busy ? 'Please wait…' : challenge ? 'Verify code' : 'Send code'}</Button>
    {challenge && <button className="text-button" type="button" disabled={busy} onClick={() => { setChallenge(undefined); setError('') }}>Request a new code</button>}
  </form>
}

export function SignIn({ signIn, complete, error, waiting, retry, scan = false, initialMethod, hardware, faceAvailable, appName }: {
  signIn: (user: TelegramUser) => Promise<void>; complete: () => Promise<void>; error: string; waiting: boolean;
  retry: () => void; scan?: boolean; initialMethod?: SignInMethod; hardware?: boolean; faceAvailable?: boolean; appName?: string
}) {
  const [method, setMethod] = useState<SignInMethod | undefined>(initialMethod)
  const [nickname, setNickname] = useState('')
  const [identified, setIdentified] = useState(false)
  const [faceConsent, setFaceConsent] = useState(false)
  const miniApp = Boolean(window.Telegram?.WebApp?.initData)

  function select(next?: SignInMethod) {
    setMethod(next)
    setIdentified(false)
    setFaceConsent(false)
  }

  return <main className="standalone"><div className="standalone-card">
    <Brand />
    <h1>{appName ? `Sign in to ${appName}` : scan ? 'Review a sign-in request' : 'Your School 21 identity'}</h1>
    {!method && <p>{appName || scan ? 'Choose how to sign in to your 21ID account.' : 'Sign in to view your student card and manage your 21ID account.'}</p>}
    <ErrorMessage>{error}</ErrorMessage>
    {waiting ? <p role="status">Signing in…</p> : method === 'telegram' ? <div className="signin-methods">
      {miniApp ? <Button icon={LogIn} variant="primary" onClick={retry}>Continue with Telegram</Button> : <TelegramLogin signIn={signIn} />}
    </div> : method === 'email' && identified ? <EmailSignIn nickname={nickname} complete={complete} />
      : method === 'face' && identified && faceConsent ? <FaceCapture nickname={nickname} complete={complete} cancel={() => select('face')} />
      : method ? <form className="form signin-form" onSubmit={event => { event.preventDefault(); setIdentified(true) }}>
        <h2>{method === 'email' ? 'Sign in with school email' : 'Sign in with Face ID'}</h2>
        {method === 'face' && <p>Use the camera to verify your enrolled face.</p>}
        <label>School 21 nickname<input required pattern={nicknamePattern} maxLength={8} autoComplete="username" autoCapitalize="none" spellCheck={false} value={nickname} onChange={event => setNickname(event.target.value)} /></label>
        <Button type="submit" variant="primary" icon={ArrowRight}>Continue</Button>
      </form> : <div className="signin-methods">
        <Button icon={Mail} onClick={() => select('email')}>Continue with school email</Button>
        {hardware && <HardwareLogin complete={complete}/>}
        {faceAvailable && <Button icon={ScanFace} onClick={() => select('face')}>Continue with Face ID</Button>}
        <Button icon={Send} onClick={() => select('telegram')}>Continue with Telegram</Button>
      </div>}
    {method === 'face' && identified && !faceConsent && <FaceIntro available={faceAvailable} signingIn start={() => setFaceConsent(true)} close={() => select()} />}
    {!waiting && method && <Button className="signin-back" icon={ArrowLeft} onClick={() => select()}>Other sign-in methods</Button>}
  </div></main>
}

export function SignInHandoff({ student, challenge, appName, chooseAccount, switchAccount }: { student: Student; challenge: string; appName: string; chooseAccount: boolean; switchAccount: () => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const [selected, setSelected] = useState(chooseAccount ? '' : student.id)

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
      setError(error instanceof Error ? error.message : 'Could not continue to this app.')
      setBusy(false)
    }
  }

  return <main className="standalone"><div className="standalone-card"><Brand />
    <h1>Continue to {appName}</h1>{chooseAccount ? <fieldset className="signin-account-picker"><legend>Choose a 21ID account</legend>
      {student.accounts.map(account => <label key={account.id}><input type="radio" name="account" value={account.id} checked={selected === account.id} onChange={() => setSelected(account.id)} />{account.nickname}</label>)}
    </fieldset> : <p>You’re signed in as <strong>{student.nickname}</strong>.</p>}
    {student.telegram_linked === false && selected === student.id && <TelegramLink account={student.id} />}
    <ErrorMessage>{error}</ErrorMessage>
    <div className="signin-methods"><Button icon={ArrowRight} variant="primary" disabled={busy || !selected} onClick={() => { void proceed() }}>{busy ? 'Continuing…' : `Continue to ${appName}`}</Button><Button disabled={busy} onClick={switchAccount}>Use another account</Button></div>
    <form ref={form} method="post" action="/auth/portal/complete" hidden><input type="hidden" name="token" /></form>
  </div></main>
}
