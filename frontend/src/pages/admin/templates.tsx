import { useState } from 'react'
import { BellRing } from 'lucide-react'
import { api } from '../../api'
import { Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { Loaded, Pager, useAction, useRefreshCounts, useResource } from './shared'

type Template = { id: string; app_id: string; app_name?: string; text: string; fields: Record<string, unknown>; status: 'pending' | 'approved' | 'rejected' | 'revoked'; revision?: string | null }
const pageSize = 100

export function AppNotificationReview({ account }: { account: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [status, setStatus] = useState<'pending' | 'approved'>('pending')
  const [after, setAfter] = useState<string[]>([])
  const cursor = after.at(-1)
  const resource = useResource<Template[]>(`/admin/notification-templates?status=${status}${cursor ? '&after=' + encodeURIComponent(cursor) : ''}`, account)
  const state = useAction(resource.reload)
  const confirm = useConfirm()
  const decide = (row: Template, decision: 'approve' | 'reject' | 'revoke') => {
    const send = () => {
      void state.run(async () => {
        await api(`/admin/notification-templates/${encodeURIComponent(row.id)}/${decision}`, 'POST', { revision: row.revision ?? null }, account)
        resource.reload()
        refresh()
      })
    }
    if (decision === 'approve') send()
    else confirm.ask(t(decision === 'reject' ? 'Reject the notification templates of {name}?' : 'Revoke approval of the notification templates of {name}?', { name: row.app_name || row.app_id }), send)
  }
  return <Panel title={t('Application notification review')}>
    <div className="manage-actions">
      {(['pending', 'approved'] as const).map(value => <button key={value} type="button" aria-pressed={status === value} onClick={() => { setStatus(value); setAfter([]) }}><span className="cap">{t(value)}</span></button>)}
    </div>
    {state.notice}
    <Loaded resource={resource}>{rows => <>
      {rows.map(row => <section className="manage-block" key={row.id}>
        <h3>{row.app_name || row.app_id}</h3>
        <p className="muted">{t('Template')} <code>{row.id}</code> · {t(row.status)}</p>
        <pre className="manage-pre">{row.text}</pre>
        <pre className="manage-pre">{JSON.stringify(row.fields, null, 2)}</pre>
        <div className="manage-actions">
          {row.status === 'pending' && <>
            <Button variant="primary" disabled={state.busy} onClick={() => decide(row, 'approve')}>{t('Approve')}</Button>
            <Button variant="danger" disabled={state.busy} onClick={() => decide(row, 'reject')}>{t('Reject')}</Button>
          </>}
          {row.status === 'approved' && <Button variant="danger" disabled={state.busy} onClick={() => decide(row, 'revoke')}>{t('Revoke approval')}</Button>}
        </div>
      </section>)}
      {!rows.length && <Empty icon={BellRing} title={t('Nothing to review.')} />}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={rows.length === pageSize ? () => setAfter([...after, rows[rows.length - 1].id]) : undefined} />
    </>}</Loaded>
    {confirm.dialog}
  </Panel>
}
