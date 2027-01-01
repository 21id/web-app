import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Fingerprint, KeyRound, Mail, Send } from 'lucide-react'
import { api, onConfirmIdentity, RequestError } from '../api'
import type { Student } from '../api'
import { useT } from '../i18n'
import { askPasskey, passkeysSupported } from '../pages/hardware'
import type { PasskeyOptions } from '../pages/hardware'
import { ApproveNumber } from './approve-number'
import { EmailCode } from './email-code'
import { Button, Dialog, ErrorMessage } from './ui'

type Method = 'email' | 'passkey' | 'push' | 'code'
type Sent = { id: string; number: number | null }
const POLL_MS = 2000

/** Asks for a fresh proof whenever a request needs one. The active account, its session and the page stay as they are. */
export function ConfirmIdentity({ student }: { student: Student }) {
  const [open, setOpen] = useState(false)
  const [action, setAction] = useState('account')
  // Requests refused together wait for the same answer.
  const pending = useRef<{ answer: Promise<boolean>; settle: (confirmed: boolean) => void }>(null)
  const finish = useCallback((confirmed: boolean) => {
    setOpen(false)
    pending.current?.settle(confirmed)
    pending.current = null
  }, [])
  useEffect(() => {
    const release = onConfirmIdentity(wanted => {
      if (!pending.current) {
        setAction(wanted ?? 'account')
        let settle!: (confirmed: boolean) => void
        const answer = new Promise<boolean>(resolve => { settle = resolve })
        pending.current = { answer, settle }
        setOpen(true)
      }
      return pending.current.answer
    })
    return () => { release(); finish(false) }
  }, [finish])
  return open && <ConfirmDialog student={student} action={action} finish={finish} />
}

function ConfirmDialog({ student, action, finish }: { student: Student; action: string; finish: (confirmed: boolean) => void }) {
  const t = useT()
  const [methods, setMethods] = useState<Method[]>()
  const [byEmail, setByEmail] = useState(false)
  const [error, setError] = useState('')
  const [wrongAccount, setWrongAccount] = useState(false)
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [sent, setSent] = useState<Sent>()
  const [typed, setTyped] = useState('')
  useEffect(() => {
    let active = true
    setError('')
    void api<{ methods: Method[] }>(`/me/reauth?action=${encodeURIComponent(action)}`, 'GET', undefined, student.id).then(row => {
      if (!active) return
      const possible = row.methods.filter(method => method !== 'passkey' || passkeysSupported())
      setMethods(possible)
      setByEmail(possible.length > 0 && possible.every(method => method === 'email'))
    }).catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [student.id, action, attempt])

  // A push waits for the tap in Telegram.
  useEffect(() => {
    if (!sent?.number) return
    let active = true
    const timer = window.setTimeout(async () => {
      try {
        const answer = await api<{ state: string }>('/me/reauth/telegram/status', 'POST', { id: sent.id, action }, student.id)
        if (!active) return
        if (answer.state === 'approved') finish(true)
        else if (answer.state === 'pending') setSent({ ...sent })
        else { setSent(undefined); setError(t('It was not approved. Try again.')) }
      } catch (reason) {
        if (active) { setSent(undefined); setError((reason as Error).message) }
      }
    }, POLL_MS)
    return () => { active = false; window.clearTimeout(timer) }
  }, [sent, action, student.id, finish, t])

  async function send(method: 'push' | 'code') {
    setBusy(true)
    setError('')
    try {
      setTyped('')
      setSent(await api<Sent>('/me/reauth/telegram/start', 'POST', { action, method }, student.id))
    } catch (reason) {
      setError((reason as Error).message)
    }
    setBusy(false)
  }
  async function check(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const answer = await api<{ state: string }>('/me/reauth/telegram/code', 'POST', { id: sent!.id, action, code: typed }, student.id)
      if (answer.state === 'approved') return finish(true)
      setError(t('That code did not work.'))
      if (answer.state !== 'pending') setSent(undefined)
    } catch (reason) {
      setError((reason as Error).message)
    }
    setBusy(false)
  }

  async function prove(work: () => Promise<unknown>) {
    setBusy(true)
    setError('')
    setWrongAccount(false)
    try {
      await work()
      finish(true)
    } catch (reason) {
      if (reason instanceof RequestError && reason.code === 'reauth_wrong_account') setWrongAccount(true)
      else setError((reason as Error).message)
      setBusy(false)
    }
  }
  const passkey = () => prove(async () => {
    const { ceremony, publicKey } = await api<PasskeyOptions>('/me/reauth/passkey/options', 'POST', undefined, student.id)
    await api('/me/reauth/passkey/verify', 'POST', { ceremony, credential: await askPasskey('login', publicKey) }, student.id)
  })

  return <Dialog title={t('Confirm it’s you')} className="confirm-identity" close={() => finish(false)}>
    <p className="muted">{t('This action needs a fresh confirmation that you are {name}. You stay signed in and come back to it.', { name: student.nickname })}</p>
    {wrongAccount && <ErrorMessage>{t('That belongs to another account. Confirm as {name}.', { name: student.nickname })}</ErrorMessage>}
    <ErrorMessage>{error}</ErrorMessage>
    {sent?.number ? <ApproveNumber number={sent.number} />
      : sent ? <form className="form" onSubmit={event => { void check(event) }}>
        <label>{t('Code from the 21ID bot')}<input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required value={typed} onChange={event => setTyped(event.target.value.trim())} /></label>
        <Button type="submit" variant="primary" disabled={busy}>{t('Verify code')}</Button>
      </form>
      : !methods ? error ? <Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button> : <p role="status" className="muted">{t('Loading…')}</p>
      : !methods.length ? <p>{t('There is no way to confirm here. Connect Telegram or add a passkey in Security.')}</p>
      : byEmail ? <>
        <EmailCode nickname={student.nickname} start={() => api('/me/reauth/email/start', 'POST', undefined, student.id)}
          verify={(id, code) => api('/me/reauth/email/verify', 'POST', { id, code }, student.id)} complete={() => finish(true)} />
        {methods.length > 1 && <button type="button" className="text-button" onClick={() => setByEmail(false)}>{t('Other ways')}</button>}
      </>
      : <div className="signin-methods">
        {methods.includes('push') && <Button icon={Send} variant="primary" disabled={busy} onClick={() => { void send('push') }}>{t('Approve in Telegram')}</Button>}
        {methods.includes('code') && <Button icon={KeyRound} disabled={busy} onClick={() => { void send('code') }}>{t('Code from the 21ID bot')}</Button>}
        {methods.includes('passkey') && <Button icon={Fingerprint} disabled={busy} onClick={() => { void passkey() }}>{t('Confirm with a passkey')}</Button>}
        {methods.includes('email') && <Button icon={Mail} disabled={busy} onClick={() => { setError(''); setWrongAccount(false); setByEmail(true) }}>{t('Code by school email')}</Button>}
      </div>}
    {sent && methods && methods.length > 1 && <button type="button" className="text-button" onClick={() => { setSent(undefined); setError('') }}>{t('Other ways')}</button>}
  </Dialog>
}
