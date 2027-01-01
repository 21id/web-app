import { useEffect, useState } from 'react'
import { Code2, Download, Laptop, LogOut, Mail, ScanFace, ScanLine, Send, Smartphone } from 'lucide-react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { TelegramLink } from '../auth'
import { developerMode, FaceCapture, FaceIntro, FacePractice, RoomFaceSetting, setDeveloperMode, useTerminalChoice } from '../components/face'
import { Button, Dialog, Empty, ErrorMessage, Panel, Row, Switch } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { settingsHref } from '../settings-routes'
import type { Locale } from '../i18n'
import { HardwareDevices } from './hardware'
import { EndSessionsDialog, SecurityHistory } from './profile-security'
import { deviceName } from './security-labels'

function lastSeen(value: string, locale: Locale, t: ReturnType<typeof useT>) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '' : t('Last active {date}', { date: date.toLocaleString(locale === 'uz_new' ? 'uz' : locale, { dateStyle: 'medium', timeStyle: 'short' }) })
}

interface Props { student: Student; save: Save; reload: () => Promise<void>; busy: boolean; error: string; faceAvailable?: boolean; facePractice?: boolean }

/** The Face ID row and its dialogs; the dialogs stay outside the list that holds the row. */
export function useFaceSetup({ student, save, reload, busy, error, faceAvailable, facePractice }: Props) {
  const t = useT()
  const [dialog, setDialog] = useState<'intro' | 'capture' | 'practice' | 'remove' | ''>('')
  const terminals = useTerminalChoice(student.id, dialog === 'intro' && Boolean(faceAvailable))
  const close = () => setDialog('')
  const state = student.face_enrolled ? (faceAvailable ? t('Set up. You can sign in with your face.') : t('Enrolled; sign-in unavailable'))
    : faceAvailable ? t('Not set up') : facePractice ? t('Camera practice') : t('Unavailable')

  const row = <Row icon={ScanFace} title={t('21ID Face ID')} detail={state}>
    {student.face_enrolled ? <Button onClick={() => setDialog('remove')} disabled={busy}>{t('Remove')}</Button>
      : <Button onClick={() => setDialog('intro')}>{faceAvailable ? t('Set up') : facePractice ? t('Try practice') : t('View options')}</Button>}
  </Row>
  const dialogs = <>
    {dialog === 'intro' && <FaceIntro available={faceAvailable} practice={facePractice} terminals={terminals} tryCamera={() => setDialog('practice')} nickname={student.nickname} photo={student.photo_url} start={() => setDialog(faceAvailable ? 'capture' : 'practice')} close={close} />}
    {dialog === 'practice' && facePractice && <FacePractice close={close} />}
    {dialog === 'capture' && faceAvailable && <Dialog title={t('Set up Face ID')} close={close}><FaceCapture nickname={student.nickname} enroll room={terminals.on} account={student.id} cancel={close} complete={async () => {
      await reload(); close()
      // Set up for a screen's sign-in code: back to it.
      if (sessionStorage.getItem('21id:terminal-return')) location.assign('/terminal-login')
    }} /></Dialog>}
    {dialog === 'remove' && <Dialog title={t('Remove Face ID?')} close={close}><p className="muted">{t('You’ll need to set up Face ID again before you can sign in with your camera.')}</p><ErrorMessage>{error}</ErrorMessage><div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save('/face', 'DELETE')) close() }}>{busy ? t('Removing…') : t('Remove Face ID')}</Button></div></Dialog>}
  </>
  return { row, dialogs, setUp: () => setDialog('intro') }
}

export function TelegramRow({ student }: { student: Student }) {
  const t = useT()
  return <Row icon={Send} title="Telegram" detail={student.telegram_linked === false ? t('Link your Telegram account to sign in with the bot.') : t('Confirm sign-ins in the 21ID bot.')}>
    {student.telegram_linked === false ? <TelegramLink account={student.id} /> : <span className="chip verified">{t('Linked')}</span>}
  </Row>
}

function SignInMethods(props: Props) {
  const t = useT()
  const { student } = props
  const face = useFaceSetup(props)
  return <Panel title={t('Sign-in methods')}>
    <ul className="item-list">
      {/* Face ID and school email both need a School 21 login. */}
      {!student.account_type && face.row}
      {student.face_enrolled && <RoomFaceSetting account={student.id} />}
      <TelegramRow student={student} />
      {!student.account_type && <Row icon={Mail} title={t('School email')} detail={`${student.nickname}@student.21-school.ru`}><span className="chip verified">{t('Always on')}</span></Row>}
    </ul>
    {face.dialogs}
  </Panel>
}

