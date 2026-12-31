import { useState } from 'react'
import { AppWindow, ArrowDown, ArrowUp } from 'lucide-react'
import { api } from '../api'
import { appHref } from '../api-admin-apps'
import { Button, Empty, Panel } from '../components/ui'
import { Loaded, ReasonDialog, useAction, useResource, when } from '../pages/admin/shared'
import { useT } from '../i18n'
import type { AdminMiniApp, MiniDraft } from './api'
import { AppChanges } from '../pages/admin/apps'
import { useConfirm } from '../components/use-confirm'
import './mini.css'

const changes = (live: MiniDraft, next: MiniDraft) => (['source', 'url', 'slug', 'scopes', 'scope_reasons', 'optional_scopes'] as const)
  .filter(field => JSON.stringify(live[field] ?? []) !== JSON.stringify(next[field] ?? []))
  .map(field => ({ field, old: live[field] ?? null, new: next[field] ?? null }))
const statusNames = { draft: 'Draft', pending: 'Pending review', approved: 'Listed', rejected: 'Rejected' }
type Page = { items: AdminMiniApp[]; next?: string | null }

/** The new positions after moving one app a step; only changed rows are returned. */
export function moved(items: { id: string; position?: number }[], index: number, step: -1 | 1) {
  const order = [...items]
  const target = index + step
  if (target < 0 || target >= order.length) return []
  ;[order[index], order[target]] = [order[target], order[index]]
  return order.flatMap((item, position) => item.position === position ? [] : [{ id: item.id, position }])
}

const base = (id: string) => `/admin/mini-apps/${encodeURIComponent(id)}`

function Icon({ item }: { item: AdminMiniApp }) {
  return <span className="tile-icon app-icon">{item.icon_url ? <img src={item.icon_url} alt="" /> : <AppWindow size={21} aria-hidden />}</span>
}

/** The order in which students see mini-apps. Everything else about an app is on its own page. */
export function MiniCatalogue({ account }: { account: string }) {
  const t = useT()
  const resource = useResource<Page>('/admin/mini-apps?status=approved&limit=100', account)
  const state = useAction(resource.reload)
  const [announce, setAnnounce] = useState('')
  return <>
    <p className="muted">{t('Students see mini-apps in this order. Hidden ones keep their place.')}</p>
    {state.notice}
    <p className="visually-hidden" role="status">{announce}</p>
    <Loaded resource={resource}>{page => {
      const items = [...page.items].sort((a, b) => (a.mini.position ?? 0) - (b.mini.position ?? 0))
      const move = (index: number, step: -1 | 1) => {
        const next = moved(items.map(item => ({ id: item.id, position: item.mini.position })), index, step)
        setAnnounce(t('{name} moved to position {position}', { name: items[index].name, position: index + step + 1 }))
        void state.run(async () => { for (const change of next) await api(base(change.id), 'PATCH', { position: change.position, reason: '' }, account) }).then(resource.reload)
      }
      if (!items.length) return <Panel><Empty icon={AppWindow} title={t('No apps yet')} /></Panel>
      return <Panel><ol className="item-list">{items.map((item, index) => <li className="list-row" key={item.id}>
        <Icon item={item} />
        <div className="row-copy"><strong><a href={appHref(item.id, 'mini')}>{item.name}</a></strong><span>{item.owner}</span></div>
        {item.mini.hidden && <span className="chip danger-chip">{t('Hidden')}</span>}
        <span className="mini-order">
          <button type="button" className="icon-button" disabled={state.busy || index === 0} aria-label={t('Move {name} up', { name: item.name })} onClick={() => move(index, -1)}><ArrowUp size={18} aria-hidden /></button>
          <button type="button" className="icon-button" disabled={state.busy || index === items.length - 1} aria-label={t('Move {name} down', { name: item.name })} onClick={() => move(index, 1)}><ArrowDown size={18} aria-hidden /></button>
        </span>
      </li>)}</ol></Panel>
    }}</Loaded>
  </>
}

