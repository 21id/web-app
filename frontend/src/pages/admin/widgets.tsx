import { useState } from 'react'
import { LayoutGrid } from 'lucide-react'
import { api } from '../../api'
import { Button, Empty, Panel } from '../../components/ui'
import { useLocale, useT } from '../../i18n'
import type { ManagedWidget } from '../../widgets/api'
import { WidgetStatus } from '../../widgets/owner'
import { WidgetPreview } from '../../widgets/preview'
import { Loaded, Pager, ReasonDialog, Tabs, useAction, useRefreshCounts, useResource, useSearchState } from './shared'

type Decision = 'approve' | 'reject' | 'hide' | 'show'
type Reviewed = ManagedWidget & { content: { entry: string; data?: string | null; open?: string | null }; actions: Decision[]; live_frame_url: string | null }
type Page = { items: Reviewed[]; next: string | null; total: number }

export function WidgetReview({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const [search, setSearch] = useSearchState()
  const params = new URLSearchParams(search)
  const status = params.get('status') || 'pending'
  const after = params.get('after') || ''
  const resource = useResource<Page>(`/admin/widgets?${new URLSearchParams({ status, limit: '20', lang: locale, ...(after && { after }) })}`, account)
  const refresh = useRefreshCounts()
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<{ decision: 'reject' | 'hide'; item: Reviewed }>()

  async function decide(item: Reviewed, decision: Decision, reason = '') {
    setAsk(undefined)
    if (await state.run(() => api(`/admin/widgets/${encodeURIComponent(item.id)}/decision`, 'POST', { decision, reason, revision: item.revision }, account))) {
      resource.reload()
      refresh()
    }
  }

  return <>
    <Tabs label={t('Widget status')} items={([['pending', 'Pending review'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['draft', 'Not sent for review']] as const).map(([value, label]) => ({ href: `/admin/apps/widgets?status=${value}`, title: t(label), current: status === value }))} />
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
            <div><dt>{t('Application')}</dt><dd><a href={`/admin/apps/${encodeURIComponent(item.app.id)}`}>{item.app.name}</a></dd></div>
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
      {!page.items.length && <li><Panel><Empty icon={LayoutGrid} title={status === 'pending' ? t('Nothing to review.') : t('No widgets yet')} /></Panel></li>}
      <li><Pager previous={after ? () => setSearch(`status=${status}`) : undefined} next={page.next ? () => setSearch(new URLSearchParams({ status, after: page.next! }).toString()) : undefined} /></li>
    </ul>}</Loaded>
    {ask && <ReasonDialog title={ask.decision === 'reject' ? t('Reject {name}', { name: ask.item.title }) : t('Hide {name}', { name: ask.item.title })} confirm={t('Confirm')}
      submit={reason => { void decide(ask.item, ask.decision, reason) }} close={() => setAsk(undefined)} />}
  </>
}
