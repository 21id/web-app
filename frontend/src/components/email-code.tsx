import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { nicknamePattern, RequestError } from '../api'
import { useT } from '../i18n'
import { Button, ErrorMessage } from './ui'

export function NicknameField({ value, change }: { value: string; change: (nickname: string) => void }) {
  const t = useT()
  return <label>{t('School 21 nickname')}<input required pattern={nicknamePattern} maxLength={8} autoComplete="username" autoCapitalize="none" spellCheck={false} value={value} onChange={event => change(event.target.value)} /></label>
}

/** The server sends one code a minute to a nickname. */
const sendInterval = 60

function useCountdown() {
  const [until, setUntil] = useState(0)
  const [now, setNow] = useState(Date.now)
  const left = Math.max(0, Math.ceil((until - now) / 1000))
  const running = left > 0
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(timer)
  }, [running])
  return {
    left,
    set: (seconds: number) => { const start = Date.now(); setNow(start); setUntil(start + seconds * 1000) },
  }
}

const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`

interface Problem { message: string; count?: number; /** Only a new code helps. */ spent?: boolean }

function codeProblem(error: unknown): Problem {
  if (!(error instanceof RequestError)) return { message: error instanceof Error ? error.message : 'Sign-in failed. Try again.' }
  if (error.code === 'email_code_invalid') {
    const count = Number(error.body?.attempts_left)
    return count > 0 ? { message: 'Wrong code. Tries left: {count}.', count } : { message: 'No tries left. Request a new code.', spent: true }
  }
  if (error.code === 'email_code_expired') return { message: 'This code no longer works. Request a new one.', spent: true }
  return { message: error.message, spent: error.status === 410 }
}

/** Staff nicknames have a prefix with an underscore, which no School 21 login can have. */
export const hasSchoolEmail = (nickname: string) => !/^(adm|sup)_/i.test(nickname)

interface EmailCodeProps {
  nickname: string
  editable?: boolean
  /** Send the first code without a click. */
  auto?: boolean
  /** What entering the code does, when that is more than proving the address; shown as a destructive button. */
  action?: string
  start: (nickname: string) => Promise<{ id: string; demo_code?: string }>
  verify: (id: string, code: string, signal: AbortSignal) => Promise<unknown>
  complete: () => void | Promise<void>
}

/** Sends a code to the student's school address and checks it. What the code proves is up to `start` and `verify`. */
export function EmailCode(props: EmailCodeProps) {
  const t = useT()
  return props.editable || hasSchoolEmail(props.nickname) ? <CodeForm {...props} />
    : <p className="muted" role="status">{t('This account has no school email, so no code can be sent.')}</p>
}

function CodeForm({ nickname: initial, editable = false, auto = false, action, start, verify, complete }: EmailCodeProps) {
  const t = useT()
  const [nickname, setNickname] = useState(initial)
  const [challenge, setChallenge] = useState<{ id: string; demo_code?: string }>()
  const [code, setCode] = useState('')
  const [problem, setProblem] = useState<Problem>()
  const [busy, setBusy] = useState(false)
  const wait = useCountdown()
  const operation = useRef<AbortController>(null)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => () => operation.current?.abort(), [])

  async function run(work: (signal: AbortSignal) => Promise<void>) {
    if (operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setBusy(true)
    try {
      await work(controller.signal)
    } finally {
      operation.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const send = () => run(async () => {
    setProblem(undefined)
    try {
      setChallenge(await start(nickname))
      setCode('')
      wait.set(sendInterval)
    } catch (error) {
      const seconds = error instanceof RequestError ? Number(error.body?.retry_after) : 0
      if (seconds > 0) wait.set(seconds)
      // A code that ran out stays that way until another one is sent.
      setProblem(previous => ({ ...codeProblem(error), spent: previous?.spent }))
    }
  })

  const check = (id: string) => run(async signal => {
    setProblem(undefined)
    try {
      await verify(id, code.trim(), signal)
      if (!signal.aborted) await complete()
    } catch (error) {
      setProblem(codeProblem(error))
      setCode('')
      field.current?.focus()
    }
  })

  const first = useRef(auto ? send : undefined)
  useEffect(() => { void first.current?.() }, [])

  const spent = Boolean(challenge && problem?.spent)
  const address = <strong>{nickname || '…'}@student.21-school.ru</strong>
  const waiting = wait.left > 0 && t('New code in {time}', { time: clock(wait.left) })

  return <form className="form signin-form" onSubmit={(event: FormEvent) => {
    event.preventDefault()
    void (challenge && !spent ? check(challenge.id) : send())
  }}>
    {!challenge ? <>
      {editable && <NicknameField value={nickname} change={value => { setNickname(value); wait.set(0) }} />}
      <p>{t('We’ll send a 6-digit code to')} {address}</p>
    </> : !spent && <>
      <p>{t('Enter the code sent to')} {address}.</p>
      {challenge.demo_code && <p>{t('Local demo code')} <strong>{challenge.demo_code}</strong></p>}
      <label>{t('Verification code')}<input ref={field} className="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus spellCheck={false} value={code} onChange={event => setCode(event.target.value)} /></label>
    </>}
    {problem && <ErrorMessage>{t(problem.message, problem.count === undefined ? undefined : { count: problem.count })}</ErrorMessage>}
    {challenge && !spent
      ? <>
        <Button variant={action ? 'danger' : 'primary'} type="submit" disabled={busy}>{busy ? t('Please wait…') : action ?? t('Verify code')}</Button>
        <button className="text-button" type="button" disabled={busy || wait.left > 0} onClick={() => { void send() }}>{waiting || t('Request a new code')}</button>
      </>
      : <Button variant={waiting ? 'secondary' : 'primary'} type="submit" disabled={busy || wait.left > 0}>{busy ? t('Please wait…') : waiting || (challenge ? t('Request a new code') : t('Send code'))}</Button>}
    {challenge && editable && <button className="text-button" type="button" disabled={busy} onClick={() => { setChallenge(undefined); setProblem(undefined) }}>{t('Use another nickname')}</button>}
  </form>
}
