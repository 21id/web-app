import { useState } from 'react'
import { Check, X } from 'lucide-react'
import { api } from '../../api'
import { Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Loaded, useAction, useResource, when } from './shared'

export type DeviceRelease = { number: number; entry: string; kinds: string[]; public: boolean; doors?: boolean; config: unknown; note: string; status: string; reason?: string | null; submitted_at: string }
export type DeviceData = {
  releases: DeviceRelease[]
  assigned: { terminal_id: string | null; name: string; release: number; config: unknown }[]
  history: { action: string; at: string; release?: number; reason?: string }[]
}
const events: Record<string, string> = {
  'device.submit': 'Submitted', 'device.approved': 'Approved', 'device.rejected': 'Rejected',
  'device.assign': 'Assigned to a screen', 'device.unassign': 'Removed from a screen', 'device.rollback': 'Rolled back',
}
const states: Record<string, string> = { pending: 'Waiting for review', approved: 'Approved', rejected: 'Rejected', withdrawn: 'Replaced by a newer one' }

/** Releases of the app for 21ID screens. Approving the mini-app does not approve these. */
export function DeviceReview({ account, app, admin, done }: { account: string; app: string; admin: boolean; done: () => void }) {
  const t = useT()
  const resource = useResource<DeviceData>(`/apps/${encodeURIComponent(app)}/device`, account)
  const action = useAction(resource.reload)
  const [reason, setReason] = useState('')
  const decide = (number: number, decision: 'approve' | 'reject') => action.run(async () => {
    await api(`/admin/device-releases/${encodeURIComponent(app)}/${number}/decision`, 'POST', { decision, reason: reason.trim() }, account)
    setReason('')
    resource.reload()
    done()
  })
  return <Loaded resource={resource}>{data => !data.releases.length
    ? admin ? <Panel><Empty icon={Check} title={t('This app has no screen release.')} /></Panel> : null
    : <>
      <h3>{t('Screen releases')}</h3>
      {action.notice}
      {data.releases.map(release => <Panel key={release.number} title={`#${release.number} · ${t(states[release.status] ?? release.status)}`}>
        <p className="muted">{[release.entry, release.kinds.join(', '), t(release.public ? 'Opens without sign-in' : 'Needs sign-in'), when(release.submitted_at)].join(' · ')}</p>
        {release.doors && <p><strong>{t('Opens doors: 21ID tells this app who a door camera recognised.')}</strong></p>}
        {release.note && <p>{release.note}</p>}
        {release.reason && <p className="muted">{release.reason}</p>}
        <details><summary>{t('Configuration schema')}</summary><pre>{JSON.stringify(release.config, null, 2)}</pre></details>
        {admin && release.status === 'pending' && <>
          <label>{t('Reason')}<input value={reason} maxLength={500} onChange={event => setReason(event.target.value)} /></label>
          <div className="actions">
            <Button variant="primary" icon={Check} disabled={action.busy} onClick={() => { void decide(release.number, 'approve') }}>{t('Approve')}</Button>
            <Button variant="danger" icon={X} disabled={action.busy || reason.trim().length < 4} onClick={() => { void decide(release.number, 'reject') }}>{t('Reject')}</Button>
          </div>
        </>}
      </Panel>)}
      {data.assigned.length > 0 && <Panel title={t('Where it runs')}><ul>{data.assigned.map(item => <li key={item.terminal_id ?? item.name}>{item.name} · #{item.release}</li>)}</ul></Panel>}
      {data.history.length > 0 && <Panel title={t('History')}><ul>{data.history.map((item, index) => <li key={index}>{when(item.at)} · {t(events[item.action] ?? item.action)}{item.release ? ` #${item.release}` : ''}</li>)}</ul></Panel>}
    </>}</Loaded>
}
