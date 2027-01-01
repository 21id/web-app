import { useState } from 'react'
import { AppWindow, Folder, BarChart3, BellOff, History as HistoryIcon, KeyRound, LayoutDashboard, MessageSquareText, Sparkles, Users } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, type Method } from '../../api'
import type { Student } from '../../api'
import { apiPath } from '../../api-admin'
import type { CursorPage } from '../../api-admin'
import { appHref, appTabs, fieldNames, historyNames, queueTab, specialScopes } from '../../api-admin-apps'
import type { AppHistoryRow, AppPermission, AppPermissions, AppReports, AppTab, AppUsage, SpecialScope } from '../../api-admin-apps'
import { AppStatistics } from '../../components/app-statistics'
import { ReviewState } from '../../components/review-state'
import { Button, Empty, Panel, Switch } from '../../components/ui'
import { useConfirm } from '../../components/use-confirm'
import { useLocale, useT } from '../../i18n'
import { MiniReview } from '../../mini/admin'
import { HostingLimits } from './hosting-limits'
import { AppAi } from './ai'
import { AppFiles } from './app-files'
import { ActionReview, AppChanges, EditRequest, Permissions, readable, ReviewActions } from './apps'
import type { ManagedApp } from './apps'
import { Managers } from './managers'
import { Loaded, Log, Pager, ReasonDialog, Tabs, useAction, useRefreshCounts, useResource, when, words } from './shared'
import { AppTemplates } from './templates'
import { WidgetReview } from './widgets'
import { DeviceReview } from './device-review'
import './app-page.css'

const tabNames: Record<AppTab, [string, LucideIcon]> = {
  overview: ['Overview', LayoutDashboard], permissions: ['Permissions', KeyRound], mini: ['Mini-app and widgets', AppWindow], device: ['Screens', AppWindow], messages: ['Messages', MessageSquareText],
  ai: ['AI', Sparkles], files: ['Files', Folder], reports: ['Reports', BellOff], users: ['Users', Users], statistics: ['Statistics', BarChart3], history: ['History', HistoryIcon],
}
const specialTexts: Record<SpecialScope, [title: string, detail: string]> = {
  'school:students:read': ['Read School 21 data of every student', 'The app can look up any student, not only the one who opened it. Only for a mini-app.'],
  'messages:moderated': ['Send messages that an administrator reads first', 'Students write to each other through the app, and nothing is delivered before it is approved. Only for a mini-app.'],
  'messages:images': ['Attach pictures to messages', 'Nobody looks at these pictures before students get them. Turn it on only for an app you trust.'],
}
const statusChip = (status: string) => `chip cap ${status === 'approved' ? 'verified' : status === 'suspended' || status === 'rejected' ? 'danger-chip' : 'sensitive'}`

type TabProps = { id: string; account: string; done: () => void }

/** Read only when asked for: most apps have no screen release. */
function OwnerScreens({ account, app, done }: { account: string; app: string; done: () => void }) {
  const t = useT()
  const [shown, setShown] = useState(false)
  return shown ? <DeviceReview account={account} app={app} admin={false} done={done} />
    : <button type="button" className="text-button" onClick={() => setShown(true)}>{t('Screen releases')}</button>
}

