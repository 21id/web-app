import { useState } from 'react'
import { BellOff, History } from 'lucide-react'
import { api } from '../../api'
import { apiPath, auditFilterKeys, auditPath, readQuery, writeQuery } from '../../api-admin'
import type { CursorPage } from '../../api-admin'
import { Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, Pager, ReasonDialog, useAction, useRefreshCounts, useResource, useSearchState, when } from './shared'

type Report = {
  sender_id: string
  nickname: string
  count: number
  reporters: number
  last_report_at: string
  paused: { reason: string; created_at: string; until: string | null } | null
  entries: { id: string; reporter: string; source: string; app: string | null; created_at: string }[]
}
type AppReport = { app_id: string; name: string; count: number; entries: { id: string; reporter: string; reason: string; created_at: string }[] }
type AuditRow = {
  id: string
  at: string
  actor_id: string | null
  actor: string | null
  subject_id: string | null
  subject: string | null
  action: string
  outcome: string
  service: string
  method: string | null
  ip: string | null
  user_agent: string | null
  meta: Record<string, unknown> | null
}

export function Reports({ account }: { account: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<CursorPage<Report> & { mini_apps?: AppReport[] }>(apiPath('/admin/reports', {}, after), account)
  const state = useAction()
  const [resolving, setResolving] = useState<Report>()
  const [resolvingApp, setResolvingApp] = useState<AppReport>()
  return <>
    <p className="muted">{t('Three different students reporting within 24 hours pause the sender’s notifications until you review.')}</p>
    {state.notice}
    <Loaded resource={resource}>{page => <>
      {page.items.map(report => <Panel key={report.sender_id} title={report.nickname} action={report.paused && <span className="chip">{t('Notifications paused')}</span>}>
        <p><a className="text-button" href={`/admin/students/${encodeURIComponent(report.sender_id)}`}>{t('Open student')}</a> · {t('Reports: {count}, people: {people}', { count: report.count, people: report.reporters })}</p>
        <div className="manage-log">
          {report.entries.map(entry => <div key={entry.id}>
            <span>{[entry.reporter, entry.app || entry.source].filter(Boolean).join(' · ')}</span>
            <small>{when(entry.created_at)}</small>
          </div>)}
        </div>
        <div><Button disabled={state.busy} onClick={() => setResolving(report)}>{report.paused ? t('Resolve and unpause') : t('Resolve')}</Button></div>
      </Panel>)}
      {page.mini_apps?.map(app => <Panel key={app.app_id} title={app.name} action={<span className="chip">{t('Mini-app')}</span>}>
        <p>{t('Open reports: {count}', { count: app.count })}</p>
        <div className="manage-log">{app.entries.map(entry => <div key={entry.id}>
          <span>{entry.reporter} · {entry.reason}</span><small>{when(entry.created_at)}</small>
        </div>)}</div>
        <div><Button disabled={state.busy} onClick={() => setResolvingApp(app)}>{t('Resolve')}</Button></div>
      </Panel>)}
      {!page.items.length && !page.mini_apps?.length && <Panel><Empty icon={BellOff} title={t('No open reports.')} /></Panel>}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
    {resolvingApp && <ReasonDialog title={t('Resolve reports about {name}', { name: resolvingApp.name })} confirm={t('Resolve')} close={() => setResolvingApp(undefined)} submit={reason => {
      const id = resolvingApp.app_id
      setResolvingApp(undefined)
      void state.run(async () => {
        await api(`/admin/mini-apps/${encodeURIComponent(id)}/reports/resolve`, 'POST', { reason }, account)
        resource.reload()
        refresh()
      })
    }} />}
    {resolving && <ReasonDialog title={t('Resolve reports about {name}', { name: resolving.nickname })} confirm={t('Resolve')} close={() => setResolving(undefined)} submit={reason => {
      const sender = resolving.sender_id
      setResolving(undefined)
      void state.run(async () => {
        await api(`/admin/reports/${encodeURIComponent(sender)}/resolve`, 'POST', { reason }, account)
        resource.reload()
        refresh()
      })
    }} />}
  </>
}

export function Audit({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, auditFilterKeys)
  const resource = useResource<CursorPage<AuditRow>>(auditPath(filters, after), account)
  return <>
    <Panel title={t('Search the audit log')}>
      <Form key={search} className="form manage-filters" submit={f => setSearch(writeQuery(Object.fromEntries(auditFilterKeys.map(key => [key, String(f.get(key) || '').trim()]))))}>
        <label>{t('Who did it')}<input name="actor" defaultValue={filters.actor} maxLength={64} placeholder={t('Nickname or ID')} /></label>
        <label>{t('About whom')}<input name="subject" defaultValue={filters.subject} maxLength={64} placeholder={t('Nickname or ID')} /></label>
        <label>{t('Action starts with')}<input name="action" defaultValue={filters.action} maxLength={64} placeholder="admin.student" /></label>
        <label>{t('Service')}<select name="service" defaultValue={filters.service}><option value="">{t('All')}</option>{['web', 'auth', 'bot'].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
        <label>{t('From date')}<input name="from" type="date" defaultValue={filters.from} /></label>
        <label>{t('To date')}<input name="to" type="date" defaultValue={filters.to} /></label>
        <Button type="submit" variant="primary">{t('Search')}</Button>
      </Form>
    </Panel>
    <Loaded resource={resource}>{page => <>
      {page.items.length ? <Panel>
        <div className="manage-log manage-audit">
          {page.items.map(row => <div key={row.id}>
            <span>
              <strong>{row.action}</strong> · {row.outcome}
              <small>{[row.actor && t('by {actor}', { actor: row.actor }), row.subject && t('about {subject}', { subject: row.subject }), row.service, row.method, row.ip].filter(Boolean).join(' · ')}</small>
              {(row.user_agent || row.meta && Object.keys(row.meta).length > 0) && <details><summary>{t('Details')}</summary><small>{row.user_agent}</small>{row.meta && <code>{JSON.stringify(row.meta)}</code>}</details>}
            </span>
            <small>{when(row.at)}</small>
          </div>)}
        </div>
      </Panel> : <Panel><Empty icon={History} title={t('No matching events.')} /></Panel>}
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined} next={page.next ? () => setSearch(writeQuery(filters, [...after, page.next!])) : undefined} />
    </>}</Loaded>
  </>
}

export function TribeMembers({ account }: { account: string }) {
  const t = useT()
  const resource = useResource<{ tribes: { campus: string; name: string; members: number }[] }>('/admin/card-settings', account)
  return <Panel title={t('Tribes')}>
    <Loaded resource={resource}>{({ tribes }) => tribes.length ? <dl className="management-pairs">
      {tribes.map(({ campus, name, members }) => <div key={campus + '/' + name}><dt>{name} · {campus}</dt><dd>{t('{count} students', { count: members })}</dd></div>)}
    </dl> : <p className="muted">{t('No tribes configured.')}</p>}</Loaded>
  </Panel>
}
