import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Ban, Bell, MessageCircle, Phone, Send, UserPlus } from 'lucide-react'
import { api, RequestError } from '../api'
import { useT } from '../i18n'
import { Avatar, Button, Dialog, ErrorMessage, Panel, useTitle } from '../components/ui'
import { settingsHref } from '../settings-routes'
import { PublicModule } from './public-profile'
import type { Module } from './public-profile'
import { parallelNames } from './directory'
import './student.css'

export interface StudentDetails {
  nickname: string
  name: string | null
  photo_url: string | null
  campus: string | null
  wave: string | null
  parallel: string | null
  tribe: string | null
  contacts: { telegram: string | null; phone: string | null; other: { label: string; value: string }[] }
  profile_modules?: Module[] | null
  can_notify: boolean
  can_request_contact: boolean
}
type Kind = 'notify' | 'request_contact' | 'share_contact'
const actions: { kind: Kind; label: string; done: string; icon: typeof Bell; allowed: (student: StudentDetails) => boolean }[] = [
  { kind: 'notify', label: 'Notify', done: 'Notification sent.', icon: Bell, allowed: student => student.can_notify },
  { kind: 'request_contact', label: 'Ask for contact', done: 'Contact request sent.', icon: UserPlus, allowed: student => student.can_request_contact },
  // Sharing is refused by the server exactly when messaging is.
  { kind: 'share_contact', label: 'Share my contact', done: 'Your contact is on its way.', icon: Send, allowed: student => student.can_notify || student.can_request_contact },
]

const telegramUrl = (username: string) => /^@?[A-Za-z0-9_]{4,32}$/.test(username) ? `https://t.me/${username.replace(/^@/, '')}` : ''

export function StudentCard({ student }: { student: StudentDetails }) {
  const t = useT()
  const { telegram, phone, other } = student.contacts
  const facts = [['Campus', student.campus], ['Wave', student.wave], ['Tribe', student.tribe], ['Program', student.parallel && t(parallelNames[student.parallel] ?? student.parallel)]] as const
  return <>
    <header className="student-identity">
      <Avatar url={student.photo_url ?? undefined} nickname={student.nickname} />
      <h1>{student.name || student.nickname}</h1>
      {student.name && <p className="muted">{student.nickname}</p>}
    </header>
    <Panel>
      <dl className="student-facts">{facts.map(([label, value]) => value ? <div key={label}><dt>{t(label)}</dt><dd>{value}</dd></div> : null)}</dl>
    </Panel>
    <Panel title={t('Contacts')}>
      {telegram || phone || other.length ? <ul className="student-contacts">
        {telegram && <li><MessageCircle size={18} aria-hidden /><span>Telegram</span>{telegramUrl(telegram) ? <a href={telegramUrl(telegram)} target="_blank" rel="noopener noreferrer">@{telegram.replace(/^@/, '')}</a> : <strong>{telegram}</strong>}</li>}
        {phone && <li><Phone size={18} aria-hidden /><span>{t('Phone')}</span><a href={`tel:${phone.replace(/[^+\d]/g, '')}`}>{phone}</a></li>}
        {other.map((contact, index) => <li key={index}><span>{contact.label}</span><strong>{contact.value}</strong></li>)}
      </ul> : <p className="muted">{t('No contacts are visible to you yet.')}</p>}
    </Panel>
  </>
}

/** Above the buttons: on a phone anything below them is behind the navigation bar. */
export function ActionFeedback({ status, error, code }: { status: string; error: string; code?: string }) {
  const t = useT()
  return <div className="student-feedback">
    <p role="status" className="student-status">{status && t(status)}</p>
    {error && <div className="notice" role="alert"><p>{t(error)}</p>{code === 'nothing_to_share' && <p><a href={settingsHref('profile') + '#contacts'}>{t('Open contacts')}</a></p>}</div>}
  </div>
}

export function StudentPage({ account, nickname }: { account: string; nickname: string }) {
  const t = useT()
  const [student, setStudent] = useState<StudentDetails>()
  const [missing, setMissing] = useState(false)
  const [error, setError] = useState('')
  const [code, setCode] = useState<string>()
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const operation = useRef(false)
  useTitle(student?.name || nickname)
  const own = `/students/${encodeURIComponent(nickname)}`

  useEffect(() => {
    let active = true
    setError('')
    setMissing(false)
    void api<StudentDetails>(own, 'GET', undefined, account).then(value => { if (active) setStudent(value) }).catch((reason: Error) => {
      if (!active) return
      if (reason instanceof RequestError && reason.status === 404) setMissing(true)
      else setError(reason.message)
    })
    return () => { active = false }
  }, [own, account, attempt])

  async function run(request: () => Promise<unknown>, done: string) {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    setStatus('')
    try {
      await request()
      setStatus(done)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Request failed. Please try again.')
      setCode(reason instanceof RequestError ? reason.code : undefined)
    } finally {
      operation.current = false
      setBusy(false)
    }
  }

  return <div className="student-page">
    <a className="back-link" href="/search"><ArrowLeft size={17} aria-hidden />{t('Search')}</a>
    {missing ? <Panel><h1>{t('Student not found')}</h1><p className="muted">{t('Check the nickname. Only verified students appear in search.')}</p></Panel> : <>
      {!student && !error && <p role="status" className="muted">{t('Loading profile…')}</p>}
      {student && <>
        <StudentCard student={student} />
        {(student.can_notify || student.can_request_contact) && <p className="muted">{t('Each button sends {nickname} one Telegram message from the bot with your nickname, wave and campus.', { nickname })}</p>}
        <ActionFeedback status={status} error={error} code={code} />
        <div className="student-actions">
          {actions.filter(action => action.allowed(student)).map((action, index) => <Button key={action.kind} icon={action.icon} variant={index === 0 ? 'primary' : 'secondary'} disabled={busy}
            onClick={() => { void run(() => api(`${own}/actions`, 'POST', { kind: action.kind }, account), action.done) }}>{t(action.label)}</Button>)}
          <Button icon={Ban} variant="danger" disabled={busy} onClick={() => setConfirming(true)}>{t('Block')}</Button>
        </div>
        {!student.can_notify && !student.can_request_contact && <p className="muted">{t('You can’t send messages to this student.')}</p>}
      </>}
      {!student && <ErrorMessage>{error}</ErrorMessage>}
      {!student && error && <Button onClick={() => setAttempt(value => value + 1)}>{t('Retry')}</Button>}
      {student?.profile_modules?.filter(module => module.type !== 'stats').map(module => <PublicModule key={module.type} module={module} preview={false} />)}
    </>}
    {confirming && <Dialog title={t('Block {nickname}?', { nickname })} close={() => setConfirming(false)}>
      <p className="muted">{t('They won’t be able to message you or see your contacts. To report a message, use the button under it in the bot.')}</p>
      <div className="student-actions">
        <Button variant="danger" icon={Ban} disabled={busy} onClick={() => {
          setConfirming(false)
          void run(async () => { await api('/me/blocks', 'POST', { nickname }, account); setAttempt(value => value + 1) }, 'Student blocked.')
        }}>{t('Block')}</Button>
        <Button onClick={() => setConfirming(false)}>{t('Cancel')}</Button>
      </div>
    </Dialog>}
  </div>
}
