import { useCallback, useState } from 'react'
import { KeyRound, Plus } from 'lucide-react'
import { errorText, createKey, listKeys, needsRecentSignIn, revokeKey, rotateClientSecret } from '../api-platform'
import type { ApiKey, DeveloperApp, Environment, KeyMode } from '../api-platform'
import { RecentSignIn } from '../components/recent-sign-in'
import { Button, Dialog, Empty, ErrorMessage, Panel, Row } from '../components/ui'
import { useT } from '../i18n'
import { formatDate, LoadState, Outcome, SecretReveal, useResource } from './developer-ui'

export function KeyList({ keys, busy, revoke }: { keys: ApiKey[]; busy: boolean; revoke: (key: ApiKey) => void }) {
  const t = useT()
  return <ul className="item-list">{keys.map(key => <Row key={key.id} icon={KeyRound} title={`${key.prefix}…`} detail={[
    t('Created {date}', { date: formatDate(key.created_at) }),
    key.last_used_at ? t('Last used {date}', { date: formatDate(key.last_used_at) }) : t('Never used'),
  ].join(' · ')}>
    <span className={`chip ${key.mode === 'live' ? 'verified' : ''}`}>{key.mode === 'live' ? t('Live') : t('Test')}</span>
    {key.revoked_at ? <span className="chip">{t('Revoked')}</span> : <Button disabled={busy} onClick={() => revoke(key)}>{t('Revoke')}</Button>}
  </Row>)}</ul>
}

export function ApiKeys({ appId, account }: { appId: string; account: string }) {
  const t = useT()
  const { data, error, reload } = useResource(useCallback(() => listKeys(appId, account), [appId, account]))
  const [secret, setSecret] = useState('')
  const [revoking, setRevoking] = useState<ApiKey>()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const [reauth, setReauth] = useState(false)
  const [mode, setMode] = useState<KeyMode>('test')
  const [revoked, setRevoked] = useState('')

  async function run(operation: () => Promise<void>) {
    setBusy(true)
    setFailure('')
    setReauth(false)
    setRevoked('')
    try {
      await operation()
      reload()
    } catch (problem) {
      if (needsRecentSignIn(problem)) setReauth(true)
      else setFailure(errorText(problem))
    } finally {
      setBusy(false)
    }
  }
  return <Panel title={t('API keys')} action={<Button icon={Plus} disabled={busy || Boolean(secret)} onClick={() => { void run(async () => setSecret((await createKey(appId, mode, account)).key)) }}>{t('Create key')}</Button>}>
    <p className="muted">{t('Your server uses a key to check student tokens for your actions. Keep it out of browser code.')}</p>
    <fieldset className="key-mode"><legend>{t('New key type')}</legend>
      {(['test', 'live'] as const).map(value => <label key={value}><input type="radio" name={`key-mode-${appId}`} checked={mode === value} onChange={() => setMode(value)} />{value === 'live' ? t('Live') : t('Test')}</label>)}
    </fieldset>
    <p className="muted">{t('Test keys work only with sandbox sign-ins. Live keys work with real students.')}</p>
    {failure && <Outcome><ErrorMessage>{t(failure)}</ErrorMessage></Outcome>}
    {reauth && <Outcome><RecentSignIn /></Outcome>}
    {revoked && <Outcome><p className="muted" role="status">{t('Key {prefix}… revoked.', { prefix: revoked })}</p></Outcome>}
    {secret && <SecretReveal title={t('New API key')} value={secret} done={() => setSecret('')} />}
    {!data ? <LoadState error={error} loading={t('Loading keys…')} retry={reload} />
      : data.items.length === 0 ? <Empty icon={KeyRound} title={t('No API keys')} />
        : <KeyList keys={data.items} busy={busy} revoke={setRevoking} />}
    {revoking && <Dialog title={t('Revoke this key?')} close={() => setRevoking(undefined)}>
      <p className="muted">{t('Requests with {prefix}… will stop working right away.', { prefix: revoking.prefix })}</p>
      <div className="dialog-actions"><Button onClick={() => setRevoking(undefined)}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy} onClick={() => { const key = revoking; setRevoking(undefined); void run(async () => { await revokeKey(appId, key.id, account); setRevoked(key.prefix) }) }}>{t('Revoke')}</Button></div>
    </Dialog>}
  </Panel>
}

export function ClientSecrets({ app, account }: { app: DeveloperApp; account: string }) {
  const t = useT()
  const [secret, setSecret] = useState<{ client_id: string; client_secret: string }>()
  const [confirm, setConfirm] = useState<Environment>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [reauth, setReauth] = useState(false)
  async function rotate(environment: Environment) {
    setConfirm(undefined)
    setBusy(true)
    setError('')
    setReauth(false)
    setSecret(undefined)
    try {
      setSecret(await rotateClientSecret(app.id, environment, account))
    } catch (problem) {
      if (needsRecentSignIn(problem)) setReauth(true)
      else setError(errorText(problem))
    } finally {
      setBusy(false)
    }
  }
  return <Panel title={t('Client secret')}>
    <p className="muted">{t('For your server only. A new secret replaces the old one.')}</p>
    <div className="actions-row">
      <Button disabled={busy} onClick={() => setConfirm('test')}>{t('New sandbox secret')}</Button>
      {app.status === 'approved' && <Button disabled={busy} onClick={() => setConfirm('production')}>{t('New live secret')}</Button>}
    </div>
    {error && <Outcome><ErrorMessage>{t(error)}</ErrorMessage></Outcome>}
    {reauth && <Outcome><RecentSignIn /></Outcome>}
    {secret && <><p className="muted">{t('Client ID')}: <code>{secret.client_id}</code></p><SecretReveal title={t('Client secret')} value={secret.client_secret} done={() => setSecret(undefined)} /></>}
    {confirm && <Dialog title={t('Create a new secret?')} close={() => setConfirm(undefined)}>
      <p className="muted">{t('The current secret stops working right away.')}</p>
      <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button><Button variant="primary" onClick={() => { void rotate(confirm) }}>{t('Create secret')}</Button></div>
    </Dialog>}
  </Panel>
}
