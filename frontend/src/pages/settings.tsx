import { useState } from 'react'
import type { ReactNode } from 'react'
import { Laptop, LogOut, Plus, ScanLine, Trash2, UserRound } from 'lucide-react'
import type { Save, Student } from '../api'
import { TelegramLogin } from '../auth'
import { useT } from '../i18n'
import { Button, Dialog, Empty, ErrorMessage, Heading, Panel, Row } from '../components/ui'
import { EndSessionsDialog, SecurityHistory } from './profile-security'
import { deviceName } from './security-labels'
import './profile.css'
import { developerMode, setDeveloperMode } from '../components/face'

export type SettingsPage = 'accounts' | 'devices'

const sections = {
  accounts: { title: 'Linked accounts', subtitle: 'Switch between your School 21 identities.' },
  devices: { title: 'Devices', subtitle: 'Review where you are signed in to 21ID.' },
}

function lastSeen(value: string, t: ReturnType<typeof useT>) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '' : t('Last active {date}', { date: date.toLocaleString(document.documentElement.lang || undefined, { dateStyle: 'medium', timeStyle: 'short' }) })
}

export function Settings({ page, student, save, signIn, busy, error, children }: {
  page: SettingsPage; student: Student; save: Save; busy: boolean; error: string; children?: ReactNode
  signIn: (user: Record<string, unknown>) => Promise<void>
}) {
  const t = useT()
  const [adding, setAdding] = useState(false)
  const [ending, setEnding] = useState(false)
  const [developer, setDeveloper] = useState(developerMode)
  const [confirm, setConfirm] = useState<{ title: string; message: string; action: string; path: string }>()
  const stop = page === 'accounts' ? t('Remove account') : t('Sign out device')

  function confirmRemoval(title: string, path: string, message: string) {
    setConfirm({ title, message, action: stop, path })
  }

  return <>
    <Heading title={t(sections[page].title)} subtitle={t(sections[page].subtitle)} action={page === 'accounts' ? <Button icon={Plus} onClick={() => setAdding(true)}>{t('Add account')}</Button>
      : page === 'devices' ? <a className="button primary mobile-only" href="/scan"><ScanLine size={17} aria-hidden />{t('Scan sign-in QR')}</a> : undefined} />
    <div className="stack">
    <Panel className="list-panel">
      {page === 'accounts' && <ul className="item-list">
        {student.accounts.map(account => <Row key={account.id} icon={UserRound} title={account.nickname}>
          {account.main ? <span className="chip verified">{t('Active')}</span> : <>
            <Button disabled={busy} onClick={() => { void save(`/accounts/${encodeURIComponent(account.id)}/main`, 'POST', {}) }}>{t('Switch')}</Button>
            <button className="icon-button" aria-label={t('Remove {name}', { name: account.nickname })} disabled={busy} onClick={() => confirmRemoval(t('Remove {name}?', { name: account.nickname }), `/accounts/${encodeURIComponent(account.id)}`, t('You can sign in again to add this account back.'))}><Trash2 size={18} /></button>
          </>}
        </Row>)}
      </ul>}
      {page === 'devices' && (student.devices.length ? <ul className="item-list">
        {student.devices.map(device => <Row key={device.id} icon={Laptop} title={device.label ? deviceName(device.label) : t('Unknown device')} detail={lastSeen(device.last_seen, t)}>
          {device.current && <span className="chip verified">{t('This device')}</span>}
          <Button disabled={busy} onClick={() => confirmRemoval(device.current ? t('Sign out of this device?') : t('Sign out this device?'), `/devices/${encodeURIComponent(device.id)}`, t('The next visit from this device will require signing in again.'))}>{t('Sign out')}</Button>
        </Row>)}
      </ul> : <Empty icon={Laptop} title={t('No active devices')} />)}
    </Panel>
    {page === 'devices' && <>
      <div><Button icon={LogOut} variant="danger" disabled={busy} onClick={() => setEnding(true)}>{t('End all sessions')}</Button></div>
      {children}
      <Panel><label className="check-row"><input type="checkbox" role="switch" checked={developer} onChange={e => { setDeveloperMode(e.target.checked); setDeveloper(e.target.checked) }} />
        <span><strong>{t('Developer mode')}</strong><br /><span className="muted">{t('Show what the camera check measures. This device only.')}</span></span></label></Panel>
      <SecurityHistory key={student.id} account={student.id} />
    </>}
    </div>
    {ending && <EndSessionsDialog save={save} busy={busy} error={error} close={() => setEnding(false)} />}
    {adding && <Dialog title={t('Add an account')} close={() => setAdding(false)}><p className="muted">{t('Sign in with the Telegram account linked to your other 21ID identity.')}</p>
      <ErrorMessage>{error}</ErrorMessage>{busy ? <p role="status">{t('Signing in…')}</p> : <TelegramLogin signIn={signIn} />}
    </Dialog>}
    {confirm && <Dialog title={confirm.title} close={() => setConfirm(undefined)}><p className="muted">{confirm.message}</p><ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setConfirm(undefined)}>{t('Cancel')}</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save(confirm.path, 'DELETE')) setConfirm(undefined) }}>{busy ? t('Working…') : confirm.action}</Button></div>
    </Dialog>}
  </>
}
