import { useEffect, useRef, useState } from 'react'
import { Eye, EyeOff, KeyRound, Mail, Send } from 'lucide-react'
import { api } from '../../api'
import type { Invitation, InvitationMail, SignInCode, StudentDetails } from '../../api-admin'
import { Button, Dialog, Empty, Panel, Row } from '../../components/ui'
import { useConfirm } from '../../components/use-confirm'
import { useT } from '../../i18n'
import { studentPath } from './student-edit'
import { Failure, Loaded, useAction, useResource, when } from './shared'

const statusNames = { none: 'Not invited', active: 'Invitation active', expired: 'Invitation expired', accepted: 'Invitation accepted' } as const
const mailNames = { queued: 'Queued', sent: 'Sent', failed: 'Failed' } as const
const purposes: Record<SignInCode['purpose'], string> = {
  migration: 'Moving to another Telegram account',
  registration: 'Registration',
  mass_invite: 'Registration through a group invite link',
  website_sign_in: 'Website sign-in',
  sso_sign_in: 'Sign-in to another service',
}

/** Keeps a letter from loading anything remote: opening it must not tell a host who looked. */
const letterPolicy = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">`

function Letter({ account, id, mail, close }: { account: string; id: string; mail: InvitationMail; close: () => void }) {
  const t = useT()
  const letter = useResource<{ subject: string; html: string }>(studentPath(id, `invitation/letters/${encodeURIComponent(mail.id)}`), account)
  return <Dialog title={mail.subject} close={close} className="letter-dialog">
    {/* An empty sandbox: the letter cannot run scripts, submit forms or open links. */}
    <Loaded resource={letter}>{({ html }) => <iframe className="letter" title={t('Invitation letter')} sandbox="" srcDoc={letterPolicy + html} />}</Loaded>
  </Dialog>
}

function InvitationPanel({ account, student }: { account: string; student: StudentDetails }) {
  const t = useT()
  const resource = useResource<Invitation>(studentPath(student.id, 'invitation'), account)
  const action = useAction()
  const confirm = useConfirm()
  const [open, setOpen] = useState<InvitationMail>()
  const [queued, setQueued] = useState(false)
  const resend = () => confirm.ask(t('Send a new invitation letter to {name}? The link in earlier letters stops working.', { name: student.nickname }), () => {
    setQueued(false)
    void action.run(async () => {
      await api(studentPath(student.id, 'invitation/resend'), 'POST', undefined, account)
      setQueued(true)
      resource.reload()
    })
  })
  return <Loaded resource={resource}>{data => <Panel title={t('Invitation')}>
    <dl className="management-pairs">
      <div><dt>{t('Status')}</dt><dd>{t(statusNames[data.status])}</dd></div>
      {data.expires_at && <div><dt>{t(data.status === 'expired' ? 'Expired' : 'Valid until')}</dt><dd>{when(data.expires_at)}</dd></div>}
      {data.inviter && <div><dt>{t('Invited by')}</dt><dd className="mono">{data.inviter}</dd></div>}
    </dl>
    {!student.verified && data.status !== 'accepted' && <div className="editor-actions">
      <Button icon={Send} disabled={action.busy} onClick={resend}>{t(data.status === 'none' ? 'Send invitation' : 'Resend invitation')}</Button>
      <Button disabled={action.busy} onClick={resource.reload}>{t('Refresh')}</Button>
    </div>}
    {queued && <p className="chip verified" role="status">{t('Queued. The bot sends the letter shortly.')}</p>}
    {action.error !== undefined && <Failure error={action.error} />}
    <h3>{t('Letters')}</h3>
    {data.messages.length ? <ul className="item-list">{data.messages.map(mail => <Row key={mail.id} icon={Mail} title={mail.subject}
      detail={[t(mailNames[mail.status]), mail.error_code, when(mail.sent_at ?? mail.created_at)].filter(Boolean).join(' · ')}>
      {mail.has_letter && <Button icon={Eye} onClick={() => setOpen(mail)}>{t('View letter')}</Button>}
    </Row>)}</ul> : <p className="muted">{t('No letters in the last 30 days.')}</p>}
    {open && <Letter account={account} id={student.id} mail={open} close={() => setOpen(undefined)} />}
    {confirm.dialog}
  </Panel>}</Loaded>
}

/** Codes are asked for on a click, kept only here, and dropped as soon as the admin looks away. */
function Codes({ account, id }: { account: string; id: string }) {
  const t = useT()
  const action = useAction()
  const [codes, setCodes] = useState<SignInCode[]>()
  // Counts the times the page was hidden, so an answer to an earlier request is dropped.
  const hidden = useRef(0)
  useEffect(() => {
    const hide = () => {
      if (document.visibilityState !== 'hidden') return
      hidden.current += 1
      setCodes(undefined)
    }
    document.addEventListener('visibilitychange', hide)
    return () => document.removeEventListener('visibilitychange', hide)
  }, [])
  const view = () => void action.run(async () => {
    const before = hidden.current
    const { items } = await api<{ items: SignInCode[] }>(studentPath(id, 'otp-codes/view'), 'POST', undefined, account)
    if (before === hidden.current && document.visibilityState !== 'hidden') setCodes(items)
  })
  return <Panel title={t('Sign-in codes')}>
    <p className="muted">{t('Codes waiting to be entered. Showing them is recorded in the audit log.')}</p>
    {codes && (codes.length ? <ul className="item-list">{codes.map((code, index) => <Row key={index} icon={KeyRound} title={t(purposes[code.purpose])}
      detail={t('Expires {date}', { date: when(code.expires_at) })}>
      {code.hashed ? <span className="chip">{t('Stored as a hash, cannot be shown')}</span> : <code className="sign-in-code">{code.code}</code>}
    </Row>)}</ul> : <Empty icon={KeyRound} title={t('No codes are waiting.')} />)}
    <div className="editor-actions">
      <Button icon={Eye} disabled={action.busy} onClick={view}>{t('Show sign-in codes')}</Button>
      {codes && <Button icon={EyeOff} onClick={() => setCodes(undefined)}>{t('Hide codes')}</Button>}
    </div>
    {action.error !== undefined && <Failure error={action.error} />}
  </Panel>
}

export function InvitationAndCodes({ account, student }: { account: string; student: StudentDetails }) {
  return <>
    <InvitationPanel account={account} student={student} />
    <Codes account={account} id={student.id} />
  </>
}
