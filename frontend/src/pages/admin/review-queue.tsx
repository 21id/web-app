import { ListChecks } from 'lucide-react'
import { apiPath, readQuery, writeQuery } from '../../api-admin'
import { appHref, queueCounts, queueKindNames, queueKinds, queueTab, waitingForReview } from '../../api-admin-apps'
import type { AppCounts, QueuePage } from '../../api-admin-apps'
import { Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Loaded, Pager, Tabs, useResource, useSearchState, when } from './shared'

/** Everything about apps that waits for a decision, longest waiting first. The decision itself is on the page of the app. */
export function ReviewQueue({ account, counts }: { account: string; counts: AppCounts }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, ['kind'])
  const kind = queueKinds.find(value => value === filters.kind)
  const resource = useResource<QueuePage>(apiPath('/admin/review-queue', { kind: kind ?? '' }, after), account)
  const go = (next: string[]) => setSearch(writeQuery({ kind: kind ?? '' }, next))
  return <>
    <p className="muted">{t('The longest wait is at the top. Open a row to read it and decide.')}</p>
    <Tabs label={t('What to review')} items={[
      { href: '/admin/apps/review', title: t('Everything'), current: !kind, count: waitingForReview(counts) },
      ...queueKinds.map(value => ({ href: `/admin/apps/review?kind=${value}`, title: t(queueKindNames[value]), current: value === kind, count: counts[queueCounts[value]] })),
    ]} />
    <Loaded resource={resource}>{page => <>
      {page.items.length > 0 && <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('App name')}</th><th>{t('What to review')}</th><th>{t('Owner')}</th><th>{t('Waiting since')}</th></tr></thead>
        <tbody>{page.items.map(item => <tr key={`${item.kind} ${item.id}`}>
          <td data-label={t('App name')}><a className="row-link" href={appHref(item.app_id, queueTab[item.kind])}><span className="tile-icon"><ListChecks size={18} aria-hidden /></span><span>
            <span>{item.app_name || t('Unknown app')}</span>{item.title && <small>{item.title}</small>}</span></a></td>
          <td data-label={t('What to review')}>{t(queueKindNames[item.kind])}</td>
          <td data-label={t('Owner')}>{item.owner || '—'}</td>
          <td data-label={t('Waiting since')}>{when(item.submitted_at) || t('Date not recorded')}</td>
        </tr>)}</tbody>
      </table></div>}
      {!page.items.length && <Panel><Empty icon={ListChecks} title={t('Nothing to review.')} /></Panel>}
      <Pager previous={after.length ? () => go(after.slice(0, -1)) : undefined} next={page.next ? () => go([...after, page.next!]) : undefined} />
    </>}</Loaded>
  </>
}
