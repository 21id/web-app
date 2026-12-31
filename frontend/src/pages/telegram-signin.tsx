import { useEffect, useRef, useState } from 'react'
import { Send } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { api, RequestError, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { EmailCode } from '../components/email-code'
import { Button, ErrorMessage } from '../components/ui'
import { useT } from '../i18n'
import './telegram-signin.css'

/** The attempt in progress, so that a tab the phone threw away while Telegram was open goes on by itself. */
const key = '21id:telegram-signin'
/** Five minutes to confirm and ten more for the email code. */
const emailTime = 10 * 60_000
const interval = 2000

interface Attempt { id: string; url: string; number: string | number; expires_at: string; challenge: string }
interface Status {
  state: 'waiting' | 'opened' | 'confirmed' | 'taken' | 'refused' | 'expired' | 'blocked'
  nickname?: string
  /** Null when the Telegram account has none. */
  telegram_username?: string | null
  /** The nickname was typed in Telegram, so the student says it is theirs before a code is sent. */
  asked?: boolean
}
interface Failure { message: string; code?: string; wait?: number }

const stopped: Partial<Record<Status['state'], string>> = {
  taken: 'Somebody else opened this link.',
  refused: 'The request was refused in Telegram.',
  expired: 'This request has expired.',
  blocked: 'The bot cannot write to you. Unblock it in Telegram and start again.',
}

const notes: Partial<Record<NonNullable<AuthStatus['telegram']>, string>> = {
  other_linked: 'This 21ID account is connected to another Telegram account. You are signed in; Telegram was not changed.',
  not_linked: 'You are signed in, but Telegram was not connected. You can connect it in Settings.',
}

function saved(challenge: string): Attempt | undefined {
  try {
    const row = JSON.parse(sessionStorage.getItem(key) ?? 'null') as Attempt | null
    if (row && row.challenge === challenge && Date.parse(row.expires_at) + emailTime > Date.now()) return row
  } catch {
    // A damaged entry only means a new request.
  }
  return undefined
}

function failureOf(error: unknown): Failure {
  if (!(error instanceof RequestError)) return { message: error instanceof Error ? error.message : 'Sign-in failed. Try again.' }
  const wait = Number(error.body?.retry_after)
  return { message: error.message, code: error.code, ...(wait > 0 && { wait: Math.ceil(wait) }) }
}

/** Counts a server's "not before" down to zero. */
function useSeconds(from = 0) {
  const [left, setLeft] = useState(from)
  useEffect(() => setLeft(from), [from])
  useEffect(() => {
    if (left <= 0) return
    const timer = setTimeout(() => setLeft(left - 1), 1000)
    return () => clearTimeout(timer)
  }, [left])
  return left
}

/** Sign-in approved in the 21ID bot. The browser asks for the answer by itself, so returning to it is enough. */
export function TelegramSignIn({ challenge, complete, signedIn }: {
  challenge: string; complete: () => Promise<void>
  /** The session exists and something is still to be said or asked: the page is no longer a sign-in. */
  signedIn?: () => void
}) {
  const t = useT()
  const [round, setRound] = useState(0)
  const [attempt, setAttempt] = useState<Attempt>()
  const [status, setStatus] = useState<Status>()
  const [failure, setFailure] = useState<Failure>()
  const [note, setNote] = useState('')
  const result = useRef<AuthStatus>(undefined)
  const [yes, setYes] = useState(false)
  const [offer, setOffer] = useState<{ username?: string | null }>()
  const [connecting, setConnecting] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const seconds = useSeconds(failure?.wait)

  useEffect(() => {
    const kept = round === 0 ? saved(challenge) : undefined
    if (kept) {
      setAttempt(kept)
      return
    }
    let active = true
    sessionStorage.removeItem(key)
    void api<Omit<Attempt, 'challenge'>>('/telegram-signin/start', 'POST', { challenge }).then(row => {
      if (!active) return
      sessionStorage.setItem(key, JSON.stringify({ ...row, challenge }))
      setAttempt({ ...row, challenge })
    }, (error: unknown) => { if (active) setFailure(failureOf(error)) })
    return () => { active = false }
  }, [challenge, round])

  const id = attempt?.id
  const polling = Boolean(id) && !failure && (!status || status.state === 'waiting' || status.state === 'opened')
  useEffect(() => {
    if (!polling) return
    let active = true
    let asking = false
    let timer: number | undefined
    async function ask() {
      if (asking || !active) return
      asking = true
      clearTimeout(timer)
      let delay = interval
      try {
        const row = await api<Status>('/telegram-signin/status', 'POST', { id })
        if (active) setStatus(row)
      } catch (error) {
        // Anything else, such as no connection while the phone switches apps, is asked again.
        if (active && error instanceof RequestError) {
          if (error.status === 410) setStatus({ state: 'expired' })
          else if (error.status === 503) setFailure(failureOf(error))
          else if (error.status === 429) delay = Math.max(interval, Number(error.body?.retry_after) * 1000 || 0)
        }
      }
      asking = false
      if (active) timer = window.setTimeout(() => { void ask() }, delay)
    }
    const back = () => { if (document.visibilityState !== 'hidden') void ask() }
    document.addEventListener('visibilitychange', back)
    window.addEventListener('focus', back)
    void ask()
    return () => {
      active = false
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', back)
      window.removeEventListener('focus', back)
    }
  }, [id, polling])

  const finish = () => {
    // The request is used up: nothing of it may be shown or asked again.
    setLeaving(true)
    sessionStorage.removeItem(key)
    void complete().catch((error: unknown) => setFailure(failureOf(error)))
  }

  function restart() {
    setAttempt(undefined)
    setStatus(undefined)
    setFailure(undefined)
    setYes(false)
    setLeaving(false)
    setRound(value => value + 1)
  }

  async function sendCode() {
    try {
      return await api<{ id: string; demo_code?: string }>('/telegram-signin/email', 'POST', { id })
    } catch (error) {
      if (error instanceof RequestError && error.code === 'telegram_signin_expired') setStatus({ state: 'expired' })
      if (error instanceof RequestError && error.code === 'telegram_signin_taken') setStatus({ state: 'taken' })
      throw error
    }
  }

  async function connect() {
    setConnecting(true)
    try {
      const answer = await api<{ telegram: AuthStatus['telegram'] }>('/telegram-signin/connect', 'POST', { id })
      const message = answer.telegram && notes[answer.telegram]
      if (message) setNote(message)
      else finish()
    } catch (error) {
      setNote(failureOf(error).message)
    }
    setConnecting(false)
  }

  const email = `/signin?challenge=${encodeURIComponent(challenge)}&method=email${status?.nickname ? `#nickname=${encodeURIComponent(status.nickname)}` : ''}`
  const fallback = <a className="text-button telegram-fallback" href={email}>{t('Use school email instead')}</a>
  const again = <Button variant="primary" disabled={seconds > 0} onClick={restart}>{t('Start again')}</Button>

  if (failure && leaving) return <div className="signin-methods telegram-step">
    <ErrorMessage>{failure.message}</ErrorMessage>
    <Button variant="primary" onClick={() => location.reload()}>{t('Try again')}</Button>
  </div>

  if (leaving) return <p role="status">{t('Signing in…')}</p>

  if (note) return <div className="signin-methods telegram-step">
    <p role="status">{t(note)}</p>
    <Button variant="primary" onClick={finish}>{t('Continue')}</Button>
  </div>

  if (offer) return <div className="signin-methods telegram-step">
    <p>{offer.username ? t('Connect Telegram @{telegram_username} to your 21ID?', { telegram_username: offer.username }) : t('Connect the Telegram account you used to your 21ID? It has no username.')}</p>
    <Button variant="primary" disabled={connecting} onClick={() => { void connect() }}>{t('Connect')}</Button>
    <Button disabled={connecting} onClick={finish}>{t('Not now')}</Button>
  </div>

  if (failure) return <div className="signin-methods telegram-step">
    {failure.wait ? <p className="notice" role="alert">{t('Too many attempts. Please wait {seconds} seconds.', { seconds })}</p>
      : <ErrorMessage>{failure.message}</ErrorMessage>}
    {failure.code === 'login_request_expired' ? <a className="button primary" href="/">{t('Open 21ID')}</a>
      : again}
    {fallback}
  </div>

  const ended = status && stopped[status.state]
  if (ended) return <div className="signin-methods telegram-step">
    <p className="notice" role="alert">{t(ended)}</p>
    {status.state === 'taken' ? <Button variant="primary" onClick={restart}>{t('Get a new link')}</Button> : again}
    {fallback}
  </div>

  if (status?.state === 'confirmed') {
    const nickname = status.nickname ?? ''
    const who = <p>{t('Nickname: {nickname}', { nickname })}<br />{status.telegram_username
      ? t('Telegram: @{telegram_username}', { telegram_username: status.telegram_username })
      : t('Your Telegram account has no username.')}</p>
    if (status.asked && !yes) return <div className="signin-methods telegram-step">
      <p><strong>{t('Is this you?')}</strong></p>
      {who}
      <Button variant="primary" onClick={() => setYes(true)}>{t('Yes, send the code')}</Button>
      <Button onClick={restart}>{t('No, start again')}</Button>
      {fallback}
    </div>
    return <div className="signin-methods telegram-step">
      {who}
      <EmailCode auto nickname={nickname} start={sendCode}
        verify={async (codeId, code, signal) => {
          result.current = await waitForSignIn(codeId, await api<AuthStatus>('/email/verify', 'POST', { id: codeId, code }), signal)
        }}
        complete={() => {
          const { telegram, telegram_username: username } = result.current ?? {}
          const message = telegram && notes[telegram]
          if (telegram !== 'offer' && !message) return finish()
          sessionStorage.removeItem(key)
          signedIn?.()
          if (message) setNote(message)
          else setOffer({ username })
        }} />
      <button type="button" className="text-button" onClick={restart}>{t('Start again')}</button>
    </div>
  }

  if (!attempt) return <p role="status">{t('Loading…')}</p>

  const waiting = status?.state !== 'opened'
  // Only ever a bot link: the kept attempt is read back from this tab's storage.
  const link = `https://t.me/${attempt.url.slice('https://t.me/'.length)}`
  return <div className="telegram-signin">
    <div className={waiting ? 'telegram-columns' : 'telegram-columns single'}>
      <div className="telegram-main">
        <p>{t('In Telegram, press the number {number}.', { number: attempt.number })}</p>
        <p className="telegram-number" aria-hidden>{attempt.number}</p>
        <a className="button primary" href={link} target="_blank" rel="noreferrer"><Send size={17} aria-hidden />{t('Open Telegram')}</a>
      </div>
      {waiting && <figure className="telegram-qr">
        <QRCodeSVG value={link} size={156} marginSize={2} title={t('Scan with your phone to open the 21ID bot.')} />
        <figcaption>{t('Scan with your phone to open the 21ID bot.')}</figcaption>
      </figure>}
    </div>
    <p className="telegram-status" role="status"><span className="telegram-pulse" aria-hidden />{t(waiting ? 'Waiting for Telegram…' : 'Continue in Telegram.')}</p>
    {waiting && <ul className="telegram-hints">
      <li>{t('Nothing happens? Install Telegram, or use school email.')}</li>
      <li>{t('Blocked the bot? Unblock it in Telegram and press Start.')}</li>
    </ul>}
    {fallback}
  </div>
}
