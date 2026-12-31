import { useState } from 'react'
import { AppWindow } from 'lucide-react'
import { api } from '../../api'
import type { Application, Student } from '../../api'
import { apiPath, appFilterKeys, decision, needsReason, readQuery, writeQuery } from '../../api-admin'
import type { CursorPage, EventRow } from '../../api-admin'
import { Button, Empty, Panel } from '../../components/ui'
import { localeNames, locales, useLocale, useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { Form, Loaded, Log, Pager, ReasonDialog, Tabs, useAction, useRefreshCounts, useResource, useSearchState, words } from './shared'
import { Managers } from './managers'
import { AppOffers } from '../../components/app-offers'

type Value = string | boolean | string[] | Record<string, string> | null
type ManagedApp = Application & {
  owner: boolean
  managers: string[]
  activity: EventRow[]
  change?: Application
  changes?: { field: string; old: Value; new: Value }[]
  actions?: string[]
  review_reason?: string | null
  security_reviewed?: boolean
  scope_reasons?: Record<string, string>
  privacy_url?: string
  tos_url?: string
  client_type?: string
  device_flow?: boolean
  login_url?: string | null
  revision?: string
}
type CustomAction = { id: string; app_name: string; name: string; titles: Record<string, string>; descriptions: Record<string, string>; sensitive: boolean; status: string; actions: string[]; revision?: string }
type Counts = { apps?: number; app_changes?: number; app_actions?: number }

const noReason = ['openid', 'profile', 'offline_access']
const readable = (value: Value, t: (source: string) => string): string => {
  if (value === null || value === '') return '—'
  if (typeof value === 'boolean') return t(value ? 'Yes' : 'No')
  if (Array.isArray(value)) return value.join(', ') || '—'
  if (typeof value === 'object') return Object.entries(value).map(([key, text]) => `${key}: ${text}`).join('; ') || '—'
  return String(value)
}

export function AppChanges({ changes }: { changes: NonNullable<ManagedApp['changes']> }) {
  const t = useT()
  return <section className="manage-block">
    <h3>{t('Requested changes')}</h3>
    {changes.map(change => <dl className="manage-diff" key={change.field}>
      <dt className="cap">{t(words(change.field))}</dt>
      <dd><span className="muted">{t('Now')}</span> <s>{readable(change.old, t)}</s></dd>
      <dd><span className="muted">{t('New value')}</span> <strong>{readable(change.new, t)}</strong></dd>
    </dl>)}
  </section>
}

export function Permissions({ scopes, reasons }: { scopes: string[]; reasons?: Record<string, string> }) {
  const t = useT()
  return <section className="manage-block">
    <h3>{t('Permissions')}</h3>
    <dl className="management-pairs">
      {scopes.map(scope => <div key={scope}>
        <dt><code className="manage-code">{scope}</code></dt>
        <dd>{reasons?.[scope] || (noReason.includes(scope) ? t('Basic sign-in') : t('No reason given'))}</dd>
      </div>)}
    </dl>
  </section>
}

/** Each decision is asked as a whole sentence: a verb and a name glued together read wrong in every language. */
const questions: Record<string, string> = {
  approve: 'Approve {name}?', reject: 'Reject {name}?', restore: 'Restore {name}?', suspend: 'Suspend {name}?',
  reviewed: 'Mark {name} as security reviewed?', unreviewed: 'Remove the security review mark from {name}?',
  'accept-change': 'Apply the requested changes to {name}?', 'reject-change': 'Reject the requested changes to {name}?',
}

/** Offers only the decisions the server says are valid; decisions that refuse or stop an app ask why. */
export function ReviewActions({ name, actions, busy, decide, withdrawing }: { name: string; actions: string[]; busy: boolean; decide: (action: string, body: { reason?: string }) => void; withdrawing?: boolean }) {
  const t = useT()
  const [asking, setAsking] = useState('')
  const confirm = useConfirm()
  const send = (action: string, reason = '') => {
    const body = decision(action, reason)
    if (!body) return
    setAsking('')
    decide(action, body)
  }
  const label = (action: string) => t(withdrawing && action === 'reject' ? 'Withdraw' : words(action))
  const question = (action: string) => t(withdrawing && action === 'reject' ? 'Withdraw {name}?' : questions[action], { name })
  if (!actions.length) return null
  return <>
    <div className="manage-actions">
      {actions.map(action => <Button key={action} disabled={busy} variant={action === 'approve' || action === 'accept-change' ? 'primary' : needsReason(action) ? 'danger' : 'secondary'} onClick={() => {
        if (needsReason(action)) setAsking(action)
        else confirm.ask(question(action), () => send(action))
      }}><span className="cap">{label(action)}</span></Button>)}
    </div>
    {asking && <ReasonDialog title={question(asking)} note={withdrawing ? t('Withdrawing is final. This action cannot be approved again.') : undefined} confirm={label(asking)} close={() => setAsking('')} submit={reason => send(asking, reason)} />}
    {confirm.dialog}
  </>
}

function ActionReview({ account, done }: { account: string; done: () => void }) {
  const t = useT()
  const { locale } = useLocale()
  const [status, setStatus] = useState<'pending' | 'approved'>('pending')
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<CursorPage<CustomAction>>(apiPath('/admin/app-actions', { status }, after), account)
  const state = useAction(resource.reload)
  return <>
    <div className="manage-actions">
      {(['pending', 'approved'] as const).map(value => <button key={value} type="button" aria-pressed={status === value} onClick={() => { setStatus(value); setAfter([]) }}><span className="cap">{t(value)}</span></button>)}
    </div>
    {state.notice}
    <Loaded resource={resource}>{page => <>
      {page.items.map(item => <Panel key={item.id} title={item.titles[locale] || item.titles.en || item.name}>
        <p>{item.app_name} · <code className="manage-code">{item.id}</code></p>
        <dl className="management-pairs stacked">
          {locales.map(language => <div key={language}>
            <dt>{localeNames[language]}</dt>
            <dd lang={language === 'uz_new' ? 'uz' : language}><strong>{item.titles[language] || '—'}</strong><br />{item.descriptions[language] || '—'}</dd>
          </div>)}
        </dl>
        {item.sensitive && <p><span className="chip">{t('Sensitive')}</span></p>}
        <ReviewActions name={item.name} actions={item.actions} busy={state.busy} withdrawing={item.status === 'approved'} decide={(action, body) => void state.run(async () => {
          await api(`/admin/app-actions/${encodeURIComponent(item.id)}`, 'POST', { decision: action, ...body, revision: item.revision }, account)
          resource.reload()
          done()
        })} />
      </Panel>)}
      {!page.items.length && <Panel><Empty icon={AppWindow} title={t('Nothing to review.')} /></Panel>}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
  </>
}

function AppList({ account, admin, counts }: { account: string; admin: boolean; counts?: Counts }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [search, setSearch] = useSearchState()
  const { filters, after: initial } = readQuery(search, appFilterKeys)
  const status = filters.status || (admin ? 'pending' : '')
  const [after, setAfter] = useState(initial)
  const home = admin ? '/admin/apps' : '/apps/manage'
  const resource = useResource<CursorPage<ManagedApp> & { total: number }>(
    status === 'actions' ? '' : apiPath('/admin/apps', { ...filters, scope: admin ? 'global' : 'assigned', status, sort: status === 'pending' || status === 'changes' ? 'oldest' : 'name' }, after), account)
  const go = (next: string[]) => {
    setAfter(next)
    history.replaceState(history.state, '', `${home}?${writeQuery(filters, next)}`)
  }
  const tabs = [['pending', 'Pending review', counts?.apps], ['changes', 'Changes', counts?.app_changes], ['actions', 'Custom actions', counts?.app_actions], ['approved', 'Approved'], ['rejected', 'Rejected'], ['suspended', 'Suspended']] as const
  return <>
    {!admin && <div><a className="button primary" href="/apps/new">{t('Create an app')}</a></div>}
    {admin && <Tabs label={t('Application status')} items={tabs.map(([value, title, count]) => ({ href: `${home}?status=${value}`, title: t(title), current: status === value, count }))} />}
    {admin && status !== 'actions' && <Panel>
      <Form key={search} className="form manage-filters" submit={form => {
        setAfter([])
        setSearch(writeQuery(Object.fromEntries(appFilterKeys.map(key => [key, key === 'status' ? filters.status : String(form.get(key) || '').trim()]))))
      }}>
        <label>{t('Application name')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} /></label>
        <label>{t('Owner nickname')}<input name="owner" defaultValue={filters.owner} maxLength={33} autoCapitalize="none" /></label>
        <label>{t('Security review')}<select name="reviewed" defaultValue={filters.reviewed}><option value="">{t('All')}</option><option value="yes">{t('Yes')}</option><option value="no">{t('No')}</option></select></label>
        <label>{t('Created from')}<input name="created_from" type="date" defaultValue={filters.created_from} /></label>
        <label>{t('Created to')}<input name="created_to" type="date" defaultValue={filters.created_to} /></label>
        <Button type="submit" variant="primary">{t('Search')}</Button>
      </Form>
    </Panel>}
    {status === 'actions' ? <ActionReview account={account} done={refresh} /> : <Loaded resource={resource}>{page => <>
      {page.items.length > 0 && <div className="table-wrap"><table className="data-table">
        <thead><tr><th>{t('App name')}</th><th>{t('Domain')}</th><th>{t('Status')}</th></tr></thead>
        <tbody>{page.items.map(item => <tr key={item.id}>
          <td><a className="row-link" href={`${home}/${encodeURIComponent(item.id)}`}><span className="tile-icon"><AppWindow size={18} aria-hidden /></span>{item.name}</a></td>
          <td className="mono">{item.domain}</td>
          <td><span className="chip cap">{t(words(item.status))}</span></td>
        </tr>)}</tbody>
      </table></div>}
      {!page.items.length && <Panel><Empty icon={AppWindow} title={!admin ? t('No applications to manage') : status === 'pending' || status === 'changes' ? t('Nothing to review.') : t('No applications yet')} /></Panel>}
      <Pager previous={after.length ? () => go(after.slice(0, -1)) : undefined} next={page.next ? () => go([...after, page.next!]) : undefined} />
    </>}</Loaded>}
  </>
}

function EditRequest({ app, busy, submit }: { app: ManagedApp; busy: boolean; submit: (body: unknown) => void }) {
  const t = useT()
  const [scopes, setScopes] = useState(app.scopes.join(' '))
  const requested = [...new Set(scopes.trim().split(/\s+/).filter(Boolean))]
  return <details>
    <summary>{t('Request an edit')}</summary>
    <Form submit={form => {
      const field = (name: string) => String(form.get(name) || '').trim()
      submit({
        ...Object.fromEntries((['name', 'description', 'url', 'domain', 'redirect_uri', 'privacy_url', 'tos_url'] as const).map(key => [key, field(key)])),
        login_url: field('login_url'),
        scopes: requested,
        scope_reasons: Object.fromEntries(requested.filter(scope => !noReason.includes(scope)).map(scope => [scope, field('reason:' + scope)])),
        client_type: app.client_type || 'public',
        device_flow: app.device_flow ?? false,
        hosting: app.hosting ?? false,
        subdomain: app.subdomain || '',
      })
    }}>
      {(['name', 'description', 'url', 'domain', 'redirect_uri', 'privacy_url', 'tos_url'] as const).map(key => <label key={key}>{t(words(key))}<input required name={key} defaultValue={app[key]} /></label>)}
      <label>{t('Sign-in page (optional)')}<input name="login_url" type="url" maxLength={500} pattern="https://.*" placeholder="https://example.org/login" defaultValue={app.login_url ?? ''} /></label>
      <label>{t('scopes')}<input required value={scopes} onChange={event => setScopes(event.target.value)} /></label>
      {requested.filter(scope => !noReason.includes(scope)).map(scope => <label key={scope}>{t('Why do you need {scope}?', { scope })}<input name={'reason:' + scope} required maxLength={300} defaultValue={app.scope_reasons?.[scope]} /></label>)}
      <Button type="submit" disabled={busy}>{t('Submit for review')}</Button>
    </Form>
  </details>
}

function AppDetail({ student, admin, id }: { student: Student; admin: boolean; id: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const account = student.id
  const path = '/admin/apps/' + encodeURIComponent(id)
  const resource = useResource<ManagedApp>(path + '?scope=' + (admin ? 'global' : 'assigned'), account)
  const state = useAction(resource.reload)
  const run = (url: string, body: unknown) => state.run(async () => {
    await api(url, 'POST', body, account)
    resource.reload()
    refresh()
  })
  return <>
    <a className="text-button" href={admin ? '/admin/apps' : '/apps/manage'}>← {t('Applications')}</a>
    {state.notice}
    <Loaded resource={resource}>{a => <Panel title={a.name} action={<span className="chip cap">{t(words(a.status))}</span>}>
      <div className="manage-block">
        <p>{a.description}</p>
        <dl className="management-pairs">
          {([
            ['Website', a.url],
            ['Callback', a.redirect_uri],
            ...(a.login_url ? [['Sign-in page', a.login_url] as const] : []),
            ...(a.hosting ? [['Hosting requested.', a.subdomain ? a.subdomain + '.21id.uz' : t('Yes')] as const] : []),
            ['client type', a.client_type || 'public'],
            ['device flow', t(a.device_flow ? 'Yes' : 'No')],
            ['Privacy policy URL', a.privacy_url],
            ['Terms of use URL', a.tos_url],
            ['Public client ID', a.client_id || t('Pending')],
          ] as const).map(([label, value]) => <div key={label}><dt className="cap">{t(label)}</dt>
            <dd>{value && /^https:\/\//i.test(value) ? <a href={value} target="_blank" rel="noopener noreferrer">{value}</a> : value || '—'}</dd></div>)}
        </dl>
        {a.review_reason && <p>{t('Review reason')} · {a.review_reason}</p>}
        {a.security_reviewed && <p><span className="chip verified">{t('reviewed')}</span></p>}
        {(a.owner || student.apps.some(item => item.id === a.id)) && <a href={'/apps/' + a.id} className="button secondary">{t('Developer tools')}</a>}
      </div>
      <Permissions scopes={a.scopes ?? []} reasons={a.scope_reasons} />
      {!!a.changes?.length && <AppChanges changes={a.changes} />}
      {admin && <ReviewActions name={a.name} actions={a.actions ?? []} busy={state.busy} decide={(action, body) => void run(`${path}/${action}`, { ...body, revision: a.revision })} />}
      {(admin || a.owner) && <Managers names={a.managers} busy={state.busy} run={run} path={path + '/manager'} />}
      {a.status === 'approved' && <EditRequest key={a.scopes.join(' ')} app={a} busy={state.busy} submit={body => void run(path + '/change', body)} />}
      <div className="manage-block">
        <h3>{t('Recent authentications')}</h3>
        <Log rows={a.activity} />
      </div>
    </Panel>}</Loaded>
  </>
}

export function AppManagement({ student, admin, id, counts }: { student: Student; admin: boolean; id?: string; counts?: Counts }) {
  if (id) return <AppDetail student={student} admin={admin} id={id} />
  return <>
    {!admin && <AppOffers account={student.id} />}
    <AppList account={student.id} admin={admin} counts={counts} />
  </>
}
