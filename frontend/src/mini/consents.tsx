import { useCallback, useState } from 'react'
import { AppWindow } from 'lucide-react'
import { api } from '../api'
import { errorText } from '../api-platform'
import { Button, Dialog, ErrorMessage, Panel } from '../components/ui'
import { formatDate, LoadState, useResource } from '../pages/developer-ui'
import { useLocale, useT } from '../i18n'
import { revokeConsent } from './api'
import type { MiniConsent } from './api'
import './mini.css'

/** Mini-apps the student allowed to read more than the basics, each revocable. */
export function MiniConsents({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const resource = useResource(useCallback(() => api<{ items: MiniConsent[] }>(`/mini-apps/consents?lang=${locale}`, 'GET', undefined, account), [account, locale]))
  const [confirm, setConfirm] = useState<MiniConsent>()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')

  async function revoke(app: MiniConsent) {
    setBusy(true)
    setFailure('')
    try {
      await revokeConsent(app.id, account)
      setConfirm(undefined)
      resource.reload()
    } catch (error) {
      setFailure(errorText(error))
    } finally {
      setBusy(false)
    }
  }

  return <Panel title={t('Mini-apps you allowed')}>
    {!resource.data ? <LoadState error={resource.error} loading={t('Loading your apps…')} retry={resource.reload} />
      : !resource.data.items.length ? <p className="muted">{t('No mini-app has extra access to your data.')}</p>
      : <ul className="item-list">{resource.data.items.map(app => <li className="list-row" key={app.id}>
        <span className="tile-icon app-icon">{app.icon_url ? <img src={app.icon_url} alt="" /> : <AppWindow size={20} aria-hidden />}</span>
        <div className="row-copy"><strong>{app.name}</strong><span>{app.scopes.map(scope => scope.title).join(', ')}</span><span>{t('Allowed {date}', { date: formatDate(app.granted_at) })}</span></div>
        <Button disabled={busy} onClick={() => { setFailure(''); setConfirm(app) }}>{t('Revoke access')}</Button>
      </li>)}</ul>}
    {confirm && <Dialog title={t('Revoke access for {name}?', { name: confirm.name })} close={() => setConfirm(undefined)}>
      <p className="muted">{t('The app is signed out and must ask again.')}</p><ErrorMessage>{t(failure)}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy} onClick={() => { void revoke(confirm) }}>{busy ? t('Working…') : t('Revoke access')}</Button></div>
    </Dialog>}
  </Panel>
}
