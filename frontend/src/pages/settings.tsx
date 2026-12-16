import { useState } from 'react'
import { KeyRound, Laptop, Link2, Plus, ScanLine, Shield, Trash2, UserRound } from 'lucide-react'
import type { Grant, Save, Student } from '../api'
import { TelegramLogin } from '../auth'
import { useT } from '../i18n'
import { Button, Dialog, Empty, ErrorMessage, Heading, Panel, Row } from '../components/ui'

export type SettingsPage = 'accounts' | 'devices' | 'access'

const sections = {
  accounts: { title: 'Linked accounts', subtitle: 'Switch between your School 21 identities.' },
  devices: { title: 'Devices', subtitle: 'Review where you are signed in to 21ID.' },
  access: { title: 'Connected apps', subtitle: 'Manage app permissions and where you’ve used 21ID to sign in.' },
}

function lastSeen(value: string, t: ReturnType<typeof useT>) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '' : t('Last active {date}', { date: date.toLocaleString(document.documentElement.lang || undefined, { dateStyle: 'medium', timeStyle: 'short' }) })
}

export function Settings({ page, student, save, signIn, busy, error }: {
  page: SettingsPage; student: Student; save: Save; busy: boolean; error: string
  signIn: (user: Record<string, unknown>) => Promise<void>
}) {
  const t = useT()
  const [adding, setAdding] = useState(false)
  const [confirm, setConfirm] = useState<{ title: string; message: string; action: string; path: string }>()
  const stop = page === 'accounts' ? t('Remove account') : page === 'devices' ? t('Sign out device') : t('Revoke access')

  function confirmRemoval(title: string, path: string, message: string) {
    setConfirm({ title, message, action: stop, path })
  }

  function connectedAppRows(grants: Grant[]) {
    return <ul className="item-list">{grants.map(grant => <Row key={grant.client_id} icon={KeyRound} title={grant.name} detail={[grant.scopes.join(' · '), grant.devices?.length ? t('Authorized from {devices}', { devices: grant.devices.join(', ') }) : ''].filter(Boolean).join(' · ')}>
      <Button disabled={busy} onClick={() => setConfirm({ title: t('Disconnect {name}?', { name: grant.name }), path: `/grants/${encodeURIComponent(grant.client_id)}`, message: t('The app will need your permission again to access your account.'), action: t('Disconnect') })}>{t('Disconnect')}</Button>
    </Row>)}</ul>
  }

  return <>
    <Heading title={t(sections[page].title)} subtitle={t(sections[page].subtitle)} action={page === 'accounts' ? <Button icon={Plus} onClick={() => setAdding(true)}>{t('Add account')}</Button>
      : page === 'devices' ? <a className="button primary mobile-only" href="/scan"><ScanLine size={17} aria-hidden />{t('Scan sign-in QR')}</a> : undefined} />
    {page !== 'access' && <Panel className="list-panel">
      {page === 'accounts' && <ul className="item-list">
        {student.accounts.map(account => <Row key={account.id} icon={UserRound} title={account.nickname}>
          {account.main ? <span className="chip verified">{t('Active')}</span> : <>
            <Button disabled={busy} onClick={() => { void save(`/accounts/${encodeURIComponent(account.id)}/main`, 'POST', {}) }}>{t('Switch')}</Button>
            <button className="icon-button" aria-label={t('Remove {name}', { name: account.nickname })} disabled={busy} onClick={() => confirmRemoval(t('Remove {name}?', { name: account.nickname }), `/accounts/${encodeURIComponent(account.id)}`, t('You can sign in again to add this account back.'))}><Trash2 size={18} /></button>
          </>}
        </Row>)}
      </ul>}
      {page === 'devices' && (student.devices.length ? <ul className="item-list">
        {student.devices.map(device => <Row key={device.id} icon={Laptop} title={device.label || t('Unknown device')} detail={lastSeen(device.last_seen, t)}>
          {device.current && <span className="chip verified">{t('This device')}</span>}
          <Button disabled={busy} onClick={() => confirmRemoval(device.current ? t('Sign out of this device?') : t('Sign out this device?'), `/devices/${encodeURIComponent(device.id)}`, t('The next visit from this device will require signing in again.'))}>{t('Sign out')}</Button>
        </Row>)}
      </ul> : <Empty icon={Laptop} title={t('No active devices')} />)}
    </Panel>}
    {page === 'access' && <div className="stack connected-apps">
      <Panel title={t('Apps with access')}>
        {student.grants_available === false ? <Empty icon={Shield} title={t('Permissions are unavailable')}>{t('Try again in a moment.')}</Empty> : student.grants.length ? connectedAppRows(student.grants) : <Empty icon={Link2} title={t('No apps with access')}>{t('Apps you grant permission to access your profile will appear here.')}</Empty>}
      </Panel>
      <Panel title={t('Signed into with 21ID')}>
        {student.signed_in?.length ? connectedAppRows(student.signed_in) : <Empty icon={KeyRound} title={t('No sign-ins yet')}>{t('Apps you’ve signed into with 21ID will appear here.')}</Empty>}
      </Panel>
    </div>}
    {adding && <Dialog title={t('Add an account')} close={() => setAdding(false)}><p className="muted">{t('Sign in with the Telegram account linked to your other 21ID identity.')}</p>
      <ErrorMessage>{error}</ErrorMessage>{busy ? <p role="status">{t('Signing in…')}</p> : <TelegramLogin signIn={signIn} />}
    </Dialog>}
    {confirm && <Dialog title={confirm.title} close={() => setConfirm(undefined)}><p className="muted">{confirm.message}</p><ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save(confirm.path, 'DELETE')) setConfirm(undefined) }}>{busy ? t('Working…') : confirm.action}</Button></div>
    </Dialog>}
  </>
}
