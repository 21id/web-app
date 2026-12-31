import { useState } from 'react'
import { AppWindow, ArrowDown, ArrowUp } from 'lucide-react'
import { api } from '../api'
import { Button, Empty, Panel } from '../components/ui'
import { Loaded, Pager, ReasonDialog, Tabs, useAction, useRefreshCounts, useResource, useSearchState } from '../pages/admin/shared'
import { useT } from '../i18n'
import type { AdminMiniApp, MiniDraft } from './api'
import { AppChanges } from '../pages/admin/apps'
import { useConfirm } from '../components/use-confirm'
import './mini.css'

const students = 'school:students:read'
const moderated = 'messages:moderated'
type Grant = typeof students | typeof moderated
const grants = [students, moderated] as const
/** How a student gets a declared permission. */
const sharing = (scope: string, optional: string[]) => scope === 'openid' || scope === 'profile' ? 'Required: every student shares it'
  : scope === 's21:campus' ? 'Shared without asking' : optional.includes(scope) ? 'Optional: off unless the student ticks it' : 'Required: comes with the app'
const changes = (live: MiniDraft, next: MiniDraft) => (['source', 'url', 'slug', 'scopes', 'scope_reasons', 'optional_scopes'] as const)
  .filter(field => JSON.stringify(live[field] ?? []) !== JSON.stringify(next[field] ?? []))
  .map(field => ({ field, old: live[field] ?? null, new: next[field] ?? null }))
type Ask = { item: AdminMiniApp } & ({ kind: 'reject' | 'hide' | 'resolve' } | { kind: 'grant' | 'revoke'; scope: Grant })

/** The new positions after moving one app a step; only changed rows are returned. */
export function moved(items: { id: string; position?: number }[], index: number, step: -1 | 1) {
  const order = [...items]
  const target = index + step
  if (target < 0 || target >= order.length) return []
  ;[order[index], order[target]] = [order[target], order[index]]
  return order.flatMap((item, position) => item.position === position ? [] : [{ id: item.id, position }])
}

