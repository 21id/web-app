import { useState } from 'react'
import { BellRing, Search } from 'lucide-react'
import type { Save, Student } from '../api'
import { ContactsForm } from '../components/contacts-form'
import { PhotoPicker } from '../components/photo-picker'
import { Avatar, Button, Heading, Panel } from '../components/ui'
import { useT } from '../i18n'
import { CardIssueState, useCardIssue } from './card'
import './profile.css'

export function PhotoStep({ student, save, busy, error, next }: { student: Student; save: Save; busy: boolean; error: string; next: () => void }) {
  const t = useT()
  return <Panel title={t('Add a photo')} className="onboarding-step">
    <p className="muted">{t('A photo helps other students recognise you. You can skip it and add one later.')}</p>
    {student.photo_url && <Avatar url={student.photo_url} nickname={student.nickname} />}
    <PhotoPicker save={save} busy={busy} error={error} done={next} />
    <Button onClick={next} disabled={busy}>{student.photo_url ? t('Continue') : t('Skip for now')}</Button>
  </Panel>
}

export function CardSummary({ student }: { student: Student }) {
  const t = useT()
  return <>
    <div className="list-row"><Avatar url={student.photo_url} nickname={student.nickname} /><div className="row-copy"><strong>{t('Your digital card is ready')}</strong><span>{student.photo_url ? student.nickname : t('It shows your initials until you add a photo.')}</span></div></div>
    <a className="button" href="/card">{t('View student card')}</a>
  </>
}

function FinishStep({ student, reload, done }: { student: Student; reload: () => Promise<void>; done: () => void }) {
  const t = useT()
  const issue = useCardIssue(student, reload)
  return <>
    <Panel title={t('Student card')} className="onboarding-step">
      {student.card ? <CardSummary student={student} /> : <CardIssueState {...issue} />}
    </Panel>
    <Notices />
    <Button variant="primary" onClick={done}>{t('Open my profile')}</Button>
  </>
}

export function Notices() {
  const t = useT()
  return <Panel className="onboarding-step">
    <div className="list-row"><span className="tile-icon"><BellRing size={19} aria-hidden /></span><div className="row-copy"><strong>{t('Keep the bot unblocked')}</strong><span>{t('21ID sends sign-in requests and important news through the Telegram bot.')}</span></div></div>
    <div className="list-row"><span className="tile-icon"><Search size={19} aria-hidden /></span><div className="row-copy"><strong>{t('Students can find you')}</strong><span>{t('Verified students can search for you and see your nickname, campus, wave, tribe and photo.')}</span></div></div>
  </Panel>
}

export function Onboarding({ student, save, reload, busy, error, done }: {
  student: Student; save: Save; reload: () => Promise<void>; busy: boolean; error: string; done: () => void
}) {
  const t = useT()
  const [step, setStep] = useState(0)
  return <div className="onboarding">
    <Heading title={t('Welcome to 21ID')} subtitle={t('Step {step} of {total}', { step: step + 1, total: 3 })} />
    {step === 0 && <PhotoStep student={student} save={save} busy={busy} error={error} next={() => setStep(1)} />}
    {step === 1 && <Panel title={t('Your contacts')} className="onboarding-step">
      <p className="muted">{t('Choose what other students can see. You can change this any time.')}</p>
      <ContactsForm account={student.id} submitLabel={t('Save and continue')} saved={async () => { await reload(); setStep(2) }} />
      <Button onClick={() => setStep(2)}>{t('Skip for now')}</Button>
    </Panel>}
    {step === 2 && <FinishStep student={student} reload={reload} done={done} />}
  </div>
}
