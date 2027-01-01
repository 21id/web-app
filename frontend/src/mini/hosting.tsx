import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { errorText } from '../api-platform'
import { Button, Dialog, ErrorMessage, Panel } from '../components/ui'
import { LoadState } from '../pages/developer-ui'
import { useAction, useResource, when } from '../pages/admin/shared'
import { useT } from '../i18n'
import './mini.css'

interface Deployment { version: number | string; created_at: string; by: string; by_name?: string | null; size: number; active: boolean; compatibility_date?: string; compatibility_flags?: string[] }
interface LogLine { seq: number; at: string; level: string; message: string }
interface Usage { running: boolean; db_bytes: number; kv_bytes: number; static_bytes: number; versions: number; requests_today: number }

const logPage = 1000
const size = (bytes: number) => bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`

function Deployments({ base, account }: { base: string; account: string }) {
  const t = useT()
  const resource = useResource<{ items: Deployment[] }>(`${base}/deployments`, account)
  const state = useAction()
  const [target, setTarget] = useState<Deployment>()

  return <Panel title={t('Deployments')} action={<Button onClick={resource.reload}>{t('Refresh')}</Button>}>
    {state.notice}
    {!resource.data ? <LoadState error={resource.error ? errorText(resource.error) : ''} loading={t('Loading…')} retry={resource.reload} />
      : !resource.data.items.length ? <p className="muted">{t('No deployments yet. Run 21id deploy.')}</p>
      : <ul className="item-list">{resource.data.items.map(item => <li className="list-row" key={item.version}>
        <div className="row-copy"><strong>{t('Version {version}', { version: item.version })}</strong><span>{[when(item.created_at), item.by_name ?? item.by, size(item.size),
          item.compatibility_date && t('Compatibility date {date}', { date: [item.compatibility_date, ...item.compatibility_flags ?? []].join(' ') })].filter(Boolean).join(' · ')}</span></div>
        {item.active ? <span className="chip verified">{t('Live')}</span> : <Button disabled={state.busy} onClick={() => setTarget(item)}>{t('Roll back')}</Button>}
      </li>)}</ul>}
    {target && <Dialog title={t('Roll back to version {version}?', { version: target.version })} close={() => setTarget(undefined)}>
      <p className="muted">{t('Students get this version at once.')}</p>
      <div className="dialog-actions"><Button onClick={() => setTarget(undefined)}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={state.busy} onClick={() => {
          const { version } = target
          setTarget(undefined)
          void state.run(() => api(`${base}/rollback`, 'POST', { version }, account)).then(done => { if (done) resource.reload() })
        }}>{t('Roll back')}</Button></div>
    </Dialog>}
  </Panel>
}

function Logs({ base, account }: { base: string; account: string }) {
  const t = useT()
  const [lines, setLines] = useState<LogLine[]>()
  const [error, setError] = useState('')
  const last = useRef(0)
  const running = useRef(false)
  const load = useCallback(async () => {
    if (running.current) return
    running.current = true
    setError('')
    try {
      // Only lines after the last one shown are asked for.
      const { items } = await api<{ items: LogLine[] }>(`${base}/logs?limit=${logPage}${last.current ? `&after=${last.current}` : ''}`, 'GET', undefined, account)
      last.current = items.at(-1)?.seq ?? last.current
      setLines(previous => [...previous ?? [], ...items].slice(-logPage))
    } catch (problem) {
      setError(errorText(problem))
    } finally {
      running.current = false
    }
  }, [base, account])
  useEffect(() => { void load() }, [load])

  return <Panel title={t('Runtime logs')} action={<Button onClick={() => { void load() }}>{t('Refresh')}</Button>}>
    <ErrorMessage>{t(error)}</ErrorMessage>
    {!lines ? !error && <p className="muted" role="status">{t('Loading…')}</p>
      : !lines.length ? <p className="muted">{t('No log lines yet.')}</p>
      : <ul className="mini-logs" tabIndex={0}>{lines.map(line => <li key={line.seq}><small>{when(line.at)}</small><code>{line.level}</code><span>{line.message}</span></li>)}</ul>}
  </Panel>
}

function UsagePanel({ base, account }: { base: string; account: string }) {
  const t = useT()
  const resource = useResource<Usage>(`${base}/usage`, account)
  const data = resource.data
  return <Panel title={t('Usage')} action={<Button onClick={resource.reload}>{t('Refresh')}</Button>}>
    {!data ? <LoadState error={resource.error ? errorText(resource.error) : ''} loading={t('Loading…')} retry={resource.reload} />
      : <dl className="facts">{([
        ['Status', t(data.running ? 'Running' : 'Stopped when idle')], ['Requests today', data.requests_today], ['Database', size(data.db_bytes)],
        ['Key-value storage', size(data.kv_bytes)], ['Static files', size(data.static_bytes)], ['Stored versions', data.versions],
      ] as const).map(([name, value]) => <div key={name}><dt>{t(name)}</dt><dd>{value}</dd></div>)}</dl>}
  </Panel>
}

/** What 21ID runs for a hosted app. */
export function Hosting({ id, account }: { id: string; account: string }) {
  const base = `/apps/${encodeURIComponent(id)}/mini`
  return <><Deployments base={base} account={account} /><UsagePanel base={base} account={account} /><Logs base={base} account={account} /></>
}