export function MiniAdmin({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const params = new URLSearchParams(search)
  const status = params.get('status') || 'pending'
  const after = params.get('after') || ''
  const resource = useResource<{ items: AdminMiniApp[]; next?: string | null }>(`/admin/mini-apps?status=${encodeURIComponent(status)}&limit=100${after ? '&after=' + encodeURIComponent(after) : ''}`, account)
  const refresh = useRefreshCounts()
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<Ask>()
  const [announce, setAnnounce] = useState('')
  const confirmation = useConfirm()
  const base = (id: string) => `/admin/mini-apps/${encodeURIComponent(id)}`

  async function run(work: () => Promise<unknown>) {
    if (await state.run(work)) { resource.reload(); refresh() }
  }
  const decide = (item: AdminMiniApp, decision: 'approve' | 'reject', reason: string) =>
    run(() => api(`${base(item.id)}/decision`, 'POST', { decision, reason, revision: (item.mini.change ?? item.mini).revision }, account))

  function confirm(reason: string) {
    if (!ask) return
    const { kind, item } = ask
    setAsk(undefined)
    if (ask.kind === 'grant' || ask.kind === 'revoke') {
      const others = item.special_scopes.filter(scope => scope !== ask.scope)
      void run(() => api(`${base(item.id)}/special-scopes`, 'PUT', { scopes: ask.kind === 'grant' ? [...others, ask.scope] : others, reason }, account))
    } else if (kind === 'reject') void decide(item, 'reject', reason)
    else if (kind === 'hide') void run(() => api(base(item.id), 'PATCH', { hidden: true, reason }, account))
    else void run(() => api(`${base(item.id)}/reports/resolve`, 'POST', { reason }, account))
  }

  const forModerated = ask && 'scope' in ask && ask.scope === moderated
  const title = ask && {
    reject: t('Reject {name}', { name: ask.item.name }), hide: t('Hide {name}', { name: ask.item.name }),
    grant: forModerated ? t('Allow {name} to send moderated messages', { name: ask.item.name }) : t('Allow {name} to read all students', { name: ask.item.name }),
    revoke: forModerated ? t('Remove moderated messages from {name}', { name: ask.item.name }) : t('Remove all-students access from {name}', { name: ask.item.name }),
    resolve: t('Resolve reports about {name}', { name: ask.item.name }),
  }[ask.kind]

  return <>
    <Tabs label={t('Application status')} items={([['pending', 'Pending review'], ['approved', 'Listed'], ['rejected', 'Rejected']] as const).map(([value, label]) => ({ href: `/admin/apps/mini?status=${value}`, title: t(label), current: status === value }))} />
    {state.notice}
    <p className="visually-hidden" role="status">{announce}</p>
    <Loaded resource={resource}>{page => {
      const items = status === 'approved' ? [...page.items].sort((a, b) => (a.mini.position ?? 0) - (b.mini.position ?? 0)) : page.items
      const move = (index: number, step: -1 | 1) => {
        const changes = moved(items.map(item => ({ id: item.id, position: item.mini.position })), index, step)
        setAnnounce(t('{name} moved to position {position}', { name: items[index].name, position: index + step + 1 }))
        void run(async () => { for (const change of changes) await api(base(change.id), 'PATCH', { position: change.position, reason: '' }, account) })
      }
      return <ul className="stack mini-admin">{items.map((item, index) => <li key={item.id}><Panel>
        <div className="action-head">
          <span className="tile-icon app-icon">{item.icon_url ? <img src={item.icon_url} alt="" /> : <AppWindow size={21} aria-hidden />}</span>
          <h2>{item.name}</h2>
          {item.mini.hidden && <span className="chip danger-chip">{t('Hidden')}</span>}
          {item.mini.change && <><span className="chip verified">{t('Live')}</span><span className="chip sensitive">{t('Changes waiting for review')}</span></>}
          {!!item.reports_open && <span className="chip sensitive">{t('Open reports: {count}', { count: item.reports_open })}</span>}
        </div>
        <dl className="facts">
          <div><dt>{t('Owner')}</dt><dd>{item.owner}</dd></div>
          <div><dt>{t('Address')}</dt><dd>{item.mini.source === 'external' && item.mini.url ? <a href={item.mini.url} target="_blank" rel="noopener noreferrer">{item.mini.url}</a> : t('Hosted by 21ID')}</dd></div>
          <div><dt>{t('Short name (slug)')}</dt><dd>{item.mini.slug}</dd></div>
          {item.mini.hidden && <div><dt>{t('Reason')}</dt><dd>{item.mini.hidden_reason || '—'}</dd></div>}
        </dl>
        <dl className="management-pairs">{item.mini.scopes.map(scope => {
          const reason = item.mini.scope_reasons[scope] ?? ''
          // A reason of only punctuation, such as “-”, explains nothing.
          const told = scope === 'openid' || scope === 'profile' ? t('Basic sign-in') : /[\p{L}\p{N}]/u.test(reason) ? reason : t('No reason given')
          return <div key={scope}><dt><code className="manage-code">{scope}</code></dt><dd>{told} · {t(sharing(scope, item.mini.optional_scopes ?? []))}</dd></div>
        })}
          {grants.map(scope => <div key={scope}><dt><code className="manage-code">{scope}</code></dt><dd>{t(item.special_scopes.includes(scope) ? 'Administrator grant: on' : 'Administrator grant: off')}</dd></div>)}
        </dl>
        {item.mini.change && <AppChanges changes={changes(item.mini, item.mini.change)} />}
        <div className="actions-row">
          <a className="button secondary" href={`/mini/${item.mini.slug}`}>{t('Try it')}</a>
          {item.actions.includes('approve') && <Button variant="primary" disabled={state.busy} onClick={() => confirmation.ask(t('Approve {name}?', { name: item.name }), () => { void decide(item, 'approve', '') })}>{t('Approve')}</Button>}
          {item.actions.includes('reject') && <Button variant="danger" disabled={state.busy} onClick={() => setAsk({ kind: 'reject', item })}>{t('Reject')}</Button>}
          <Button disabled={state.busy} onClick={() => item.mini.hidden ? void run(() => api(base(item.id), 'PATCH', { hidden: false, reason: '' }, account)) : setAsk({ kind: 'hide', item })}>{item.mini.hidden ? t('Show') : t('Hide')}</Button>
          <Button disabled={state.busy} onClick={() => setAsk({ kind: item.special_scopes.includes(students) ? 'revoke' : 'grant', scope: students, item })}>{item.special_scopes.includes(students) ? t('Remove all-students access') : t('Allow all-students access')}</Button>
          <Button disabled={state.busy} onClick={() => setAsk({ kind: item.special_scopes.includes(moderated) ? 'revoke' : 'grant', scope: moderated, item })}>{item.special_scopes.includes(moderated) ? t('Remove moderated messages') : t('Allow moderated messages')}</Button>
          {!!item.reports_open && <Button disabled={state.busy} onClick={() => setAsk({ kind: 'resolve', item })}>{t('Resolve reports')}</Button>}
          {status === 'approved' && !after && <span className="mini-order">
            <button type="button" className="icon-button" disabled={state.busy || index === 0} aria-label={t('Move {name} up', { name: item.name })} onClick={() => move(index, -1)}><ArrowUp size={18} aria-hidden /></button>
            <button type="button" className="icon-button" disabled={state.busy || index === items.length - 1} aria-label={t('Move {name} down', { name: item.name })} onClick={() => move(index, 1)}><ArrowDown size={18} aria-hidden /></button>
          </span>}
        </div>
      </Panel></li>)}
      {!items.length && <li><Panel><Empty icon={AppWindow} title={status === 'pending' ? t('Nothing to review.') : t('No apps yet')} /></Panel></li>}
      <li><Pager previous={after ? () => setSearch(`status=${status}`) : undefined} next={page.next ? () => setSearch(new URLSearchParams({ status, after: page.next! }).toString()) : undefined} /></li>
      </ul>
    }}</Loaded>
    {confirmation.dialog}
    {ask && title && <ReasonDialog title={title} confirm={t('Confirm')} submit={confirm} close={() => setAsk(undefined)} />}
  </>
}
