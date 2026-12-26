import { CircleAlert, CircleCheck, ChevronRight } from 'lucide-react'
import { lastDays } from '../../api-admin'
import type { Counts, Overview } from '../../api-admin'
import { CampusEmblem } from '../../components/campus-emblem'
import { CountUp } from '../../components/count'
import { Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Loaded, useResource } from './shared'

const students = (campus: string, wave?: string) => '/admin/students?' + new URLSearchParams(wave ? { campus, wave } : { campus })
/** The overview counts UTC days, so the link asks for exactly that day. */
export const dayLink = (day: string, outcome?: string) => '/admin/sign-ins?' + new URLSearchParams({ ...(outcome ? { outcome } : {}), from: `${day}T00:00:00Z`, to: `${day}T23:59:59.999Z` })
const shortDay = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' })

function Figure({ href, label, value, alert }: { href?: string; label: string; value: number; alert?: boolean }) {
  const body = <><strong><CountUp value={value} /></strong><span>{label}</span></>
  return href ? <a className="figure" data-alert={alert || undefined} href={href}>{body}</a>
    : <div className="figure" data-alert={alert || undefined}>{body}</div>
}

function Chart({ label, rows }: { label: string; rows: { day: string; total: number; bad: number; href?: string; badHref?: string; name: string }[] }) {
  const max = Math.max(1, ...rows.map(row => row.total))
  return <div className="chart">
    <div className="chart-bars" role="group" aria-label={label}>
      {rows.map(row => {
        const bars = <><i style={{ height: `${row.total / max * 100}%` }}>{row.bad > 0 && <b style={{ height: `${row.bad / row.total * 100}%` }} />}</i></>
        return row.href ? <a key={row.day} href={row.href} aria-label={row.name} title={row.name}>{bars}</a>
          : <span key={row.day} role="img" aria-label={row.name} title={row.name}>{bars}</span>
      })}
    </div>
    <div className="chart-axis" aria-hidden><span>{rows[0] && shortDay(rows[0].day)}</span><span>{max}</span><span>{rows.length > 0 && shortDay(rows[rows.length - 1].day)}</span></div>
  </div>
}

