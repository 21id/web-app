import { useState } from 'react'
import { KeyRound, Laptop, Link2, Plus, ScanLine, Shield, Trash2, UserRound } from 'lucide-react'
import type { Grant, Save, Student } from '../api'
import { TelegramLogin } from '../auth'
import { Button, Dialog, Empty, ErrorMessage, Heading, Panel, Row } from '../components/ui'

export type SettingsPage = 'accounts' | 'devices' | 'access'

const sections = {
  accounts: { title: 'Linked accounts', subtitle: 'Switch between your School 21 identities.' },
  devices: { title: 'Devices', subtitle: 'Review where you are signed in to 21ID.' },
  access: { title: 'Connected apps', subtitle: 'Manage app permissions and where you’ve used 21ID to sign in.' },
}

function lastSeen(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '' : `Last active ${date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}`
}

export function Settings({ page, student, save, signIn, busy, error }: {
  page: SettingsPage; student: Student; save: Save; busy: boolean; error: string
  signIn: (user: Record<string, unknown>) => Promise<void>
}) {
  const [adding, setAdding] = useState(false)
  const [confirm, setConfirm] = useState<{ title: string; message: string; action: string; path: string }>()
  const stop = page === 'accounts' ? 'Remove account' : page === 'devices' ? 'Sign out device' : 'Revoke access'

  function confirmRemoval(title: string, path: string, message: string) {
    setConfirm({ title, message, action: stop, path })
  }

  function connectedAppRows(grants: Grant[]) {
    return <ul className="item-list">{grants.map(grant => <Row key={grant.client_id} icon={KeyRound} title={grant.name} detail={[grant.scopes.join(' · '), grant.devices?.length ? `Authorized from ${grant.devices.join(', ')}` : ''].filter(Boolean).join(' · ')}>
      <Button disabled={busy} onClick={() => setConfirm({ title: `Disconnect ${grant.name}?`, path: `/grants/${encodeURIComponent(grant.client_id)}`, message: 'The app will need your permission again to access your account.', action: 'Disconnect' })}>Disconnect</Button>
    </Row>)}</ul>
  }

  return <>
    <Heading {...sections[page]} action={page === 'accounts' ? <Button icon={Plus} onClick={() => setAdding(true)}>Add account</Button>
      : page === 'devices' ? <a className="button primary mobile-only" href="/scan"><ScanLine size={17} aria-hidden />Scan sign-in QR</a> : undefined} />
    {page !== 'access' && <Panel className="list-panel">
      {page === 'accounts' && <ul className="item-list">
        {student.accounts.map(account => <Row key={account.id} icon={UserRound} title={account.nickname}>
          {account.main ? <span className="chip verified">Active</span> : <>
            <Button disabled={busy} onClick={() => { void save(`/accounts/${encodeURIComponent(account.id)}/main`, 'POST', {}) }}>Switch</Button>
            <button className="icon-button" aria-label={`Remove ${account.nickname}`} disabled={busy} onClick={() => confirmRemoval(`Remove ${account.nickname}?`, `/accounts/${encodeURIComponent(account.id)}`, 'You can sign in again to add this account back.')}><Trash2 size={18} /></button>
          </>}
        </Row>)}
      </ul>}
      {page === 'devices' && (student.devices.length ? <ul className="item-list">
        {student.devices.map(device => <Row key={device.id} icon={Laptop} title={device.label || 'Unknown device'} detail={lastSeen(device.last_seen)}>
          {device.current && <span className="chip verified">This device</span>}
          <Button disabled={busy} onClick={() => confirmRemoval(`Sign out ${device.current ? 'of this device' : 'this device'}?`, `/devices/${encodeURIComponent(device.id)}`, 'The next visit from this device will require signing in again.')}>Sign out</Button>
        </Row>)}
      </ul> : <Empty icon={Laptop} title="No active devices" />)}
    </Panel>}
    {page === 'access' && <div className="stack connected-apps">
      <Panel title="Apps with access">
        {student.grants_available === false ? <Empty icon={Shield} title="Permissions are unavailable">Try again in a moment.</Empty> : student.grants.length ? connectedAppRows(student.grants) : <Empty icon={Link2} title="No apps with access">Apps you grant permission to access your profile will appear here.</Empty>}
      </Panel>
      <Panel title="Signed into with 21ID">
        {student.signed_in?.length ? connectedAppRows(student.signed_in) : <Empty icon={KeyRound} title="No sign-ins yet">Apps you’ve signed into with 21ID will appear here.</Empty>}
      </Panel>
    </div>}
    {adding && <Dialog title="Add an account" close={() => setAdding(false)}><p className="muted">Sign in with the Telegram account linked to your other 21ID identity.</p>
      <ErrorMessage>{error}</ErrorMessage>{busy ? <p role="status">Signing in…</p> : <TelegramLogin signIn={signIn} />}
    </Dialog>}
    {confirm && <Dialog title={confirm.title} close={() => setConfirm(undefined)}><p className="muted">{confirm.message}</p><ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>Cancel</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save(confirm.path, 'DELETE')) setConfirm(undefined) }}>{busy ? 'Working…' : confirm.action}</Button></div>
    </Dialog>}
  </>
}
