import { useCallback, useEffect, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { BadgeCheck, Camera, CreditCard, MapPin, Pencil, ScanFace, Send, Users, Waves } from 'lucide-react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { EmailSignIn, TelegramLink, TelegramLogin } from '../auth'
import { ContactsForm } from '../components/contacts-form'
import { FaceCapture, FaceIntro, FacePractice, RoomFaceSetting } from '../components/face'
import { PhotoPicker } from '../components/photo-picker'
import { Avatar, Button, Dialog, ErrorMessage, Heading, Jump, Panel } from '../components/ui'
import { AppInvitationPreference } from './app-notification-settings'
import { BlockedList } from './profile-security'
import './profile.css'
import { isLocale, localeNames, locales, useLocale, useT } from '../i18n'

const sections = [['overview', 'Overview'], ['details', 'Details'], ['security', 'Security']] as const
type Section = typeof sections[number][0]

function initialSection(): Section {
  const wanted = new URLSearchParams(globalThis.location?.search).get('section')
  return sections.find(([key]) => key === wanted)?.[0] ?? 'overview'
}

function facePromptSeen(id: string) {
  try {
    return localStorage.getItem(`21id:face-prompt:${id}`) === 'seen'
  } catch {
    return false
  }
}

export function Profile({ student, save, reload, faceAvailable, facePractice, busy, error }: {
  student: Student; save: Save; reload: () => Promise<void>; faceAvailable?: boolean; facePractice?: boolean; hardware?: boolean; busy: boolean; error: string
}) {
  const t = useT()
  const { locale, setLocale } = useLocale()
  const [section, setSection] = useState<Section>(initialSection)
  const [editing, setEditing] = useState(false)
  const [photoOpen, setPhotoOpen] = useState(false)
  const [faceDialog, setFaceDialog] = useState<'intro' | 'capture' | 'reauthenticate' | 'practice' | 'remove' | ''>(() => student.face_enrolled || !faceAvailable || facePromptSeen(student.id) ? '' : 'intro')
  const [reauthError, setReauthError] = useState('')
  const fullName = [student.name, student.surname].filter(Boolean).join(' ')
  const [tribe, setTribe] = useState<{ account: string; name: string | null }>()
  const tribeName = tribe?.account === student.id ? tribe.name : student.tribe_name

  useEffect(() => {
    let active = true
    void api<{ membership: { id: string; name: string } | null }>('/school/tribes', 'GET', undefined, student.id)
      .then(result => { if (active) setTribe({ account: student.id, name: result.membership?.name ?? null }) })
      .catch(() => { /* Tribe lookup must not block the profile. */ })
    return () => { active = false }
  }, [student.id])

  function choose(next: Section) {
    setSection(next)
    history.replaceState(history.state, '', (next === 'overview' ? location.pathname : `${location.pathname}?section=${next}`) + location.hash)
  }

  function photoSaved() {
    setPhotoOpen(false)
    if ((faceAvailable || facePractice) && !student.face_enrolled && !facePromptSeen(student.id)) setFaceDialog('intro')
  }

  function closeFace() {
    try {
      localStorage.setItem(`21id:face-prompt:${student.id}`, 'seen')
    } catch {
      // The current visit can still continue when browser storage is unavailable.
    }
    setFaceDialog('')
  }

  async function update(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body: Record<string, string> = Object.fromEntries(['name', 'surname', 'isic'].map(key => [key, String(form.get(key) ?? '').trim()]))
    if (await save('/me', 'PATCH', body)) setEditing(false)
  }

  const reauthenticate = useCallback(async (data: { init_data: string } | { telegram: Record<string, unknown> }) => {
    setReauthError('')
    try {
      await api('/login', 'POST', data)
      setFaceDialog('capture')
    } catch (reason) {
      setReauthError((reason as Error).message)
    }
  }, [])
  const widgetReauthenticate = useCallback((user: Record<string, unknown>) => reauthenticate({ telegram: user }), [reauthenticate])

  async function changeLanguage(event: ChangeEvent<HTMLSelectElement>) {
    const language = event.currentTarget.value
    if (!isLocale(language)) return
    if (await save('/me/language', 'PATCH', { language })) setLocale(language)
  }

  return <>
    <Heading title={t("My profile")} subtitle={t("Your School 21 identity and personal details.")} action={<Button icon={Pencil} onClick={() => setEditing(true)}>{t('Edit profile')}</Button>} />
    <div className="section-tabs" role="group" aria-label={t('Profile sections')}>
      {sections.map(([key, title]) => <button key={key} type="button" aria-pressed={section === key} onClick={() => choose(key)}>{t(title)}</button>)}
    </div>
    {/* Sections stay mounted so typed contacts survive switching. */}
    <div className="profile-grid" hidden={section !== 'overview'}>
      <Panel className="identity-panel">
        <div className="identity-decoration" aria-hidden />
        <div className="identity-portrait"><Avatar url={student.photo_url} nickname={student.nickname} /><button className="icon-button photo-button" onClick={() => setPhotoOpen(true)} aria-label={t("Change profile photo")}><Camera size={17} /></button></div>
        <span className="chip verified"><BadgeCheck size={15} aria-hidden /> {t('Verified student')}</span>
        <h2>{fullName || student.nickname}</h2><p className="handle">{student.nickname}</p>
        <div className="identity-tags">{student.campus && <span><MapPin size={15} aria-hidden />{student.campus}</span>}{student.wave && <span><Waves size={16} aria-hidden />{student.wave}</span>}</div>
      </Panel>
      <Panel className="profile-card-summary">
        <div className="tile-icon"><CreditCard size={23} aria-hidden /></div><h2>{t('Student card')}</h2>
        <p>{student.card ? t('Access your digital Intercampus Student Identity Card.') : t('Issue your digital Intercampus Student Identity Card.')}</p>
        <Jump href="/card">{student.card ? t('View student card') : t('Open student card')}</Jump>
      </Panel>
      <Panel title={t("Communities")} className="profile-wide">
        {student.communities.length ? <ul className="community-list">{student.communities.map((community, index) => <li key={`${community}-${index}`}><Users size={17} aria-hidden />{community}</li>)}</ul> : <p className="muted">{t('No communities to display.')}</p>}
      </Panel>
    </div>
    <div className="profile-grid" hidden={section !== 'details'}>
      <Panel title={t("Personal information")}>
        <dl className="facts">
          <div><dt>{t('Given name')}</dt><dd>{student.name || '—'}</dd></div>
          <div><dt>{t('Surname')}</dt><dd>{student.surname || '—'}</dd></div>
          <div><dt>{t('Tribe')}</dt><dd>{tribeName || '—'}</dd></div>
          <div><dt>{t('ISIC number')}</dt><dd>{student.isic || '—'}</dd></div>
        </dl>
        <div className="form" style={{ marginTop: 20 }}><label>{t('Language')}<select name="language" value={student.language && isLocale(student.language) ? student.language : locale} onChange={changeLanguage} disabled={busy}>{locales.map(code => <option key={code} value={code} lang={code}>{localeNames[code]}</option>)}</select></label></div>
      </Panel>
      <Panel title={t('Contacts')}>
        <ContactsForm key={student.id} account={student.id} submitLabel={t('Save contacts')} saved={reload} />
      </Panel>
    </div>
    <div className="profile-grid" hidden={section !== 'security'}>
      <Panel title={t("Sign-in methods")} className="profile-signin">
        <div className="list-row"><span className="tile-icon"><ScanFace size={19} aria-hidden /></span>
          <div className="row-copy"><strong>{t('21ID Face ID')}</strong><span>{student.face_enrolled ? (faceAvailable ? t('Enabled for sign-in') : t('Enrolled; sign-in unavailable')) : faceAvailable ? t('Camera-based sign-in') : facePractice ? t('Camera practice') : t('Unavailable')}</span></div>
          {student.face_enrolled ? <Button onClick={() => setFaceDialog('remove')} disabled={busy}>{t('Remove')}</Button> : <Button onClick={() => setFaceDialog('intro')}>{faceAvailable ? t('Set up') : facePractice ? t('Try practice') : t('View options')}</Button>}
        </div>
        {student.face_enrolled && <RoomFaceSetting />}
        {student.telegram_linked === false && <div className="list-row"><span className="tile-icon"><Send size={19} aria-hidden /></span><div className="row-copy"><strong>Telegram</strong><span>{t('Link your Telegram account to sign in with the bot.')}</span></div><TelegramLink account={student.id} /></div>}
      </Panel>
      <BlockedList key={`blocks-${student.id}`} account={student.id} />
      <AppInvitationPreference key={`invites-${student.id}`} account={student.id} />
    </div>
    {faceDialog === 'intro' && <FaceIntro available={faceAvailable} practice={facePractice} tryCamera={()=>setFaceDialog('practice')} nickname={student.nickname} photo={student.photo_url} start={() => setFaceDialog(faceAvailable ? 'capture' : 'practice')} close={closeFace} />}
    {faceDialog === 'practice' && facePractice && <FacePractice close={closeFace} />}
    {faceDialog === 'capture' && faceAvailable && <Dialog title={t("Set up Face ID")} close={closeFace}><FaceCapture nickname={student.nickname} enroll account={student.id} cancel={closeFace} reauthenticate={() => setFaceDialog('reauthenticate')} complete={async () => { await reload(); closeFace() }} /></Dialog>}
    {faceDialog === 'reauthenticate' && faceAvailable && <Dialog title={t('Confirm it’s you')} close={closeFace}>
      <ErrorMessage>{t(reauthError)}</ErrorMessage>
      {window.Telegram?.WebApp?.initData
        ? <Button icon={Send} onClick={() => { void reauthenticate({ init_data: window.Telegram!.WebApp!.initData }) }}>{t('Confirm with Telegram')}</Button>
        : <TelegramLogin signIn={widgetReauthenticate} />}
      <EmailSignIn nickname={student.nickname} complete={async () => setFaceDialog('capture')} />
    </Dialog>}
    {faceDialog === 'remove' && <Dialog title={t("Remove Face ID?")} close={closeFace}><p className="muted">{t('You’ll need to set up Face ID again before you can sign in with your camera.')}</p><ErrorMessage>{error}</ErrorMessage><div className="dialog-actions"><Button onClick={closeFace}>{t('Cancel')}</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save('/face', 'DELETE')) closeFace() }}>{busy ? t('Removing…') : t('Remove Face ID')}</Button></div></Dialog>}
    {editing && <Dialog title={t("Edit profile")} close={() => setEditing(false)}><form className="form" onSubmit={update}>
      <div className="field-grid"><label>{t('Given name')}<input name="name" autoComplete="given-name" maxLength={80} defaultValue={student.name} /></label><label>{t('Surname')}<input name="surname" autoComplete="family-name" maxLength={80} defaultValue={student.surname} /></label></div>
      <label>{t('ISIC number')}<input name="isic" pattern="[A-Za-z0-9 \-]{1,32}" title={t('Letters, digits, spaces or hyphens')} maxLength={32} defaultValue={student.isic} /></label>
      <ErrorMessage>{error}</ErrorMessage>
      <Button type="submit" variant="primary" disabled={busy}>{busy ? t('Saving…') : t('Save changes')}</Button>
    </form></Dialog>}
    {photoOpen && <Dialog title={t('Change profile photo')} close={() => setPhotoOpen(false)}><PhotoPicker save={save} busy={busy} error={error} done={photoSaved} /></Dialog>}
  </>
}