/** Everything about one app. Owners and managers get the part that is theirs; the tabs are for administrators. */
export function AppPage({ id, tab, student, admin }: { id: string; tab: AppTab; student: Student; admin: boolean }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const account = student.id
  const resource = useResource<ManagedApp>(`/admin/apps/${encodeURIComponent(id)}?scope=${admin ? 'global' : 'assigned'}`, account)
  const done = () => { resource.reload(); refresh() }
  const props = { id, account, done }
  return <>
    <a className="text-button" href={admin ? '/admin/apps' : '/apps/manage'}>← {t(admin ? 'All apps' : 'Applications')}</a>
    <Loaded resource={resource}>{app => <>
      <div className="action-head"><h2>{app.name}</h2><span className={statusChip(app.status)}>{t(words(app.status))}</span></div>
      {admin && <Tabs label={app.name} items={appTabs.map(value => ({
        href: appHref(id, value), title: t(tabNames[value][0]), icon: tabNames[value][1], current: value === tab,
        count: value === 'reports' ? app.reports_open : app.waiting_kinds?.filter(kind => queueTab[kind] === value).length,
      }))} />}
      {(!admin || tab === 'overview') && <Overview {...props} app={app} admin={admin} developer={app.owner || student.apps.some(item => item.id === app.id)} reload={resource.reload} />}
      {admin && tab === 'overview' && app.mini && <HostingLimits id={id} account={account} />}
      {admin && tab === 'permissions' && <><PermissionTable {...props} name={app.name} /><h3>{t('Actions this app offers to other apps')}</h3><ActionReview account={account} app={id} done={done} /></>}
      {admin && tab === 'mini' && <><MiniReview account={account} app={id} done={done} /><h3>{t('Widgets')}</h3><WidgetReview account={account} app={id} done={done} /></>}
      {admin && tab === 'device' && <DeviceReview account={account} app={id} admin done={done} />}
      {!admin && <OwnerScreens account={account} app={id} done={done} />}
      {admin && tab === 'messages' && <><MessageUse {...props} /><AppTemplates account={account} app={id} approved={app.status === 'approved'} done={done} /></>}
      {admin && tab === 'ai' && <AppAi id={id} account={account} name={app.name} />}
      {admin && tab === 'files' && <AppFiles id={id} account={account} />}
      {admin && tab === 'reports' && <OpenReports {...props} name={app.name} />}
      {admin && tab === 'users' && <UserNumbers {...props} />}
      {admin && tab === 'statistics' && <AppStatistics path={`/admin/apps/${encodeURIComponent(id)}/statistics`} account={account} />}
      {admin && tab === 'history' && <AppHistory {...props} />}
    </>}</Loaded>
  </>
}

