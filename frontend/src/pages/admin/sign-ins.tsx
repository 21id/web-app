import { CircleAlert, History } from 'lucide-react'
import { activityFilterKeys, apiPath, readQuery, signInFilterKeys, withDays, writeQuery } from '../../api-admin'
import type { CursorPage, SignInEvent, StudentFacets } from '../../api-admin'
import { Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, Pager, useResource, useSearchState, when } from './shared'

const methods: Record<string, string> = {
  email: 'School email', telegram: 'Telegram', tg_push: 'Telegram confirmation', passkey: 'Passkey', id_card: 'ID card', face: 'Face ID', qr: 'QR code', terminal: 'Terminal',
}
export const outcomes: Record<SignInEvent['outcome'], string> = { ok: 'Succeeded', failed: 'Failed', denied: 'Denied', expired: 'Timed out' }

export function useMethodLabel() {
  const t = useT()
  return (method: string | null) => method ? t(methods[method] ?? method) : '—'
}

export function Outcome({ outcome }: { outcome: SignInEvent['outcome'] }) {
  const t = useT()
  return <span className={`chip status-${outcome}`}>{outcome !== 'ok' && <CircleAlert size={13} aria-hidden />}{t(outcomes[outcome] ?? outcome)}</span>
}

/** The filter bar of a log: its values live in the address, keeping the other parameters. */
export function LogFilters({ keys, values, campuses, apply }: { keys: readonly string[]; values: Record<string, string>; campuses?: string[]; apply: (values: Record<string, string>) => void }) {
  const t = useT()
  const day = (value: string) => value.slice(0, 10)
  const select = (name: string, label: string, options: [string, string][]) => <label>{label}
    <select name={name} defaultValue={values[name]}>
      <option value="">{t('All')}</option>
      {values[name] && !options.some(([value]) => value === values[name]) && <option value={values[name]}>{values[name]}</option>}
      {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
    </select>
  </label>
  return <Form key={JSON.stringify(values)} className="form manage-filters" submit={form => apply(Object.fromEntries(keys.map(key => {
    const value = String(form.get(key) || '').trim()
    // An untouched day keeps the exact time of the link it came from.
    return [key, value && (key === 'from' || key === 'to') && day(values[key] ?? '') === value ? values[key] : value]
  })))}>
    {keys.includes('action') && <label>{t('Action starts with')}<input name="action" defaultValue={values.action} maxLength={80} pattern="[a-z0-9_.]*" placeholder="auth" /></label>}
    {keys.includes('outcome') && select('outcome', t('Result'), Object.entries(outcomes).map(([value, label]) => [value, t(label)]))}
    {keys.includes('method') && select('method', t('Method'), Object.entries(methods).map(([value, label]) => [value, t(label)]))}
    {keys.includes('side') && select('side', t('Direction'), [['by', t('Done by the student')], ['to', t('Done to the student')]])}
    {keys.includes('campus') && select('campus', t('Campus'), (campuses ?? []).map(value => [value, value]))}
    <label>{t('From date')}<input name="from" type="date" defaultValue={day(values.from ?? '')} /></label>
    <label>{t('To date')}<input name="to" type="date" defaultValue={day(values.to ?? '')} /></label>
    <Button type="submit" variant="primary">{t('Apply')}</Button>
  </Form>
}

export function SignInTable({ rows, student }: { rows: SignInEvent[]; student?: boolean }) {
  const t = useT()
  const method = useMethodLabel()
  if (!rows.length) return <Panel><Empty icon={History} title={t('No matching events.')} /></Panel>
  return <div className="table-wrap"><table className="data-table cards">
    <thead><tr>{student && <th>{t('Student')}</th>}<th>{t('Time')}</th><th>{t('Result')}</th><th>{t('Method')}</th><th>{t('App')}</th><th>{t('Device and place')}</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.id} className={row.outcome === 'ok' ? undefined : 'failed'}>
      {student && <td data-label={t('Student')}>{row.student
        ? <a className="cell-link" href={`/admin/students/${encodeURIComponent(row.student.id)}?tab=sign-ins`}>{row.student.nickname}<small>{row.student.campus}</small></a> : '—'}</td>}
      <td data-label={t('Time')} className="mono">{when(row.at)}</td>
      <td data-label={t('Result')}><Outcome outcome={row.outcome} />{row.outcome !== 'ok' && row.reason && <small className="cell-note">{row.reason}</small>}</td>
      <td data-label={t('Method')}>{method(row.method)}</td>
      <td data-label={t('App')}>{row.app ?? '—'}</td>
      <td data-label={t('Device and place')}>{row.device ?? '—'}<small className="cell-note">{[row.ip, row.place].filter(Boolean).join(' · ')}</small></td>
    </tr>)}</tbody>
  </table></div>
}