function Sessions({ student, save, busy, error }: Pick<Props, 'student' | 'save' | 'busy' | 'error'>) {
  const t = useT()
  const { locale } = useLocale()
  const [ending, setEnding] = useState(false)
  const [leaving, setLeaving] = useState<Student['devices'][number]>()
  const devices = [...student.devices].sort((a, b) => Number(b.current) - Number(a.current) || Date.parse(b.last_seen) - Date.parse(a.last_seen))
  return <Panel title={t('Devices')} action={<a className="button secondary" href="/scan"><ScanLine size={17} aria-hidden />{t('Scan sign-in QR')}</a>}>
    <p className="muted">{t('Review where you are signed in to 21ID.')}</p>
    {devices.length ? <ul className="item-list">
      {devices.map(device => <Row key={device.id} icon={/Android|iPhone|iPad/.test(device.label) ? Smartphone : Laptop} title={device.label ? deviceName(device.label) : t('Unknown device')} detail={[device.place, lastSeen(device.last_seen, locale, t)].filter(Boolean).join(' · ')}>
        {device.current ? <span className="chip verified">{t('This device')}</span> : <Button disabled={busy} onClick={() => setLeaving(device)}>{t('Sign out')}</Button>}
      </Row>)}
    </ul> : <Empty icon={Laptop} title={t('No active devices')} />}
    <Button icon={LogOut} variant="danger" disabled={busy} onClick={() => setEnding(true)}>{t('End all sessions')}</Button>
    {ending && <EndSessionsDialog save={save} busy={busy} error={error} close={() => setEnding(false)} />}
    {leaving && <Dialog title={t('Sign out this device?')} close={() => setLeaving(undefined)}>
      <p className="muted">{t('The next visit from this device will require signing in again.')}</p><ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setLeaving(undefined)}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy} onClick={async () => { if (await save(`/devices/${encodeURIComponent(leaving.id)}`, 'DELETE')) setLeaving(undefined) }}>{busy ? t('Working…') : t('Sign out device')}</Button></div>
    </Dialog>}
  </Panel>
}

type Login = { id: string; name?: string; label?: string; place?: string; last_seen?: string; used_at?: string }

/** A list the student can take entries out of: CLI logins, or browsers a face alone opens. */
function Removable({ account, path, title, hint, action, name }: { account: string; path: string; title: string; hint: string; action: string; name: (row: Login) => string }) {
  const t = useT()
  const { locale } = useLocale()
  const [items, setItems] = useState<Login[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let active = true
    void api<{ items?: Login[] }>(path, 'GET', undefined, account)
      .then(row => { if (active) setItems(row?.items ?? []) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account, path])
  async function remove(id: string) {
    setBusy(true)
    setError('')
    try {
      await api(`${path}/${encodeURIComponent(id)}`, 'DELETE', undefined, account)
      setItems(rows => rows.filter(row => row.id !== id))
    } catch (reason) {
      setError((reason as Error).message)
    }
    setBusy(false)
  }
  if (!items.length && !error) return null
  return <Panel title={title}>
    <p className="muted">{hint}</p>
    <ul className="item-list">
      {items.map(row => <Row key={row.id} icon={Laptop} title={name(row)} detail={[row.place, (row.last_seen ?? row.used_at) && lastSeen((row.last_seen ?? row.used_at)!, locale, t)].filter(Boolean).join(' · ')}>
        <Button disabled={busy} onClick={() => { void remove(row.id) }}>{action}</Button>
      </Row>)}
    </ul>
    {error && <ErrorMessage>{error}</ErrorMessage>}
  </Panel>
}

function DeveloperMode() {
  const t = useT()
  const [on, setOn] = useState(developerMode)
  return <Panel title={t('Advanced')}><ul className="item-list">
    <Row icon={Code2} title={t('Developer mode')} detail={t('Show what the camera check measures. This device only.')}>
      <Switch label={t('Developer mode')} on={on} change={value => { setDeveloperMode(value); setOn(value) }} />
    </Row>
  </ul></Panel>
}

/** Every way to sign in, every place that is signed in, and what happened: one page. */
export function SecuritySettings({ hardware, ...props }: Props & { hardware?: boolean }) {
  const t = useT()
  const { student, save, busy, error } = props
  return <>
    <SignInMethods {...props} />
    {hardware && <HardwareDevices account={student.id} />}
    <Sessions student={student} save={save} busy={busy} error={error} />
    <Removable account={student.id} path="/me/reauth/cli" title={t('Command line logins')} hint={t('Computers where the 21ID CLI is signed in. Each login lasts 30 days.')} action={t('End login')} name={row => row.name || t('Unnamed computer')} />
    {student.face_enrolled && <Removable account={student.id} path="/me/reauth/known" title={t('Browsers known to Face ID')} hint={t('Here your face alone signs you in, even after you sign out.')} action={t('Forget')} name={row => row.label ? deviceName(row.label) : t('Unknown device')} />}
    <SecurityHistory account={student.id} />
    <Panel title={t('Your data and account')}><ul className="item-list">
      <Row icon={Download} title={t('Download or delete your data')} detail={t('In Apps and privacy.')}>
        <a className="button secondary" href={`${settingsHref('apps')}#data`}>{t('Open')}</a>
      </Row>
    </ul></Panel>
    <DeveloperMode />
  </>
}