export function OverviewContent({ data, counts, today }: { data: Overview; counts: Counts; today?: Date }) {
  const t = useT()
  const days = lastDays(30, today)
  const signIns = new Map(data.sign_ins.map(row => [row.day, row]))
  const registered = new Map(data.registrations.map(row => [row.day, row.count]))
  const now = signIns.get(days[29]) ?? { ok: 0, failed: 0 }
  const newStudents = days.reduce((total, day) => total + (registered.get(day) ?? 0), 0)
  const { school21, queues, hosting } = data

  const attention: [string, string][] = []
  if (!school21.configured) attention.push([t('School 21 sign-in is not configured.'), '/admin/settings/audit?action=admin.student.sync'])
  else if (school21.login_failing) attention.push([t('School 21 rejects the service account. Platform updates are waiting.'), '/admin/settings/audit?action=admin.student.sync'])
  if (now.failed >= 5 && now.failed * 4 >= now.ok) attention.push([t('Failed sign-ins today: {count}', { count: now.failed }), dayLink(days[29], 'failed')])
  const reviews: [number | undefined, string, string][] = [
    [counts.card_applications, 'Card applications to review: {count}', '/admin/cards'],
    [(counts.apps ?? 0) + (counts.app_changes ?? 0) + (counts.app_actions ?? 0), 'App requests to review: {count}', '/admin/apps'],
    [counts.community_suggestions, 'Community suggestions: {count}', '/admin/communities'],
    [counts.notification_templates, 'Notification texts to review: {count}', '/admin/settings'],
    [counts.reports, 'Open reports: {count}', '/admin/settings/reports'],
  ]
  for (const [count, text, href] of reviews) if (count) attention.push([t(text, { count }), href])

  return <>
    <div className="figure-row">
      <Figure href="/admin/students" label={t('Verified students')} value={data.students.total} />
      <Figure label={t('Registered in 30 days')} value={newStudents} />
      <Figure href={dayLink(days[29], 'ok')} label={t('Sign-ins today')} value={now.ok} />
      <Figure href={dayLink(days[29], 'failed')} label={t('Failed sign-ins today')} value={now.failed} alert={now.failed > 0} />
      <Figure label={t('Blocked the bot')} value={data.bot_blocked} />
    </div>
    <div className="overview-grid">
      <Panel title={t('Needs attention')} className="overview-attention">
        {attention.length ? <ul className="attention">{attention.map(([text, href]) => <li key={text}><a href={href}><CircleAlert size={18} aria-hidden /><span>{text}</span><ChevronRight size={16} aria-hidden /></a></li>)}</ul>
          : <p className="all-set"><CircleCheck size={20} aria-hidden />{t('Nothing needs attention.')}</p>}
      </Panel>
      <Panel title={t('State')} className="overview-state">
        <dl className="state-list">
          <div><dt>School 21</dt><dd data-bad={!school21.configured || school21.login_failing || undefined}>{t(!school21.configured ? 'Not configured' : school21.login_failing ? 'Sign-in failing' : school21.signed_in ? 'Signed in' : 'Idle')}</dd></div>
          <div><dt>{t('Privileged reads')}</dt><dd>{t(school21.privileged_reads ? 'Enabled' : 'Disabled')}</dd></div>
          <div><dt>{t('App hosting')}</dt><dd data-bad={!hosting.configured || undefined}>{t(hosting.configured ? 'Configured' : 'Not configured')}</dd></div>
          <div><dt>{t('Hosted apps')}</dt><dd><a href="/admin/apps/mini">{hosting.hosted_apps}</a></dd></div>
        </dl>
        <h3>{t('Queues')}</h3>
        <dl className="state-list">
          <div><dt>{t('Messages to deliver')}</dt><dd><a href="/admin/messages?status=sending">{queues.broadcast_deliveries}</a></dd></div>
          <div><dt>{t('Platform updates')}</dt><dd><a href="/admin/settings/audit?action=admin.student.sync">{queues.sync_jobs}</a></dd></div>
          <div><dt>{t('Notifications')}</dt><dd>{queues.notifications}</dd></div>
          <div><dt>{t('Student to student')}</dt><dd>{queues.peer_actions}</dd></div>
        </dl>
      </Panel>
      <Panel title={t('Sign-ins, last 30 days')} className="overview-signins">
        <Chart label={t('Sign-ins, last 30 days')} rows={days.map(day => {
          const row = signIns.get(day) ?? { ok: 0, failed: 0 }
          return { day, total: row.ok + row.failed, bad: row.failed, href: dayLink(day), name: t('{day}: {ok} succeeded, {failed} failed', { day: shortDay(day), ok: row.ok, failed: row.failed }) }
        })} />
        <table className="data-table week"><thead><tr><th>{t('Day')}</th><th>{t('Succeeded')}</th><th>{t('Failed')}</th><th>{t('Registrations')}</th></tr></thead>
          <tbody>{days.slice(-7).reverse().map(day => {
            const row = signIns.get(day) ?? { ok: 0, failed: 0 }
            return <tr key={day}><td>{shortDay(day)}</td><td><a href={dayLink(day, 'ok')}>{row.ok}</a></td><td data-bad={row.failed > 0 || undefined}><a href={dayLink(day, 'failed')}>{row.failed}</a></td><td>{registered.get(day) ?? 0}</td></tr>
          })}</tbody>
        </table>
      </Panel>
      <Panel title={t('Registrations, last 30 days')} className="overview-registrations">
        <Chart label={t('Registrations, last 30 days')} rows={days.map(day => ({ day, total: registered.get(day) ?? 0, bad: 0, name: `${shortDay(day)}: ${registered.get(day) ?? 0}` }))} />
      </Panel>
      <Panel title={t('Students by campus and wave')} className="overview-campuses">
        <ul className="campus-list">{[...data.students.by_campus].sort((a, b) => b.total - a.total).map(row => <li key={row.campus}>
          <CampusEmblem campus={row.campus} size={28} />
          {row.campus ? <a className="campus-name" href={students(row.campus)}>{row.campus}<strong>{row.total}</strong></a>
            : <span className="campus-name">{t('No campus')}<strong>{row.total}</strong></span>}
          <span className="wave-chips">{row.waves.map(wave => wave.wave && row.campus
            ? <a key={wave.wave} className="chip" href={students(row.campus, wave.wave)}>{wave.wave}<b>{wave.count}</b></a>
            : <span key={wave.wave} className="chip">{wave.wave || t('No wave')}<b>{wave.count}</b></span>)}</span>
        </li>)}</ul>
      </Panel>
    </div>
  </>
}

export function AdminOverview({ account, counts }: { account: string; counts: Counts }) {
  const resource = useResource<Overview>('/admin/overview', account)
  return <Loaded resource={resource}>{data => <OverviewContent data={data} counts={counts} />}</Loaded>
}
