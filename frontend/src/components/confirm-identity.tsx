import { useCallback, useEffect, useRef, useState } from 'react'
import { Fingerprint, Mail } from 'lucide-react'
import { api, onConfirmIdentity, RequestError } from '../api'
import type { Student } from '../api'
import { TelegramLogin } from '../auth'
import { useT } from '../i18n'
import { askPasskey, passkeysSupported } from '../pages/hardware'
import type { PasskeyOptions } from '../pages/hardware'
import { EmailCode } from './email-code'
import { Button, Dialog, ErrorMessage } from './ui'

type Method = 'email' | 'passkey' | 'telegram'

/** Asks for a fresh proof whenever a request needs one. The active account, its session and the page stay as they are. */
export function ConfirmIdentity({ student }: { student: Student }) {
  const [open, setOpen] = useState(false)
  // Requests refused together wait for the same answer.
  const pending = useRef<{ answer: Promise<boolean>; settle: (confirmed: boolean) => void }>(null)
  const finish = useCallback((confirmed: boolean) => {
    setOpen(false)
    pending.current?.settle(confirmed)
    pending.current = null
  }, [])
  useEffect(() => {
    const release = onConfirmIdentity(() => {
      if (!pending.current) {
        let settle!: (confirmed: boolean) => void
        const answer = new Promise<boolean>(resolve => { settle = resolve })
        pending.current = { answer, settle }
        setOpen(true)
      }
      return pending.current.answer
    })
    return () => { release(); finish(false) }
  }, [finish])
  return open && <ConfirmDialog student={student} finish={finish} />
}

function ConfirmDialog({ student, finish }: { student: Student; finish: (confirmed: boolean) => void }) {
  const t = useT()
  const [methods, setMethods] = useState<Method[]>()
  const [byEmail, setByEmail] = useState(false)
  const [error, setError] = useState('')
  const [wrongAccount, setWrongAccount] = useState(false)
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const staff = Boolean(student.account_type)
  useEffect(() => {
    let active = true
    setError('')
    void api<{ methods: Method[] }>('/me/reauth', 'GET', undefined, student.id).then(row => {
      if (!active) return
      // Launch data of a Mini App is used up by opening it, and Telegram blocks the sign-in window there.
      const possible = row.methods.filter(method => method === 'telegram' ? !window.Telegram?.WebApp?.initData : method === 'passkey' ? passkeysSupported() : !staff)
      setMethods(possible)
      setByEmail(possible.length > 0 && possible.every(method => method === 'email'))
    }).catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [student.id, staff, attempt])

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
  const telegram = useCallback((user: Record<string, unknown>) => api('/me/reauth/telegram', 'POST', { telegram: user }, student.id), [student.id])

  return <Dialog title={t('Confirm it’s you')} className="confirm-identity" close={() => finish(false)}>
    <p className="muted">{t('This action needs a fresh confirmation that you are {name}. You stay signed in and come back to it.', { name: student.nickname })}</p>
    {wrongAccount && <ErrorMessage>{t('That belongs to another account. Confirm as {name}.', { name: student.nickname })}</ErrorMessage>}
    <ErrorMessage>{error}</ErrorMessage>
    {!methods ? error ? <Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button> : <p role="status" className="muted">{t('Loading…')}</p>
      : !methods.length ? <p>{t('This account has no school email, so no code can be sent.')} {t('Open 21ID in a browser and confirm with Telegram or a passkey.')}</p>
      : byEmail ? <>
        <EmailCode nickname={student.nickname} start={() => api('/me/reauth/email/start', 'POST', undefined, student.id)}
          verify={(id, code) => api('/me/reauth/email/verify', 'POST', { id, code }, student.id)} complete={() => finish(true)} />
        {methods.length > 1 && <button type="button" className="text-button" onClick={() => setByEmail(false)}>{t('Other ways')}</button>}
      </>
      : <div className="signin-methods">
        {methods.includes('passkey') && <Button icon={Fingerprint} disabled={busy} onClick={() => { void passkey() }}>{t('Confirm with a passkey')}</Button>}
        {methods.includes('telegram') && <TelegramLogin label={t('Confirm with Telegram')} disabled={busy} signIn={user => prove(() => telegram(user))} />}
        {methods.includes('email') && <Button icon={Mail} disabled={busy} onClick={() => { setError(''); setWrongAccount(false); setByEmail(true) }}>{t('Code by school email')}</Button>}
      </div>}
  </Dialog>
}
