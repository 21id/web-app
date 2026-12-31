import { useState } from 'react'
import { LayoutGrid } from 'lucide-react'
import { api } from '../../api'
import { Button, Empty, Panel } from '../../components/ui'
import { useLocale, useT } from '../../i18n'
import type { ManagedWidget } from '../../widgets/api'
import { WidgetStatus } from '../../widgets/owner'
import { WidgetPreview } from '../../widgets/preview'
import { Loaded, ReasonDialog, useAction, useResource } from './shared'

type Decision = 'approve' | 'reject' | 'hide' | 'show'
type Reviewed = ManagedWidget & { content: { entry: string; data?: string | null; open?: string | null }; actions: Decision[]; live_frame_url: string | null }
type Page = { items: Reviewed[]; next: string | null; total: number }

/** The widgets of one app with the decision for each. */
export function WidgetReview({ account, app, done }: { account: string; app: string; done: () => void }) {
  const t = useT()
  const { locale } = useLocale()
  const resource = useResource<Page>(`/admin/widgets?${new URLSearchParams({ app, limit: '20', lang: locale })}`, account)
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<{ decision: 'reject' | 'hide'; item: Reviewed }>()

  async function decide(item: Reviewed, decision: Decision, reason = '') {
    setAsk(undefined)
    if (await state.run(() => api(`/admin/widgets/${encodeURIComponent(item.id)}/decision`, 'POST', { decision, reason, revision: item.revision }, account))) {
      resource.reload()
      done()
    }
  }

  return <>
    {state.notice}
    <Loaded resource={resource}>{page => <ul className="stack mini-admin">
      {page.items.map(item => <li key={item.id}><Panel><div className="widget-managed"><div className="widget-reviewed">
        <div>
          <WidgetPreview widget={item} demo={item.demo} reload={resource.reload} />
          {item.live_frame_url && item.status !== 'approved' && <details><summary>{t('Version students see now')}</summary><WidgetPreview widget={{ ...item, frame_url: item.live_frame_url }} demo={item.demo} reload={resource.reload} /></details>}
        </div>
        <div>
          <div className="action-head"><h2>{item.title}</h2><WidgetStatus widget={item} /></div>
          <p>{item.description}</p>
          <dl className="facts">
            <div><dt>{t('Version')}</dt><dd>{item.deployment}</dd></div>
            <div><dt>{t('Permissions')}</dt><dd>{item.scopes.join(', ') || '—'}</dd></div>
            <div><dt>{t('Updates every')}</dt><dd>{item.refresh_seconds ? t('{count} s', { count: item.refresh_seconds }) : t('Only on request')}</dd></div>
            <div><dt>{t('Data comes from')}</dt><dd>{item.content.data ? <code>{item.content.data}</code> : t('No data, always the same')}</dd></div>
            <div><dt>{t('Page file')}</dt><dd><code>{item.content.entry}</code></dd></div>
          </dl>
          {item.review_reason && <p className="notice">{t('Rejected: {reason}', { reason: item.review_reason })}</p>}
          {item.hidden && <p className="notice">{t('Hidden by an administrator: {reason}', { reason: item.hidden_reason || t('No reason given.') })}</p>}
          <details><summary>{t('Demo data')}</summary><p className="muted">{t('Check that it has no real students.')}</p><pre tabIndex={0}>{JSON.stringify(item.demo, null, 2)}</pre></details>
          {item.status === 'pending' && !item.actions.includes('approve') && <p className="muted">{t('It can be approved after its mini-app is listed.')}</p>}
          <div className="actions-row">
            {item.actions.includes('approve') && <Button variant="primary" disabled={state.busy} onClick={() => { void decide(item, 'approve') }}>{t('Approve')}</Button>}
            {item.actions.includes('reject') && <Button variant="danger" disabled={state.busy} onClick={() => setAsk({ decision: 'reject', item })}>{t('Reject')}</Button>}
            {item.actions.includes('hide') && <Button disabled={state.busy} onClick={() => setAsk({ decision: 'hide', item })}>{t('Hide')}</Button>}
            {item.actions.includes('show') && <Button disabled={state.busy} onClick={() => { void decide(item, 'show') }}>{t('Show')}</Button>}
          </div>
        </div>
      </div></div></Panel></li>)}
      {!page.items.length && <li><Panel><Empty icon={LayoutGrid} title={t('No widgets yet')} /></Panel></li>}
    </ul>}</Loaded>
    {ask && <ReasonDialog title={ask.decision === 'reject' ? t('Reject {name}', { name: ask.item.title }) : t('Hide {name}', { name: ask.item.title })} confirm={t('Confirm')}
      submit={reason => { void decide(ask.item, ask.decision, reason) }} close={() => setAsk(undefined)} />}
  </>
}
