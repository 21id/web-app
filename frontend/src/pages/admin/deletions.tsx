import { useState } from 'react'
import { Trash2 } from 'lucide-react'
import { api } from '../../api'
import type { DeletionJob } from '../../api-deletion'
import { Button, Empty, Panel } from '../../components/ui'
import { formatDate } from '../../dates'
import { useLocale, useT } from '../../i18n'
import { Loaded, ReasonDialog, useAction, useResource } from './shared'
import '../account-data.css'

const states = { scheduled: 'Waiting', running: 'Deleting', done: 'Deleted' }
const sources = { student: 'Asked by the student', admin: 'Started by an administrator', restore: 'Repeated after a restore' }

export function Deletions({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const resource = useResource<{ items: DeletionJob[] }>('/admin/deletions', account)
  const action = useAction(resource.reload)
  const [asked, setAsked] = useState<{ job: DeletionJob; kind: 'cancel' | 'retry' }>()
  const date = (value?: string | null) => value ? formatDate(value, locale, { dateStyle: 'medium', timeStyle: 'short' }) : ''

  function submit(reason: string) {
    const { job, kind } = asked!
    setAsked(undefined)
    void action.run(async () => {
      if (kind === 'retry') await api(`/admin/deletions/${encodeURIComponent(job.id)}/retry`, 'POST', { reason }, account)
      else await api(`/admin/students/${encodeURIComponent(job.student_id!)}/deletion`, 'DELETE', { reason }, account)
      resource.reload()
    })
  }

  return <>
    {action.notice}
    <Loaded resource={resource}>{page => page.items.length ? <>{page.items.map(job => <Panel key={job.id} title={job.nickname ?? t('Deleted account')}
      action={<span className="chip">{t(states[job.state])}</span>}>
      <p className="muted">{[t(sources[job.source]), t('Requested {date}', { date: date(job.requested_at) }),
        job.completed_at ? t('Deleted on {date}', { date: date(job.completed_at) }) : job.scheduled_for && t('Due {date}', { date: date(job.scheduled_for) })].filter(Boolean).join(' · ')}</p>
      {job.waiting_for_bot && <p>{t('Waiting for the bot.')}</p>}
      {job.stuck && <p className="notice">{t('Unfinished more than a day after it was due.')}</p>}
      {job.error_code && job.state !== 'done' && <p className="muted">{t('Last error: {code}. Attempts: {count}.', { code: job.error_code, count: job.attempts ?? 0 })}</p>}
      {job.state !== 'done' && <div className="manage-actions">
        {job.state === 'scheduled' && job.student_id && <Button disabled={action.busy} onClick={() => setAsked({ job, kind: 'cancel' })}>{t('Cancel request')}</Button>}
        <Button disabled={action.busy} onClick={() => setAsked({ job, kind: 'retry' })}>{t('Retry')}</Button>
      </div>}
    </Panel>)}</> : <Panel><Empty icon={Trash2} title={t('No deletion requests')} /></Panel>}</Loaded>
    {asked && <ReasonDialog title={t(asked.kind === 'cancel' ? 'Cancel request' : 'Retry')} confirm={t(asked.kind === 'cancel' ? 'Cancel request' : 'Retry')} submit={submit} close={() => setAsked(undefined)} />}
  </>
}

/** A request that reached the operator another way, recorded on the student's page. */
export function StartDeletion({ account, id, nickname }: { account: string; id: string; nickname: string }) {
  const t = useT()
  const action = useAction()
  const [asking, setAsking] = useState(false)
  const [typed, setTyped] = useState('')
  const matches = typed.trim().toLowerCase() === nickname.toLowerCase()
  return <Panel title={t('Account deletion')}>
    <div><Button variant="danger" className="wrap" disabled={action.busy} onClick={() => { setTyped(''); setAsking(true) }}>{t('Start deletion (request received another way)')}</Button></div>
    <p><a className="text-button" href="/admin/settings/deletions">{t('Deletion requests')}</a></p>
    {action.notice}
    {asking && <ReasonDialog title={t('Delete account')} confirm={t('Delete in 7 days')} close={() => setAsking(false)}
      note={t('The account is erased after 7 days. The student gets an email and can cancel until then.')}
      submit={reason => {
        if (!matches) return
        setAsking(false)
        void action.run(() => api(`/admin/students/${encodeURIComponent(id)}/deletion`, 'POST', { reason, confirm: typed.trim() }, account))
      }}>
      <label>{t('Type the nickname {nickname} to confirm', { nickname })}<input required value={typed} autoComplete="off" onChange={event => setTyped(event.target.value)} /></label>
    </ReasonDialog>}
  </Panel>
}
