import { useState } from 'react'
import { BellRing } from 'lucide-react'
import { api } from '../../api'
import { apiPath } from '../../api-admin'
import type { CursorPage } from '../../api-admin'
import type { AppTemplate, TemplateField } from '../../api-admin-apps'
import { TemplateForm } from '../../components/template-form'
import { Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Loaded, Pager, ReasonDialog, useAction, useResource, when } from './shared'

const statuses = ['pending', 'approved', 'rejected', 'revoked'] as const
const statusNames = { pending: 'Pending review', approved: 'Approved', rejected: 'Rejected', revoked: 'Approval withdrawn' }

/** What an app may put into a field, in words. */
export function FieldRules({ fields }: { fields: Record<string, TemplateField> }) {
  const t = useT()
  const rule = ({ type, max_length, minimum, maximum }: TemplateField) => type === 'string' ? t('Text, at most {count} characters', { count: max_length ?? 200 })
    : type === 'boolean' ? t('Yes or no')
    : t(type === 'integer' ? 'Whole number from {from} to {to}' : 'Number from {from} to {to}', { from: minimum ?? -1000000, to: maximum ?? 1000000 })
  const rows = Object.entries(fields)
  if (!rows.length) return <p className="muted">{t('No fields: every student gets the same text.')}</p>
  return <dl className="management-pairs">{rows.map(([name, field]) => <div key={name}><dt><code className="manage-code">{name}</code></dt><dd>{rule(field)}</dd></div>)}</dl>
}

/** Every text an app may send, with its whole review, and a way to write one for the app. */
export function AppTemplates({ account, app, approved, done }: { account: string; app: string; approved: boolean; done: () => void }) {
  const t = useT()
  const [status, setStatus] = useState<typeof statuses[number] | ''>('')
  const [after, setAfter] = useState<string[]>([])
  const [ask, setAsk] = useState<{ row: AppTemplate; decision: 'reject' | 'revoke' }>()
  const path = `/admin/apps/${encodeURIComponent(app)}/templates`
  const resource = useResource<CursorPage<AppTemplate>>(apiPath(path, { status }, after), account)
  const state = useAction(resource.reload)
  const run = async (work: () => Promise<unknown>) => {
    if (!await state.run(work)) return false
    resource.reload()
    done()
    return true
  }
  const decide = (row: AppTemplate, decision: 'approve' | 'reject' | 'revoke', reason = '') => {
    setAsk(undefined)
    void run(() => api(`/admin/notification-templates/${encodeURIComponent(row.id)}/${decision}`, 'POST', { revision: row.revision, ...(reason && { reason }) }, account))
  }
  return <Panel title={t('Message texts')}>
    <p className="muted">{t('The app can send only approved texts. It fills in the fields; the rest never changes.')}</p>
    <div className="manage-actions">
      {(['', ...statuses] as const).map(value => <button key={value} type="button" aria-pressed={status === value} onClick={() => { setStatus(value); setAfter([]) }}>{t(value ? statusNames[value] : 'All')}</button>)}
    </div>
    {state.notice}
    <Loaded resource={resource}>{page => <>
      {page.items.map(row => <section className="manage-block" key={row.id}>
        <div className="action-head"><span className={`chip ${row.status === 'approved' ? 'verified' : row.status === 'pending' ? 'sensitive' : 'danger-chip'}`}>{t(statusNames[row.status])}</span>
          {row.created_by_admin && <span className="chip">{t('Written by an administrator')}</span>}
          {row.replaces && <span className="chip">{t('Corrects an earlier text')}</span>}</div>
        <pre className="manage-pre">{row.text}</pre>
        <FieldRules fields={row.fields} />
        <p className="muted">{[
          row.created_at && t('Sent {date}', { date: when(row.created_at) }),
          row.reviewed_at && (row.reviewed_by ? t('Decided {date} by {name}', { date: when(row.reviewed_at), name: row.reviewed_by }) : t('Decided {date}', { date: when(row.reviewed_at) })),
        ].filter(Boolean).join(' · ')}</p>
        {row.review_reason && <p>{t('Reason')}: {row.review_reason}</p>}
        {!row.review_reason && (row.status === 'rejected' || row.status === 'revoked') && <p className="muted">{t('No reason was recorded.')}</p>}
        <div className="manage-actions">
          {row.status === 'pending' && <>
            <Button variant="primary" disabled={state.busy} onClick={() => decide(row, 'approve')}>{t('Approve')}</Button>
            <Button variant="danger" disabled={state.busy} onClick={() => setAsk({ row, decision: 'reject' })}>{t('Reject')}</Button>
          </>}
          {row.status === 'approved' && <Button variant="danger" disabled={state.busy} onClick={() => setAsk({ row, decision: 'revoke' })}>{t('Revoke approval')}</Button>}
        </div>
      </section>)}
      {!page.items.length && <Empty icon={BellRing} title={t('No texts here.')} />}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
    {approved && <details><summary>{t('Write a text for this app')}</summary>
      <p className="muted">{t('It is approved at once, and the developer sees it with your reason. Put fields in double braces, for example {example}.', { example: '{{event_name}}' })}</p>
      <TemplateForm busy={state.busy} label={t('Save and approve')} submit={(content, form) => run(() => api(path, 'POST', { ...content, reason: String(form.get('reason')).trim() }, account))}>
        <label>{t('Why the app needs this text')}<textarea name="reason" required minLength={4} maxLength={240} /></label>
      </TemplateForm>
    </details>}
    {ask && <ReasonDialog title={t(ask.decision === 'reject' ? 'Reject this text?' : 'Withdraw the approval of this text?')} note={t('The developer sees the reason, but not your name.')} confirm={t(ask.decision === 'reject' ? 'Reject' : 'Revoke approval')}
      submit={reason => decide(ask.row, ask.decision, reason)} close={() => setAsk(undefined)} />}
  </Panel>
}