function Overview({ id, account, done, app, admin, developer, reload }: TabProps & { app: ManagedApp; admin: boolean; developer: boolean; reload: () => void }) {
  const t = useT()
  const confirm = useConfirm()
  const state = useAction(reload)
  const path = '/admin/apps/' + encodeURIComponent(id)
  const run = (url: string, body: unknown, method: Method = 'POST') => state.run(async () => {
    await api(url, method, body, account)
    done()
  })
  const pairs: (readonly [string, string | null | undefined])[] = [
    ...(app.owner_name ? [['Owner', app.owner_name] as const] : []),
    ['Website', app.url],
    ['Callback', app.redirect_uri],
    ...(app.login_url ? [['Sign-in page', app.login_url] as const] : []),
    ...(app.hosting ? [['Hosting requested.', app.subdomain ? app.subdomain + '.21id.uz' : t('Yes')] as const] : []),
    ['client type', app.client_type || 'public'],
    ['device flow', t(app.device_flow ? 'Yes' : 'No')],
    ['Privacy policy URL', app.privacy_url],
    ['Terms of use URL', app.tos_url],
    ['Public client ID', app.client_id || t('Pending')],
  ]
  return <Panel>
    {state.notice}
    <div className="manage-block">
      <p>{app.description}</p>
      {!admin && <ReviewState status={app.status} submitted={app.submitted_at} reviewed={app.reviewed_at} />}
      {admin && !!app.waiting_kinds?.length && <p className="muted">{app.waiting_kinds[0] === 'app' && app.submitted_at ? t('Waiting for review since {date}', { date: when(app.submitted_at) })
        : app.change_submitted_at && app.waiting_kinds.includes('app_change') ? t('Waiting for review since {date}', { date: when(app.change_submitted_at) }) : t('Waiting for review')}</p>}
      {app.review_reason && <p>{t('Review reason')} · {app.review_reason}</p>}
      {app.security_reviewed && <p><span className="chip verified">{t('reviewed')}</span></p>}
      <dl className="management-pairs">
        {pairs.map(([label, value]) => <div key={label}><dt className="cap">{t(label)}</dt>
          <dd>{value && /^https:\/\//i.test(value) ? <a href={value} target="_blank" rel="noopener noreferrer">{value}</a> : value || '—'}</dd></div>)}
      </dl>
      {developer && <a href={'/apps/' + app.id} className="button secondary">{t('Developer tools')}</a>}
    </div>
    {!admin && <Permissions scopes={app.scopes ?? []} reasons={app.scope_reasons} />}
    {!!app.changes?.length && <AppChanges changes={app.changes} />}
    {admin && <ReviewActions name={app.name} actions={app.actions ?? []} busy={state.busy} decide={(action, body) => void run(`${path}/${action}`, { ...body, revision: app.revision })} />}
    {admin && app.status === 'approved' && <div className="manage-block">
      <h3>{t('App directory')}</h3>
      <p>{t(app.directory_hidden ? 'Hidden from the public list on 21app.uz. The app itself still works.' : 'Everyone can find it on 21app.uz.')}</p>
      <div><Button disabled={state.busy} onClick={() => confirm.ask(t(app.directory_hidden ? 'Show {name} in the app directory?' : 'Hide {name} from the app directory?', { name: app.name }),
        () => { void run(`/apps/${encodeURIComponent(id)}/directory`, { hidden: !app.directory_hidden }, 'PATCH') })}>{t(app.directory_hidden ? 'Show in the directory' : 'Hide from the directory')}</Button></div>
    </div>}
    {(admin || app.owner) && <Managers names={app.managers} busy={state.busy} run={run} path={path + '/manager'} />}
    {app.status === 'approved' && <EditRequest key={app.scopes.join(' ')} app={app} busy={state.busy} submit={body => void run(path + '/change', body)} />}
    <div className="manage-block">
      <h3>{t('Recent authentications')}</h3>
      <Log rows={app.activity} />
    </div>
    {confirm.dialog}
  </Panel>
}

function PermissionTable({ id, account, done, name }: TabProps & { name: string }) {
  const t = useT()
  const { locale } = useLocale()
  const resource = useResource<AppPermissions>(`/admin/apps/${encodeURIComponent(id)}/permissions`, account)
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<{ scope: SpecialScope; on: boolean }>()
  const source = (item: AppPermission) => item.source === 'widget' ? t('Widget {name}', { name: item.origin || '—' })
    : item.source === 'action' ? t('Through the app {name}', { name: item.origin || '—' })
    : t(item.source === 'mini' ? 'Mini-app' : 'Sign-in with 21ID')
  return <Loaded resource={resource}>{data => {
    const change = (scope: SpecialScope, on: boolean, reason: string) => {
      setAsk(undefined)
      const others = data.special_scopes.filter(item => item !== scope)
      void state.run(async () => {
        await api(`/admin/mini-apps/${encodeURIComponent(id)}/special-scopes`, 'PUT', { scopes: on ? [...others, scope] : others, reason }, account)
        resource.reload()
        done()
      })
    }
    return <>
      <Panel title={t('What the app asks for')}>
        <p className="muted">{t('The reasons are the developer’s own words. Students see them before they agree.')}</p>
        <div className="table-wrap"><table className="data-table cards">
          <thead><tr><th>{t('Permission')}</th><th>{t('Where it is used')}</th><th>{t('Why the developer needs it')}</th><th>{t('Can students refuse?')}</th><th>{t('Students who allowed it')}</th></tr></thead>
          <tbody>{data.items.filter(item => item.source !== 'special').map((item, index) => <tr key={index}>
            <td data-label={t('Permission')}><span className="permission-name"><strong>{item.titles?.[locale] || item.titles?.en || item.scope}{item.sensitive && <span className="chip sensitive cell-chip">{t('Sensitive')}</span>}</strong><code>{item.scope}</code></span></td>
            <td data-label={t('Where it is used')}>{source(item)}</td>
            <td data-label={t('Why the developer needs it')}>{item.basic ? t('Basic sign-in') : item.reason || <span className="muted">{t('No reason given')}</span>}</td>
            <td data-label={t('Can students refuse?')}>{t(item.optional ? 'Yes, optional' : 'No, required')}</td>
            <td data-label={t('Students who allowed it')}>{item.granted_count ?? t('Not asked separately')}</td>
          </tr>)}</tbody>
        </table></div>
      </Panel>
      <Panel title={t('Special permissions')}>
        <p className="muted">{t('Developers cannot ask for these. Only an administrator turns them on, and every change needs a reason.')}</p>
        {state.notice}
        <ul className="special-switches">{specialScopes.map(scope => {
          const item = data.items.find(row => row.source === 'special' && row.scope === scope)
          const on = data.special_scopes.includes(scope)
          const usable = on || data.has_mini || scope === 'messages:images'
          return <li key={scope}><span>
            <strong>{t(specialTexts[scope][0])}</strong><small>{t(specialTexts[scope][1])}</small>
            {on && <small>{item?.granted_at ? item.granted_by ? t('Turned on {date} by {name}', { date: when(item.granted_at), name: item.granted_by }) : t('Turned on {date}', { date: when(item.granted_at) }) : t('Who turned it on was not recorded.')}</small>}
            {on && item?.reason && <small>{t('Reason')}: {item.reason}</small>}
          </span><Switch label={t(specialTexts[scope][0])} on={on} disabled={state.busy || !usable} change={next => setAsk({ scope, on: next })} /></li>
        })}</ul>
      </Panel>
      {ask && <ReasonDialog title={t(ask.on ? 'Turn on “{permission}” for {name}?' : 'Turn off “{permission}” for {name}?', { permission: t(specialTexts[ask.scope][0]), name })} confirm={t(ask.on ? 'Turn on' : 'Turn off')}
        submit={reason => change(ask.scope, ask.on, reason)} close={() => setAsk(undefined)} />}
    </>
  }}</Loaded>
}

function MessageUse({ id, account }: TabProps) {
  const t = useT()
  const resource = useResource<AppUsage>(`/admin/apps/${encodeURIComponent(id)}/usage?days=30`, account)
  return <Panel title={t('Messages in the last 30 days')}>
    <p className="muted">{t('Only administrators see these numbers. The developer is never told who refused or blocked messages.')}</p>
    <Loaded resource={resource}>{data => <>
      {data.days.length ? <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('Day')}</th><th>{t('Accepted')}</th><th>{t('Delivered')}</th><th>{t('Not delivered')}</th><th>{t('Refused')}</th><th>{t('Blocked by the student')}</th></tr></thead>
        <tbody>{data.days.map(row => <tr key={row.day}>
          <td data-label={t('Day')}><strong>{row.day}</strong></td>
          <td data-label={t('Accepted')}>{row.accepted}</td>
          <td data-label={t('Delivered')}>{row.delivered}</td>
          <td data-label={t('Not delivered')}>{row.suppressed}</td>
          <td data-label={t('Refused')}>{row.refused}</td>
          <td data-label={t('Blocked by the student')}>{row.blocked}</td>
        </tr>)}</tbody>
      </table></div> : <Empty icon={BarChart3} title={t('No messages in this time.')} />}
      <h3>{t('Daily limits')}</h3>
      <dl className="facts">
        <div><dt>{t('Between students, for the whole app')}</dt><dd>{data.limits.per_app}</dd></div>
        <div><dt>{t('From one student')}</dt><dd>{data.limits.per_sender}</dd></div>
        <div><dt>{t('To one student')}</dt><dd>{data.limits.per_recipient}</dd></div>
        <div><dt>{t('From the app itself, for the whole app')}</dt><dd>{data.limits.notices_per_app}</dd></div>
        <div><dt>{t('From the app itself, to one student')}</dt><dd>{data.limits.notices_per_recipient}</dd></div>
      </dl>
    </>}</Loaded>
  </Panel>
}

function UserNumbers({ id, account }: TabProps) {
  const t = useT()
  const resource = useResource<AppUsage>(`/admin/apps/${encodeURIComponent(id)}/usage?days=30`, account)
  return <Panel title={t('Users')}>
    <p className="muted">{t('Numbers only. Who uses the app is on the page of each student.')}</p>
    <Loaded resource={resource}>{data => <dl className="facts">
      <div><dt>{t('Students with access allowed')}</dt><dd>{data.consents}</dd></div>
      <div><dt>{t('Testers')}</dt><dd>{data.testers}</dd></div>
      <div><dt>{t('Students who blocked its messages')}</dt><dd>{data.blocks}</dd></div>
    </dl>}</Loaded>
  </Panel>
}

function OpenReports({ id, account, done, name }: TabProps & { name: string }) {
  const t = useT()
  const resource = useResource<AppReports>(`/admin/apps/${encodeURIComponent(id)}/reports`, account)
  const state = useAction(resource.reload)
  const [ask, setAsk] = useState<{ path: string; title: string }>()
  const resolve = (path: string, reason: string) => {
    setAsk(undefined)
    void state.run(async () => {
      await api(path, 'POST', { reason }, account)
      resource.reload()
      done()
    })
  }
  return <>
    {state.notice}
    <Loaded resource={resource}>{data => <>
      {data.mini.length > 0 && <Panel title={t('Reports about the app')}>
        <div className="manage-log">{data.mini.map(row => <div key={row.id}><span><strong>{row.reporter || '—'}</strong>: {row.reason}</span><small>{when(row.created_at)}</small></div>)}</div>
        <div><Button disabled={state.busy} onClick={() => setAsk({ path: `/admin/mini-apps/${encodeURIComponent(id)}/reports/resolve`, title: t('Resolve reports about {name}', { name }) })}>{t('Resolve')}</Button></div>
      </Panel>}
      {data.senders.map(row => <Panel key={row.sender_id} title={row.nickname || '—'} action={row.paused ? <span className="chip">{t('Notifications paused')}</span> : undefined}>
        <p>{t('This student wrote through the app and was reported.')} {t('Reports: {count}, people: {people}', { count: row.count, people: row.reporters })}</p>
        <div className="manage-actions">
          <a className="button secondary" href={`/admin/students/${encodeURIComponent(row.sender_id)}`}>{t('Open student')}</a>
          <Button disabled={state.busy} onClick={() => setAsk({ path: `/admin/reports/${encodeURIComponent(row.sender_id)}/resolve`, title: t('Resolve reports about {name}', { name: row.nickname }) })}>{t(row.paused ? 'Resolve and unpause' : 'Resolve')}</Button>
        </div>
      </Panel>)}
      {!data.mini.length && !data.senders.length && <Panel><Empty icon={BellOff} title={t('No open reports.')} /></Panel>}
    </>}</Loaded>
    {ask && <ReasonDialog title={ask.title} confirm={t('Resolve')} submit={reason => resolve(ask.path, reason)} close={() => setAsk(undefined)} />}
  </>
}

const refusals = /\.(reject|reject-change|suspend|revoke|hide)$/
/** Entries from before the change carry no values; that is said, not hidden. */
const incomplete = (row: AppHistoryRow) => !row.before && !row.after && !row.action.endsWith('.resolve')

function AppHistory({ id, account }: TabProps) {
  const t = useT()
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<CursorPage<AppHistoryRow>>(apiPath(`/admin/apps/${encodeURIComponent(id)}/history`, {}, after), account)
  // Special permissions are named as their switches are; their codes mean nothing to a reader.
  const value = (field: string, content: unknown) => field === 'status' && typeof content === 'string' ? t(words(content))
    : readable(field === 'special_scopes' && Array.isArray(content) ? content.map((scope: string) => Object.hasOwn(specialTexts, scope) ? t(specialTexts[scope as SpecialScope][0]) : scope) : content, t)
  return <Panel title={t('History')}>
    <p className="muted">{t('Everything sent for review and every decision, newest first.')}</p>
    <Loaded resource={resource}>{page => <>
      {page.items.length ? <ol className="app-history">{page.items.map((row, index) => <li key={index} data-refused={refusals.test(row.action) || undefined}>
        <strong>{t(historyNames[row.action] ?? words(row.action))}</strong>
        <small className="muted">{when(row.at)} · {row.actor || t('Name not recorded')}{row.target !== id && <> · <code className="manage-code">{row.target}</code></>}</small>
        {row.reason ? <p>{t('Reason')}: {row.reason}</p> : refusals.test(row.action) && <p className="muted">{t('No reason was recorded.')}</p>}
        {[...new Set([...Object.keys(row.before ?? {}), ...Object.keys(row.after ?? {})])].map(field => <dl className="manage-diff" key={field}>
          <dt>{t(fieldNames[field] ?? words(field))}</dt>
          {row.before && field in row.before && <dd><span className="muted">{t('Before')}</span> <s>{value(field, row.before[field])}</s></dd>}
          {row.after && field in row.after && <dd><span className="muted">{t('After')}</span> <strong>{value(field, row.after[field])}</strong></dd>}
        </dl>)}
        {incomplete(row) && <p className="muted">{t('What exactly changed was not recorded.')}</p>}
      </li>)}</ol> : <Empty icon={HistoryIcon} title={t('Nothing has happened yet.')} />}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
  </Panel>
}