/** The mini-app of one app: what is live, what is asked, and the decision. */
export function MiniReview({ account, app, done }: { account: string; app: string; done: () => void }) {
  const t = useT()
  const resource = useResource<Page>(`/admin/mini-apps?app=${encodeURIComponent(app)}`, account)
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<'reject' | 'hide'>()
  const confirmation = useConfirm()
  const run = async (work: () => Promise<unknown>) => {
    if (await state.run(work)) { resource.reload(); done() }
  }
  return <Loaded resource={resource}>{page => {
    const item = page.items.at(0)
    if (!item) return <Panel title={t('Mini-app')}><Empty icon={AppWindow} title={t('This app has no mini-app')} /></Panel>
    const { mini } = item
    const decide = (decision: 'approve' | 'reject', reason: string) =>
      run(() => api(`${base(item.id)}/decision`, 'POST', { decision, reason, revision: (mini.change ?? mini).revision }, account))
    const hide = (hidden: boolean, reason: string) => run(() => api(base(item.id), 'PATCH', { hidden, reason }, account))
    return <Panel title={t('Mini-app')} action={<span className="status-chips">
      <span className={`chip ${mini.status === 'approved' ? 'verified' : mini.status === 'rejected' ? 'danger-chip' : 'sensitive'}`}>{t(statusNames[mini.status])}</span>
      {mini.change && <span className="chip sensitive">{t('Changes waiting for review')}</span>}
      {mini.hidden && <span className="chip danger-chip">{t('Hidden')}</span>}
    </span>}>
      {state.notice}
      <dl className="facts">
        <div><dt>{t('Address')}</dt><dd>{mini.source === 'external' && mini.url ? <a href={mini.url} target="_blank" rel="noopener noreferrer">{mini.url}</a> : t('Hosted by 21ID')}</dd></div>
        <div><dt>{t('Short name (slug)')}</dt><dd>{mini.slug}</dd></div>
        {(mini.status === 'pending' || mini.change) && mini.submitted_at && <div><dt>{t('Waiting since')}</dt><dd>{when(mini.submitted_at)}</dd></div>}
        {mini.review_reason && <div><dt>{t('Reason of the last decision')}</dt><dd>{mini.review_reason}</dd></div>}
        {mini.hidden && <div><dt>{t('Why it is hidden')}</dt><dd>{mini.hidden_reason || '—'}</dd></div>}
      </dl>
      {mini.change && <AppChanges changes={changes(mini, mini.change)} />}
      <p><a href={appHref(item.id, 'permissions')}>{t('See its permissions and the reasons for them')}</a></p>
      {(mini.status === 'pending' || mini.change) && !item.actions.includes('approve') && item.app_status !== 'approved' && <p className="muted">{t('Approve the app itself first; then its mini-app can be approved.')}</p>}
      <div className="actions-row">
        <a className="button secondary" href={`/mini/${mini.slug}`}>{t('Try it')}</a>
        {item.actions.includes('approve') && <Button variant="primary" disabled={state.busy} onClick={() => confirmation.ask(t('Approve {name}?', { name: item.name }), () => { void decide('approve', '') })}>{t('Approve')}</Button>}
        {item.actions.includes('reject') && <Button variant="danger" disabled={state.busy} onClick={() => setAsk('reject')}>{t('Reject')}</Button>}
        <Button disabled={state.busy} onClick={() => mini.hidden ? void hide(false, '') : setAsk('hide')}>{mini.hidden ? t('Show') : t('Hide')}</Button>
      </div>
      {confirmation.dialog}
      {ask && <ReasonDialog title={t(ask === 'reject' ? 'Reject {name}' : 'Hide {name}', { name: item.name })} note={t('The developer sees the reason, but not your name.')} confirm={t('Confirm')}
        submit={reason => { setAsk(undefined); void (ask === 'reject' ? decide('reject', reason) : hide(true, reason)) }} close={() => setAsk(undefined)} />}
    </Panel>
  }}</Loaded>
}
