import { ArrowDown, ArrowUp, Megaphone, Plus } from 'lucide-react'
import { api } from '../../api'
import { apiPath, pickText, readQuery, writeQuery } from '../../api-admin'
import type { Broadcast, BroadcastStatus, CursorPage } from '../../api-admin'
import { Empty, Panel } from '../../components/ui'
import { useLocale, useT } from '../../i18n'
import { useAudienceSummary } from './message-parts'
import { Loaded, Pager, useAction, useResource, useSearchState, when } from './shared'

export const statusNames: Record<BroadcastStatus, string> = { draft: 'Draft', sending: 'Sending', sent: 'Sent', canceled: 'Canceled', archived: 'Archived' }

export function MessageStatus({ row }: { row: Broadcast }) {
  const t = useT()
  return <span className="status-chips">
    <span className={`chip status-${row.status}`}>{t(statusNames[row.status])}</span>
    {row.is_default && <span className="chip verified">{t('New students')}</span>}
  </span>
}

/** Default messages in the order a new student receives them. */
export function DefaultOrder({ rows, account, done }: { rows: Broadcast[]; account: string; done: () => void }) {
  const t = useT()
  const action = useAction()
  const ordered = rows.filter(row => row.is_default).sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
  if (!ordered.length) return null
  const move = (index: number, by: number) => {
    const next = [...ordered]
    const [row] = next.splice(index, 1)
    next.splice(index + by, 0, row)
    void action.run(async () => {
      for (const [position, item] of next.entries()) {
        if (item.position !== position) await api(`/admin/broadcasts/${item.id}/default`, 'PATCH', { is_default: true, position }, account)
      }
      done()
    })
  }
  return <Panel title={t('Order for new students')}>
    <p className="muted">{t('A new student receives these from top to bottom, at most five of those that match them.')}</p>
    <ol className="default-order">{ordered.map((row, index) => <li key={row.id}>
      <a href={`/admin/messages/${row.id}`}>{row.title}</a>
      <span className="order-buttons">
        <button type="button" className="icon-button" disabled={action.busy || !index} aria-label={t('Move {name} up', { name: row.title })} onClick={() => move(index, -1)}><ArrowUp size={16} aria-hidden /></button>
        <button type="button" className="icon-button" disabled={action.busy || index === ordered.length - 1} aria-label={t('Move {name} down', { name: row.title })} onClick={() => move(index, 1)}><ArrowDown size={16} aria-hidden /></button>
      </span>
    </li>)}</ol>
    {action.notice}
  </Panel>
}

export function Messages({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const summary = useAudienceSummary()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, ['status'] as const)
  const list = useResource<CursorPage<Broadcast>>(apiPath('/admin/broadcasts', { ...filters, limit: '30' }, after), account)
  const all = useResource<CursorPage<Broadcast>>('/admin/broadcasts?limit=100', account)
  return <>
    <div className="page-bar">
      <div className="section-tabs" role="group" aria-label={t('Status')}>
        {['', ...Object.keys(statusNames)].map(status => <button key={status} type="button" aria-pressed={filters.status === status} onClick={() => setSearch(writeQuery({ status }))}>{status ? t(statusNames[status as BroadcastStatus]) : t('All')}</button>)}
      </div>
      <a className="button primary" href="/admin/messages/new"><Plus size={17} aria-hidden />{t('New message')}</a>
    </div>
    {all.data && <DefaultOrder rows={all.data.items} account={account} done={() => { all.reload(); list.reload() }} />}
    <Loaded resource={list}>{page => <>
      {page.items.length ? <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('Message')}</th><th>{t('Status')}</th><th>{t('Audience')}</th><th>{t('Delivered')}</th><th>{t('Created')}</th></tr></thead>
        <tbody>{page.items.map(row => <tr key={row.id}>
          <td data-label={t('Message')}><a className="row-link" href={`/admin/messages/${row.id}`}><span><span>{row.title}</span><small>{pickText(row.texts, locale)}</small></span></a></td>
          <td data-label={t('Status')}><MessageStatus row={row} /></td>
          <td data-label={t('Audience')}>{summary(row.audience)}</td>
          <td data-label={t('Delivered')} className="mono">{row.counts.total ? `${row.counts.delivered}/${row.counts.total}` : '—'}</td>
          <td data-label={t('Created')}><span className="mono">{when(row.created_at)}</span><small className="cell-note">{row.created_by}</small></td>
        </tr>)}</tbody>
      </table></div> : <Panel><Empty icon={Megaphone} title={t('No messages yet.')}><a className="text-button" href="/admin/messages/new">{t('Write the first one')}</a></Empty></Panel>}
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined}
        next={page.next ? () => setSearch(writeQuery(filters, [...after, page.next!])) : undefined} />
    </>}</Loaded>
  </>
}
