import { useCallback, useState } from 'react'
import { KeyRound, Link2, Shield } from 'lucide-react'
import { errorText, appBlock, blockApp, disconnectApp, fetchScopes, listBlocks, localized, unblockApp } from '../api-platform'
import type { AppBlock, ConnectedGrant, ScopeInfo } from '../api-platform'
import { api } from '../api'
import type { Student } from '../api'
import { Button, Dialog, Empty, ErrorMessage, Heading, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { formatDate, LoadState, useResource } from './developer-ui'
import { MiniConsents } from '../mini/consents'

export interface ConnectedApp extends ConnectedGrant {
  /** Holds live permissions; otherwise the student only signed in with it. */
  access: boolean
}

export function connectedApps(grants: ConnectedGrant[], signedIn: ConnectedGrant[]): ConnectedApp[] {
  const rows = new Map<string, ConnectedApp>(signedIn.map(row => [row.client_id, { ...row, access: false }]))
  for (const grant of grants) rows.set(grant.client_id, { ...rows.get(grant.client_id), ...grant, access: true })
  return [...rows.values()]
}

export function ConnectedAppCard({ app, catalog, block, busy, disconnect, toggleBlock }: {
  app: ConnectedApp; catalog: ScopeInfo[]; block?: AppBlock; busy: boolean; disconnect: () => void; toggleBlock: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const rows = app.scopes.map(id => ({ id, scope: catalog.find(item => item.id === id) }))
  const own = rows.filter(row => !row.id.startsWith('app.'))
  const through = rows.filter(row => row.id.startsWith('app.'))
  const lastUsed = app.last_used_at ?? app.granted_at
  const item = ({ id, scope }: typeof rows[number]) => <li key={id}>
    <span className="scope-title">{(scope && localized(scope.titles, locale)) || id}{scope?.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</span>
    {scope?.provider && <small>{t('Through {provider}', { provider: scope.provider.name })}</small>}
  </li>
  return <Panel className="connected-card">
    <div className="action-head"><h2>{app.name}</h2>
      {!app.access && <span className="chip">{t('Signed in only')}</span>}
      {block && <span className="chip danger-chip">{t('Messages blocked')}</span>}</div>
    {lastUsed && <p className="muted">{app.last_used_at ? t('Last used {date}', { date: formatDate(lastUsed) }) : t('Allowed {date}', { date: formatDate(lastUsed) })}</p>}
    {!!app.devices?.length && <p className="muted">{t('Authorized from {devices}', { devices: app.devices.join(', ') })}</p>}
    {own.length > 0 && <><strong>{t('Can see and do')}</strong><ul className="permission-list">{own.map(item)}</ul></>}
    {through.length > 0 && <><strong>{t('Through other apps')}</strong><ul className="permission-list">{through.map(item)}</ul></>}
    <div className="actions-row">
      <Button disabled={busy} onClick={disconnect}>{t('Disconnect')}</Button>
      <Button disabled={busy} onClick={toggleBlock}>{block ? t('Allow messages') : t('Block messages')}</Button>
    </div>
  </Panel>
}

export function ConnectedApps({ account }: { account: string }) {
  const t = useT()
  const me = useResource(useCallback(() => api<Student>('/me', 'GET', undefined, account), [account]))
  const blocks = useResource(useCallback(() => listBlocks(account), [account]))
  const catalog = useResource(fetchScopes)
  const [confirm, setConfirm] = useState<ConnectedApp>()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const appBlocks = blocks.data?.items.filter(row => row.kind === 'app') ?? []

  async function run(operation: () => Promise<unknown>, reload: () => void) {
    setBusy(true)
    setFailure('')
    try {
      await operation()
      setConfirm(undefined)
      reload()
    } catch (problem) {
      setFailure(errorText(problem))
    } finally {
      setBusy(false)
    }
  }

  const heading = <Heading title={t('Connected apps')} subtitle={t('See what each app can see and do in your name.')} />
  if (!me.data || !blocks.data || !catalog.data) {
    return <>{heading}<Panel><LoadState error={me.error || blocks.error || catalog.error} loading={t('Loading your apps…')} retry={() => { me.reload(); blocks.reload(); catalog.reload() }} /></Panel></>
  }
  const apps = connectedApps(me.data.grants, me.data.signed_in ?? [])
  const others = appBlocks.filter(row => !apps.some(app => appBlock([row], app.client_id)))
  return <>{heading}<div className="stack">
    <ErrorMessage>{t(failure || me.error || blocks.error)}</ErrorMessage>
    {me.data.grants_available === false && <Panel><Empty icon={Shield} title={t('Permissions are unavailable')}>{t('Try again in a moment.')}</Empty><Button onClick={me.reload}>{t('Try again')}</Button></Panel>}
    {apps.length === 0 ? me.data.grants_available !== false && <Panel><Empty icon={Link2} title={t('No connected apps')}>{t('Apps you sign into with 21ID will appear here.')}</Empty></Panel>
      : apps.map(app => {
        const block = appBlock(appBlocks, app.client_id)
        return <ConnectedAppCard key={app.client_id} app={app} catalog={catalog.data!} block={block} busy={busy}
          disconnect={() => { setFailure(''); setConfirm(app) }}
          toggleBlock={() => { void run(() => block ? unblockApp(block.id, account) : blockApp(app.client_id, account), blocks.reload) }} />
      })}
    {others.length > 0 && <Panel title={t('Blocked apps')}><ul className="item-list">{others.map(row => <li className="list-row" key={row.id}>
      <KeyRound size={18} aria-hidden /><strong className="row-copy">{row.name}</strong>
      <Button disabled={busy} onClick={() => { void run(() => unblockApp(row.id, account), blocks.reload) }}>{t('Allow messages')}</Button>
    </li>)}    </ul></Panel>}
    <MiniConsents account={account} />
  </div>
  {confirm && <Dialog title={t('Disconnect {name}?', { name: confirm.name })} close={() => setConfirm(undefined)}>
    <p className="muted">{t('The app will need your permission again to access your account.')}</p><ErrorMessage>{t(failure)}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button>
      <Button variant="danger" disabled={busy} onClick={() => { void run(() => disconnectApp(confirm.client_id, account), me.reload) }}>{busy ? t('Working…') : t('Disconnect')}</Button></div>
  </Dialog>}
  </>
}
