import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Database, ArrowLeft, BadgeCheck, Camera, ChevronRight, Fingerprint, Globe, Link2, MessageCircle, Pencil, Phone, ScanFace, Send, Settings, Smartphone } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { ContactsForm } from '../components/contacts-form'
import type { Contacts, Visibility } from '../components/contacts-form'
import { PhotoPicker } from '../components/photo-picker'
import { Avatar, Button, Dialog, ErrorMessage, Heading, Panel, Row } from '../components/ui'
import { useT } from '../i18n'
import { staffLabels } from '../locales/staff'
import { settingsHref } from '../settings-routes'
import { PublicProfileManager } from './public-profile'
import './profile.css'
import './settings.css'

/** A row that leads somewhere, saying what is there now. */
function LinkRow({ href, icon: Icon, title, detail }: { href: string; icon: LucideIcon; title: string; detail: ReactNode }) {
  return <li><a href={href}>
    <span className="tile-icon"><Icon size={18} aria-hidden /></span><span><strong>{title}</strong><small>{detail}</small></span><ChevronRight size={17} aria-hidden />
  </a></li>
}

function ContactsPanel({ student, reload }: { student: Student; reload: () => Promise<void> }) {
  const t = useT()
  const [contacts, setContacts] = useState<Contacts>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  // Other pages link here to add a contact.
  const [editing, setEditing] = useState(() => window.location.hash === '#contacts')
  useEffect(() => {
    let active = true
    setError('')
    void api<Contacts>('/me/contacts', 'GET', undefined, student.id)
      .then(value => { if (active) setContacts(value) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [student.id, attempt])
  const close = () => {
    setEditing(false)
    setAttempt(value => value + 1)
  }
  const seen = (value: Visibility) => <span className={value === 'students' ? 'chip verified' : 'chip'}>{value === 'students' ? t('Visible to students') : t('Private')}</span>
  return <Panel title={t('Contacts')} action={<Button icon={Pencil} onClick={() => setEditing(true)}>{t('Edit contacts')}</Button>}>
    {contacts?.sharing ? <ul className="item-list">
      <Row icon={Send} title="Telegram" detail={contacts.telegram ? `@${contacts.telegram}` : t('Not set')}>{contacts.telegram && seen(contacts.sharing.telegram)}</Row>
      <Row icon={Phone} title={t('Phone number')} detail={contacts.phone || t('Not set')}>{contacts.phone && seen(contacts.sharing.phone)}</Row>
      {contacts.other.map((contact, index) => <Row key={index} icon={Link2} title={contact.label} detail={contact.value}>{seen(contacts.sharing.other)}</Row>)}
    </ul> : error ? <><ErrorMessage>{error}</ErrorMessage><Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button></>
      : <p role="status" className="muted">{t('Loading your contacts…')}</p>}
    {editing && <Dialog title={t('Contacts')} close={close}>
      <p className="muted">{t('Choose what other students can see. You can change this any time.')}</p>
      <ContactsForm account={student.id} submitLabel={t('Save contacts')} saved={async () => { await reload(); close() }} />
    </Dialog>}
  </Panel>
}

/** Who the student is, what others see of them, and how their sign-in is protected. */
export function ProfilePage({ student, save, reload, busy, error, faceAvailable, hardware }: {
  student: Student; save: Save; reload: () => Promise<void>; busy: boolean; error: string; faceAvailable?: boolean; hardware?: boolean
}) {
  const t = useT()
  const [editing, setEditing] = useState(false)
  const [photoOpen, setPhotoOpen] = useState(false)
  const fullName = [student.name, student.surname].filter(Boolean).join(' ')
  const [tribe, setTribe] = useState<{ name: string | null }>()
  const tribeName = tribe ? tribe.name : student.tribe_name
  const staff = student.account_type

  useEffect(() => {
    if (staff) return
    let active = true
    void api<{ membership: { id: string; name: string } | null }>('/school/tribes', 'GET', undefined, student.id)
      .then(result => { if (active) setTribe({ name: result.membership?.name ?? null }) })
      .catch(() => { /* Tribe lookup must not block the profile. */ })
    return () => { active = false }
  }, [student.id, staff])

  async function update(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body: Record<string, string> = Object.fromEntries(['name', 'surname', 'isic'].map(key => [key, String(form.get(key) ?? '').trim()]))
    if (await save('/me', 'PATCH', body)) setEditing(false)
  }

  const { enabled, url } = student.public_profile
  const passkeys = student.passkeys ?? 0

  return <div className="settings">
    <Heading title={t('Profile')} />
    <div className="settings-sections">
      <Panel>
        <div className="profile-identity">
          <button type="button" className="profile-photo" aria-label={t('Change photo')} onClick={() => setPhotoOpen(true)}>
            <Avatar url={student.photo_url} nickname={student.nickname} /><span aria-hidden><Camera size={15} /></span>
          </button>
          <div><h2>{fullName || student.nickname}</h2><span className="muted">{student.nickname}</span><span className="chip verified"><BadgeCheck size={15} aria-hidden />{staff ? t(staffLabels[staff]) : t('Verified student')}</span></div>
          <Button icon={Pencil} onClick={() => setEditing(true)}>{t('Edit')}</Button>
        </div>
        {!staff && <dl className="facts">
          <div><dt>{t('Campus')}</dt><dd>{student.campus || '—'}</dd></div>
          <div><dt>{t('Wave')}</dt><dd>{student.wave || '—'}</dd></div>
          <div><dt>{t('Tribe')}</dt><dd>{tribeName || '—'}</dd></div>
          <div><dt>{t('ISIC number')}</dt><dd>{student.isic || t('Not set')}</dd></div>
        </dl>}
      </Panel>
      <ContactsPanel student={student} reload={reload} />
      {/* The public page is addressed by a School 21 login or a student card, so staff have none. */}
      {!staff && <Panel title={t('Public profile')}>
        <ul className="todo"><LinkRow href={settingsHref('public-profile')} icon={Globe} title={enabled ? t('Published') : t('Not published')}
          detail={enabled && url ? url.replace('https://', '') : t('Nobody can open this page yet.')} /></ul>
      </Panel>}
      <Panel title={t('Sign-in and security')}>
        <ul className="todo">
          {!staff && (faceAvailable || student.face_enrolled) && <LinkRow href={settingsHref('security')} icon={ScanFace} title={t('21ID Face ID')} detail={!student.face_enrolled ? t('Not set up') : faceAvailable ? t('Set up. You can sign in with your face.') : t('Enrolled; sign-in unavailable')} />}
          {(hardware || passkeys > 0) && <LinkRow href={settingsHref('security')} icon={Fingerprint} title={t('Device passkeys')} detail={passkeys ? t('Added: {count}', { count: passkeys }) : t('Not set up')} />}
          <LinkRow href={settingsHref('security')} icon={MessageCircle} title="Telegram" detail={student.telegram_linked === false ? t('Not linked') : t('Linked')} />
          <LinkRow href={settingsHref('security')} icon={Smartphone} title={t('Devices')} detail={t('Signed in: {count}', { count: student.devices.length })} />
        </ul>
      </Panel>
      <Panel title={t('Your data and account')}><ul className="todo"><LinkRow href={`${settingsHref('apps')}#data`} icon={Database} title={t('Data and account')} detail={t('Download your data or delete your account')} /></ul></Panel>
      <Panel><ul className="todo"><LinkRow href={settingsHref('preferences')} icon={Settings} title={t('Settings')} detail={t('Language, theme, accounts and apps')} /></ul></Panel>
    </div>
    {editing && <Dialog title={t('Personal information')} close={() => setEditing(false)}><form className="form" onSubmit={update}>
      <div className="field-grid"><label>{t('Given name')}<input name="name" autoComplete="given-name" maxLength={80} defaultValue={student.name} /></label><label>{t('Surname')}<input name="surname" autoComplete="family-name" maxLength={80} defaultValue={student.surname} /></label></div>
      {!staff && <><label>{t('ISIC number')}<input name="isic" pattern="[A-Za-z0-9 \-]{1,32}" title={t('Letters, digits, spaces or hyphens')} maxLength={32} defaultValue={student.isic} /></label>
        <p className="muted">{t('Campus, wave and tribe come from School 21 and cannot be changed here.')}</p></>}
      <ErrorMessage>{error}</ErrorMessage>
      <Button type="submit" variant="primary" disabled={busy}>{busy ? t('Saving…') : t('Save changes')}</Button>
    </form></Dialog>}
    {photoOpen && <Dialog title={t('Change profile photo')} close={() => setPhotoOpen(false)}><PhotoPicker save={save} busy={busy} error={error} done={() => setPhotoOpen(false)} /></Dialog>}
  </div>
}

export function PublicProfilePage({ student }: { student: Student }) {
  const t = useT()
  return <>
    <a className="back-link" href={settingsHref('profile')}><ArrowLeft size={17} aria-hidden />{t('Profile')}</a>
    <Heading title={t('Public profile')} />
    <div className="settings-sections"><PublicProfileManager student={student} /></div>
  </>
}