/** A cursor-paged log whose filters and position are part of the address. */
export function useLog<T>(base: string, keys: readonly string[], account: string, keep: Record<string, string> = {}) {
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, keys)
  const resource = useResource<CursorPage<T>>(apiPath(base, withDays(filters), after), account)
  const write = (values: Record<string, string>, trail: string[] = []) => setSearch(writeQuery({ ...keep, ...values }, trail))
  return {
    filters,
    resource,
    apply: (values: Record<string, string>) => write(values),
    pager: (next: string | null) => <Pager previous={after.length ? () => write(filters, after.slice(0, -1)) : undefined}
      next={next ? () => write(filters, [...after, next]) : undefined} />,
  }
}

export function SignInLog({ account }: { account: string }) {
  const facets = useResource<StudentFacets>('/admin/students/facets', account)
  const log = useLog<SignInEvent>('/admin/sign-ins', signInFilterKeys, account)
  return <>
    <Panel><LogFilters keys={signInFilterKeys} values={log.filters} campuses={facets.data?.campuses.map(row => row.value)} apply={log.apply} /></Panel>
    <Loaded resource={log.resource}>{page => <><SignInTable rows={page.items} student />{log.pager(page.next)}</>}</Loaded>
  </>
}

export function StudentSignIns({ account, id, keep }: { account: string; id: string; keep: Record<string, string> }) {
  const keys = signInFilterKeys.filter(key => key !== 'campus')
  const log = useLog<SignInEvent>(`/admin/students/${encodeURIComponent(id)}/sign-ins`, keys, account, keep)
  return <>
    <Panel><LogFilters keys={keys} values={log.filters} apply={log.apply} /></Panel>
    <Loaded resource={log.resource}>{page => <><SignInTable rows={page.items} />{log.pager(page.next)}</>}</Loaded>
  </>
}

export function StudentActivity({ account, id, keep }: { account: string; id: string; keep: Record<string, string> }) {
  const t = useT()
  const method = useMethodLabel()
  const log = useLog<SignInEvent>(`/admin/students/${encodeURIComponent(id)}/activity`, activityFilterKeys, account, keep)
  return <>
    <Panel><LogFilters keys={activityFilterKeys} values={log.filters} apply={log.apply} /></Panel>
    <Loaded resource={log.resource}>{page => <>
      {page.items.length ? <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('Action')}</th><th>{t('Time')}</th><th>{t('Result')}</th><th>{t('Done by')}</th><th>{t('Details')}</th></tr></thead>
        <tbody>{page.items.map(row => <tr key={row.id} className={row.outcome === 'ok' ? undefined : 'failed'}>
          <td data-label={t('Action')} className="mono">{row.action}</td>
          <td data-label={t('Time')} className="mono">{when(row.at)}</td>
          <td data-label={t('Result')}><Outcome outcome={row.outcome} /></td>
          <td data-label={t('Done by')}>{row.actor ? <>{row.actor.nickname || row.actor.id}{row.actor.admin && <span className="chip cell-chip">{t('Admin')}</span>}</> : '—'}</td>
          <td data-label={t('Details')}>{[row.method && method(row.method), row.app, row.reason].filter(Boolean).join(' · ') || '—'}<small className="cell-note">{[row.device, row.ip].filter(Boolean).join(' · ')}</small></td>
        </tr>)}</tbody>
      </table></div> : <Panel><Empty icon={History} title={t('No matching events.')} /></Panel>}
      {log.pager(page.next)}
    </>}</Loaded>
  </>
}
