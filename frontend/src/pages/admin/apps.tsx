import { useState } from 'react'
import { AppWindow } from 'lucide-react'
import { api } from '../../api'
import type { Application, Student } from '../../api'
import { apiPath, decision, needsReason, readQuery, writeQuery } from '../../api-admin'
import type { CursorPage, EventRow } from '../../api-admin'
import { appHref, appListKeys, appStatuses, fieldNames } from '../../api-admin-apps'
import type { AdminAppPage, AppFilters, AppType, QueueKind } from '../../api-admin-apps'
import { Button, Empty, Panel } from '../../components/ui'
import { localeNames, locales, useLocale, useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { Form, Loaded, Pager, ReasonDialog, useAction, useResource, useSearchState, words } from './shared'
import { AppOffers } from '../../components/app-offers'

type Value = unknown
export type ManagedApp = Application & {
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
  submitted_at?: string | null
  reviewed_at?: string | null
  created_at?: string | null
  change_submitted_at?: string | null
  directory_hidden?: boolean
  // The mini-app's settings; absent or null for an app without one.
  mini?: object | null
  // Only for global administrators.
  owner_name?: string
  special_scopes?: string[]
  reports_open?: number
  waiting_kinds?: QueueKind[]
}
type CustomAction = { id: string; app_name: string; name: string; titles: Record<string, string>; descriptions: Record<string, string>; sensitive: boolean; status: string; actions: string[]; revision?: string }

const noReason = ['openid', 'profile', 'offline_access']
export const readable = (value: unknown, t: (source: string) => string): string => {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return t(value ? 'Yes' : 'No')
  if (Array.isArray(value)) return value.map(item => readable(item, t)).join(', ') || '—'
  if (typeof value === 'object') return Object.entries(value).map(([key, item]) => `${key}: ${readable(item, t)}`).join('; ') || '—'
  return String(value)
}

export function AppChanges({ changes }: { changes: NonNullable<ManagedApp['changes']> }) {
  const t = useT()
  return <section className="manage-block">
    <h3>{t('Requested changes')}</h3>
    {changes.map(change => <dl className="manage-diff" key={change.field}>
      <dt className="cap">{t(fieldNames[change.field] ?? words(change.field))}</dt>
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

/** With `app` it shows every action of that app; decided ones stay visible. */
export function ActionReview({ account, done, app }: { account: string; done: () => void; app?: string }) {
  const t = useT()
  const { locale } = useLocale()
  const [status, setStatus] = useState<'pending' | 'approved'>('pending')
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<CursorPage<CustomAction>>(apiPath('/admin/app-actions', app ? { app } : { status }, after), account)
  const state = useAction(resource.reload)
  return <>
    {!app && <div className="manage-actions">
      {(['pending', 'approved'] as const).map(value => <button key={value} type="button" aria-pressed={status === value} onClick={() => { setStatus(value); setAfter([]) }}><span className="cap">{t(value)}</span></button>)}
    </div>}
    {state.notice}
    <Loaded resource={resource}>{page => <>
      {page.items.map(item => <Panel key={item.id} title={item.titles[locale] || item.titles.en || item.name} action={app && <span className="chip cap">{t(words(item.status))}</span>}>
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
      {!page.items.length && <Panel><Empty icon={AppWindow} title={app ? t('No custom actions') : t('Nothing to review.')} /></Panel>}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
  </>
}

const statusNames: Record<string, string> = { approved: 'Approved', pending: 'Pending review', approving: 'Pending review', rejected: 'Rejected', suspended: 'Suspended' }
const typeNames: Record<AppType, string> = { login: 'Sign-in only', mini: 'Mini-app', widgets: 'Widgets' }
/** Every app can sign students in, so that is worth saying only when it does nothing else. */
const kinds = (types: AppType[]) => types.some(type => type !== 'login') ? types.filter(type => type !== 'login') : types

function AppFilterForm({ filters, apply }: { filters: AppFilters; apply: (filters: Record<string, string>) => void }) {
  const t = useT()
  const select = (name: keyof AppFilters, label: string, options: (readonly [string, string])[]) => <label>{label}
    <select name={name} defaultValue={filters[name]}>
      <option value="">{t('All')}</option>
      {options.map(([value, text]) => <option key={value} value={value}>{t(text)}</option>)}
    </select>
  </label>
  return <Form className="form manage-filters" submit={form => apply(Object.fromEntries(appListKeys.map(key => [key, String(form.get(key) || '').trim()])))}>
    <label className="manage-wide">{t('Application name')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} /></label>
    {select('status', t('Status'), appStatuses.map(value => [value, statusNames[value]]))}
    {select('type', t('What it is'), [['login', 'Signs students in'], ['mini', 'Mini-app'], ['widgets', 'Widgets']])}
    {select('waiting', t('Review'), [['yes', 'Waiting for review']])}
    <details className="manage-more" open={appListKeys.slice(4).some(key => filters[key])}>
      <summary>{t('More filters')}</summary>
      <div className="manage-filters">
        {select('reports', t('Reports'), [['yes', 'With open reports']])}
        {select('permission', t('Access'), [['sensitive', 'Sensitive data'], ['special', 'Special permission from an administrator']])}
        <label>{t('Owner nickname')}<input name="owner" defaultValue={filters.owner} maxLength={33} autoCapitalize="none" /></label>
        {select('reviewed', t('Security review'), [['yes', 'Yes'], ['no', 'No']])}
        <label>{t('Created from')}<input name="created_from" type="date" defaultValue={filters.created_from} /></label>
        <label>{t('Created to')}<input name="created_to" type="date" defaultValue={filters.created_to} /></label>
      </div>
    </details>
    <Button type="submit" variant="primary">{t('Search')}</Button>
  </Form>
}

/** Every app in one list, whatever it is made of. */
function AllApps({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, appListKeys)
  const resource = useResource<AdminAppPage>(apiPath('/admin/apps', { ...filters, scope: 'global', sort: 'name' }, after), account)
  const filtered = appListKeys.some(key => filters[key])
  return <>
    <Panel>
      <AppFilterForm key={search} filters={filters} apply={next => setSearch(writeQuery(next))} />
      {filtered && <p><button type="button" className="text-button" onClick={() => setSearch('')}>{t('Reset filters')}</button></p>}
    </Panel>
    <Loaded resource={resource}>{page => <>
      <p className="muted" role="status">{t('Apps: {count}', { count: page.total })}</p>
      {page.items.length > 0 && <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('App name')}</th><th>{t('Owner')}</th><th>{t('What it is')}</th><th>{t('Status')}</th><th>{t('Waiting for review')}</th><th>{t('Reports')}</th></tr></thead>
        <tbody>{page.items.map(item => <tr key={item.id}>
          <td data-label={t('App name')}><a className="row-link" href={appHref(item.id)}><span className="tile-icon"><AppWindow size={18} aria-hidden /></span><span><span>{item.name}</span><small>{item.domain}</small></span></a></td>
          <td data-label={t('Owner')}>{item.owner_name || '—'}</td>
          <td data-label={t('What it is')}>{kinds(item.types ?? []).map(type => t(typeNames[type])).join(', ') || '—'}</td>
          <td data-label={t('Status')}><span className={`chip ${item.status === 'approved' ? 'verified' : item.status === 'suspended' || item.status === 'rejected' ? 'danger-chip' : 'sensitive'}`}>{t(statusNames[item.status] ?? words(item.status))}</span></td>
          <td data-label={t('Waiting for review')}>{item.waiting ? <span className="chip sensitive">{item.waiting}</span> : '—'}</td>
          <td data-label={t('Reports')}>{item.reports_open ? <a className="cell-link" href={appHref(item.id, 'reports')} aria-label={t('Open reports: {count}', { count: item.reports_open })}>{item.reports_open}</a> : '—'}</td>
        </tr>)}</tbody>
      </table></div>}
      {!page.items.length && <Panel><Empty icon={AppWindow} title={filtered ? t('No apps match these filters.') : t('No applications yet')} /></Panel>}
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined} next={page.next ? () => setSearch(writeQuery(filters, [...after, page.next!])) : undefined} />
    </>}</Loaded>
  </>
}

function AssignedApps({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { after } = readQuery(search, [])
  const resource = useResource<AdminAppPage>(apiPath('/admin/apps', { scope: 'assigned', sort: 'name' }, after), account)
  return <>
    <div><a className="button primary" href="/apps/new">{t('Create an app')}</a></div>
    <Loaded resource={resource}>{page => <>
      {page.items.length > 0 && <div className="table-wrap"><table className="data-table">
        <thead><tr><th>{t('App name')}</th><th>{t('Domain')}</th><th>{t('Status')}</th></tr></thead>
        <tbody>{page.items.map(item => <tr key={item.id}>
          <td><a className="row-link" href={`/apps/manage/${encodeURIComponent(item.id)}`}><span className="tile-icon"><AppWindow size={18} aria-hidden /></span>{item.name}</a></td>
          <td className="mono">{item.domain}</td>
          <td><span className="chip cap">{t(statusNames[item.status] ?? words(item.status))}</span></td>
        </tr>)}</tbody>
      </table></div>}
      {!page.items.length && <Panel><Empty icon={AppWindow} title={t('No applications to manage')} /></Panel>}
      <Pager previous={after.length ? () => setSearch(writeQuery({}, after.slice(0, -1))) : undefined} next={page.next ? () => setSearch(writeQuery({}, [...after, page.next!])) : undefined} />
    </>}</Loaded>
  </>
}

export function EditRequest({ app, busy, submit }: { app: ManagedApp; busy: boolean; submit: (body: unknown) => void }) {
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

export function AppManagement({ student, admin }: { student: Student; admin: boolean }) {
  return admin ? <AllApps account={student.id} /> : <><AppOffers account={student.id} /><AssignedApps account={student.id} /></>
}
