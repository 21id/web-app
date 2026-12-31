import { useCallback, useState } from 'react'
import { Link2, Shield } from 'lucide-react'
import { errorText, appBlock, blockApp, connectedInfo, disconnectApp, fetchScopes, listBlocks, localized, reportApp, unblockApp } from '../api-platform'
import type { AppBlock, ConnectedGrant, ConnectedInfo, ScopeInfo } from '../api-platform'
import { api } from '../api'
import type { Student } from '../api'
import { Button, Dialog, Empty, ErrorMessage, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { revokeConsent } from '../mini/api'
import type { MiniConsent } from '../mini/api'
import { formatDate, LoadState, useResource } from './developer-ui'
import { ReasonDialog } from './admin/shared'
import { AppMessagesPreference } from './app-notification-settings'
import { BlockedList } from './profile-security'

interface ConnectedApp extends ConnectedGrant {
  /** Holds live permissions; otherwise the student only signed in with it. */
  access: boolean
  /** The answer given when its mini-app was opened. */
  mini?: MiniConsent
}

/** One row per app, whether it was allowed at sign-in, inside 21ID or both. */
export function connectedApps(grants: ConnectedGrant[], signedIn: ConnectedGrant[], consents: MiniConsent[] = []): ConnectedApp[] {
  const rows = new Map<string, ConnectedApp>(signedIn.map(row => [row.client_id, { ...row, access: false }]))
  for (const grant of grants) rows.set(grant.client_id, { ...rows.get(grant.client_id), ...grant, access: true })
  for (const mini of consents) {
    const row = rows.get(mini.id)
    const scopes = [...new Set([...(row?.access ? row.scopes : []), ...mini.scopes.map(scope => scope.id)])]
    rows.set(mini.id, { granted_at: mini.granted_at, ...row, client_id: mini.id, name: mini.name || row?.name || mini.id, scopes, access: true, mini })
  }
  return [...rows.values()]
}

/** What an app does with a permission, as a student would sort it. */
const sends = ['messages:send']
const kept = ['offline_access']

export function ConnectedAppCard({ app, catalog, info, block, busy, disconnect, toggleBlock, report }: {
  app: ConnectedApp; catalog: ScopeInfo[]; info?: ConnectedInfo; block?: AppBlock; busy: boolean; disconnect: () => void; toggleBlock: () => void; report?: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const rows = app.scopes.map(id => {
    const scope = catalog.find(item => item.id === id)
    const asked = app.mini?.scopes.find(item => item.id === id)
    return { id, title: (scope && localized(scope.titles, locale)) || asked?.title || id, sensitive: scope?.sensitive ?? asked?.sensitive ?? false, provider: scope?.provider, reason: info?.reasons[id] }
  })
  const group = (id: string) => id.startsWith('app.') ? 'through' : sends.includes(id) ? 'send' : kept.includes(id) ? 'kept' : 'see'
  const list = (title: string, items: typeof rows) => items.length > 0 && <><strong>{title}</strong><ul className="permission-list">{items.map(row => <li key={row.id}>
    <span className="scope-title">{row.title}{row.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</span>
    {row.provider && <small>{t('Through {provider}', { provider: row.provider.name })}</small>}
    {row.reason && <small>{t('Why: {reason}', { reason: row.reason })}</small>}
  </li>)}</ul></>
  const messages = rows.filter(row => group(row.id) === 'send')
  return <Panel className="connected-card">
    <div className="action-head"><h2>{app.name}</h2>
      {!app.access && <span className="chip">{t('Signed in only')}</span>}
      {block && <span className="chip danger-chip">{t('Messages blocked')}</span>}</div>
    {(app.granted_at || app.last_used_at) && <p className="muted">{[
      app.granted_at && t('Connected since {date}', { date: formatDate(app.granted_at) }),
      app.last_used_at && t('Last used {date}', { date: formatDate(app.last_used_at) }),
    ].filter(Boolean).join(' · ')}</p>}
    {!!app.devices?.length && <p className="muted">{t('Authorized from {devices}', { devices: app.devices.join(', ') })}</p>}
    {list(t('What it can see'), rows.filter(row => group(row.id) === 'see'))}
    {list(t('What it can do through other apps'), rows.filter(row => group(row.id) === 'through'))}
    {(info || messages.length > 0) && <><strong>{t('What it can send')}</strong><ul className="permission-list">
      {info?.notices && <li>{t('Messages to you in Telegram. An administrator approved their text.')}</li>}
      {info?.moderated && <li>{t('Messages from other students to you. An administrator reads each one first.')}</li>}
      {messages.map(row => <li key={row.id}>{t('Messages to other students in your name.')}{row.reason && <small> {t('Why: {reason}', { reason: row.reason })}</small>}</li>)}
      {!info?.notices && !info?.moderated && !messages.length && <li>{t('Nothing. It cannot send messages.')}</li>}
    </ul></>}
    {rows.some(row => group(row.id) === 'kept') && <p className="muted">{t('It keeps this access when you are not using it, until you turn it off.')}</p>}
    <div className="actions-row">
      <Button disabled={busy} onClick={disconnect}>{t('Turn off')}</Button>
      <Button disabled={busy} onClick={toggleBlock}>{block ? t('Allow messages') : t('Block messages')}</Button>
      {info && report && <Button disabled={busy || info.reported} onClick={report}>{info.reported ? t('Reported') : t('Report')}</Button>}
    </div>
  </Panel>
}

export function ConnectedApps({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const me = useResource(useCallback(() => api<Student>('/me', 'GET', undefined, account), [account]))
  const blocks = useResource(useCallback(() => listBlocks(account), [account]))
  const consents = useResource(useCallback(() => api<{ items: MiniConsent[] }>(`/mini-apps/consents?lang=${locale}`, 'GET', undefined, account), [account, locale]))
  const catalog = useResource(fetchScopes)
  // Explains the list. Without it the list still works.
  const details = useResource(useCallback(() => connectedInfo(account), [account]))
  const [confirm, setConfirm] = useState<ConnectedApp>()
  const [reporting, setReporting] = useState<ConnectedInfo>()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const [done, setDone] = useState('')
  const [blocksChanged, setBlocksChanged] = useState(0)
  const appBlocks = blocks.data?.items.filter(row => row.kind === 'app') ?? []

  async function run(operation: () => Promise<unknown>, reload: () => void) {
    setBusy(true)
    setFailure('')
    setDone('')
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

  if (!me.data || !blocks.data || !catalog.data || !consents.data) {
    return <Panel title={t('Connected apps')}><LoadState error={me.error || blocks.error || catalog.error || consents.error} loading={t('Loading your apps…')} retry={() => { me.reload(); blocks.reload(); catalog.reload(); consents.reload() }} /></Panel>
  }
  const signedIn = me.data.signed_in ?? []
  const apps = connectedApps(me.data.grants, signedIn, consents.data.items)
  // Turning an app off at sign-in also ends its mini-app; one that was only opened inside 21ID has its own answer.
  const turnOff = (app: ConnectedApp) => [...me.data!.grants, ...signedIn].some(row => row.client_id === app.client_id) ? disconnectApp(app.client_id, account) : revokeConsent(app.client_id, account)
  return <>
    <ErrorMessage>{t(failure || me.error || blocks.error || consents.error)}</ErrorMessage>
    {done && <p className="chip verified" role="status">{done}</p>}
    {me.data.grants_available === false && <Panel><Empty icon={Shield} title={t('Permissions are unavailable')}>{t('Try again in a moment.')}</Empty><Button onClick={me.reload}>{t('Try again')}</Button></Panel>}
    {apps.length === 0 ? me.data.grants_available !== false && <Panel title={t('Connected apps')}><Empty icon={Link2} title={t('No connected apps')}>{t('Apps you sign into with 21ID will appear here.')}</Empty></Panel>
      : apps.map(app => {
        const block = appBlock(appBlocks, app.client_id)
        const info = details.data?.find(row => row.id === app.client_id || row.test_client_id === app.client_id)
        return <ConnectedAppCard key={app.client_id} app={app} catalog={catalog.data!} info={info} block={block} busy={busy}
          disconnect={() => { setFailure(''); setConfirm(app) }} report={() => setReporting(info)}
          toggleBlock={() => { void run(() => block ? unblockApp(block.id, account) : blockApp(app.client_id, account), () => { blocks.reload(); setBlocksChanged(value => value + 1) }) }} />
      })}
    <AppMessagesPreference account={account} />
    <BlockedList key={blocksChanged} account={account} changed={blocks.reload} />
  {confirm && <Dialog title={t('Turn off {name}?', { name: confirm.name })} close={() => setConfirm(undefined)}>
    <p className="muted">{t('It is signed out and loses access to your data. To use it again, you allow it again.')}</p><ErrorMessage>{t(failure)}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button>
      <Button variant="danger" disabled={busy} onClick={() => { void run(() => turnOff(confirm), () => { me.reload(); consents.reload() }) }}>{busy ? t('Working…') : t('Turn off')}</Button></div>
  </Dialog>}
  {reporting && <ReasonDialog title={t('Report {name}', { name: reporting.name })} note={t('Tell administrators what is wrong. The developer does not see who reported.')} confirm={t('Send report')} close={() => setReporting(undefined)} submit={reason => {
    setReporting(undefined)
    void run(() => reportApp(reporting.id, reason, account), () => { setDone(t('Report sent. Administrators will look at it.')); details.reload() })
  }} />}
  </>
}
