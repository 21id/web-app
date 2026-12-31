import { Suspense, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ArrowLeft, Check, ScanFace } from 'lucide-react'
import type { Save, Student } from '../api'
import { ContactsForm } from '../components/contacts-form'
import { PhotoPicker } from '../components/photo-picker'
import { Brand, Button, ErrorMessage, Row, useTitle } from '../components/ui'
import { useT } from '../i18n'
import { CardIssueState, issueCard, useCardIssue } from './card'
import { CardFront } from './card-front'
import { HardwareDevices } from './hardware'
import { TelegramRow, useFaceSetup } from './security'
import './profile.css'
import './settings.css'

interface Props {
  student: Student; save: Save; reload: () => Promise<void>; busy: boolean; error: string
  faceAvailable?: boolean; hardware?: boolean; done: () => void
}

type StepId = 'photo' | 'name' | 'contacts' | 'signin' | 'done'

const titles: Record<StepId, [title: string, text: string]> = {
  photo: ['Add your photo', 'It helps other students recognise you.'],
  name: ['Check your name', 'It is printed on your student card.'],
  contacts: ['How can students reach you?', 'You decide what they see.'],
  signin: ['Sign in faster next time', 'Set up what suits you. You can do it later in Security.'],
  done: ['You’re all set', 'Change any of this later in your profile.'],
}

/** Staff have no student card and are not in the student directory. */
const staffTexts: Partial<Record<StepId, string>> = {
  photo: 'It helps people recognise you.',
  name: 'It is shown in your profile and to apps you allow.',
}

/** Only where a reload left off; whether the steps are over is the server's to say. */
const place = (account: string) => `21id:welcome:${account}`
function storedStep(account: string) {
  try {
    return localStorage.getItem(place(account))
  } catch {
    return null
  }
}
function storeStep(account: string, step: StepId) {
  try {
    localStorage.setItem(place(account), step)
  } catch {
    // Without storage a reload starts at the first step.
  }
}

export function CardSummary({ student }: { student: Student }) {
  const t = useT()
  return <p className="welcome-ready" role="status"><Check size={18} aria-hidden /><span><strong>{t('Your digital card is ready')}</strong>{!student.photo_url && <> {t('It shows your initials until you add a photo.')}</>}</span></p>
}

/** The student's own card; before it is issued the numbers are dashes. */
function OwnCard({ student }: { student: Student }) {
  return <div className="welcome-card"><div className="id-card-viewport">
    <Suspense fallback={null}><CardFront student={student} card={student.card ?? { student_id: '', document: '' }} /></Suspense>
  </div></div>
}

/** One main action, with back and skip as quiet text under it; stays at the bottom of the screen. */
function Actions({ back, skip, children }: { back?: () => void; skip?: () => void; children?: ReactNode }) {
  const t = useT()
  return <div className="welcome-actions">
    {children}
    {(back || skip) && <div>
      {back && <button type="button" className="welcome-quiet" onClick={back}><ArrowLeft size={16} aria-hidden />{t('Back')}</button>}
      {skip && <button type="button" className="welcome-quiet welcome-skip" onClick={skip}>{t('Skip')}</button>}
    </div>}
  </div>
}

interface Names { name: string; surname: string }

function NameStep({ student, save, busy, error, next, back, typed }: Pick<Props, 'student' | 'save' | 'busy' | 'error'> & { next: () => void; back?: () => void; typed: (names: Names) => void }) {
  const t = useT()
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body = Object.fromEntries((['name', 'surname', 'isic'] as const).map(key => [key, String(form.get(key) ?? '').trim()]))
    // Unchanged values stay as School 21 has them.
    if (body.name === student.name && body.surname === student.surname && body.isic === (student.isic ?? '')) next()
    else if (await save('/me', 'PATCH', body)) next()
  }
  return <form className="form welcome-fill" onSubmit={submit} onInput={event => {
    const form = new FormData(event.currentTarget)
    typed({ name: String(form.get('name') ?? ''), surname: String(form.get('surname') ?? '') })
  }}>
    <div className="field-grid">
      <label>{t('Given name')}<input name="name" autoComplete="given-name" maxLength={80} defaultValue={student.name} /></label>
      <label>{t('Surname')}<input name="surname" autoComplete="family-name" maxLength={80} defaultValue={student.surname} /></label>
    </div>
    {!student.account_type && <label>{t('ISIC number')}<input name="isic" pattern="[A-Za-z0-9 \-]{1,32}" title={t('Letters, digits, spaces or hyphens')} maxLength={32} defaultValue={student.isic} placeholder={t('Leave empty if you have none')} /></label>}
    <ErrorMessage>{error}</ErrorMessage>
    <Actions back={back} skip={next}><Button type="submit" variant="primary" disabled={busy}>{busy ? t('Saving…') : t('Continue')}</Button></Actions>
  </form>
}

/** Two ways in besides the code; neither is chosen for the student. */
function SignInStep(props: Props) {
  const t = useT()
  const face = useFaceSetup(props)
  const { student, hardware } = props
  const faceAvailable = props.faceAvailable && !student.account_type
  return <div className="welcome-choices">
    {faceAvailable && <ul className="item-list">
      <Row icon={ScanFace} title={t('21ID Face ID')} detail={student.face_enrolled ? t('Set up. You can sign in with your face.') : t('Look at the camera instead of waiting for a code.')}>
        {student.face_enrolled ? <span className="chip verified"><Check size={14} aria-hidden />{t('Set up')}</span> : <Button onClick={face.setUp}>{t('Set up')}</Button>}
      </Row>
    </ul>}
    {hardware && <HardwareDevices account={student.id} choice />}
    {student.telegram_linked === false && <ul className="item-list"><TelegramRow student={student} /></ul>}
    {face.dialogs}
  </div>
}

function DoneStep({ student, reload }: Pick<Props, 'student' | 'reload'>) {
  const issue = useCardIssue(student, reload)
  return student.card ? <CardSummary student={student} /> : <CardIssueState {...issue} />
}

/** While the on-screen keyboard covers the bottom of the page, the actions move above it. */
function useKeyboardInset(element: { current: HTMLElement | null }) {
  useEffect(() => {
    const view = window.visualViewport
    if (!view) return
    const place = () => element.current?.style.setProperty('--keyboard', `${Math.max(0, window.innerHeight - view.height - view.offsetTop)}px`)
    view.addEventListener('resize', place)
    view.addEventListener('scroll', place)
    return () => {
      view.removeEventListener('resize', place)
      view.removeEventListener('scroll', place)
    }
  }, [element])
}

/** The first sign-in, full screen: one task at a time, each of them optional, beside the card it fills in. */
export function Onboarding(props: Props) {
  const { student, save, reload, busy, error, done } = props
  const t = useT()
  const staff = Boolean(student.account_type)
  // Fixed for the visit: linking Telegram on a step must not remove that step.
  const [steps] = useState<StepId[]>(() => {
    const signin = (props.faceAvailable && !staff) || props.hardware || student.telegram_linked === false
    return ['photo', 'name', ...(staff ? [] : ['contacts' as const]), ...(signin ? ['signin' as const] : []), 'done']
  })
  const [index, setIndex] = useState(() => Math.max(0, steps.indexOf(storedStep(student.id) as StepId)))
  const step = steps[index]
  const [title, studentText] = titles[step]
  const text = (staff && staffTexts[step]) || studentText
  const heading = useRef<HTMLHeadingElement>(null)
  const moved = useRef(false)
  const screen = useRef<HTMLElement>(null)
  useKeyboardInset(screen)
  // What is being typed shows on the card before it is saved.
  const [typed, setTyped] = useState<Names>()
  useTitle(t(title))
  useEffect(() => { if (moved.current) heading.current?.focus() }, [step])

  const go = (to: number) => {
    moved.current = true
    storeStep(student.id, steps[to])
    setIndex(to)
    setTyped(undefined)
    window.scrollTo?.(0, 0)
  }
  const next = () => go(index + 1)
  const back = index > 0 ? () => go(index - 1) : undefined
  function skipAll() {
    if (!student.card && !staff) void issueCard(student.id, reload)
    done()
  }

  return <main className="welcome" ref={screen}>
    <header className="welcome-top">
      <Brand />
      {step !== 'done' && <button type="button" className="welcome-quiet" onClick={skipAll}>{t('Skip setup')}</button>}
    </header>
    <div className="welcome-body">
      {!staff && <OwnCard student={{ ...student, ...typed }} />}
      <div className="welcome-side" style={staff ? { gridColumn: '1 / -1', width: 'min(100%, 560px)', marginInline: 'auto' } : undefined}>
        <div className="welcome-progress">
          <div role="progressbar" aria-label={t('Setup progress')} aria-valuemin={1} aria-valuemax={steps.length} aria-valuenow={index + 1}>
            {steps.map((id, at) => <span key={id} data-done={at <= index || undefined} />)}
          </div>
          <p className="muted">{t('Step {step} of {total}', { step: index + 1, total: steps.length })}</p>
        </div>
        <div className="welcome-step" key={step}>
          <h1 ref={heading} tabIndex={-1}>{t(title)}</h1>
          <p className="muted">{t(text)}</p>
          {step === 'photo' && <div className="welcome-fill">
            <PhotoPicker save={save} busy={busy} error={error} done={next} primary={!student.photo_url} />
            <Actions skip={student.photo_url ? undefined : next}>{student.photo_url && <Button variant="primary" onClick={next} disabled={busy}>{t('Continue')}</Button>}</Actions>
          </div>}
          {step === 'name' && <NameStep student={student} save={save} busy={busy} error={error} next={next} back={back} typed={setTyped} />}
          {step === 'contacts' && <>
            <p className="muted welcome-note">{t('Verified students can search for you and see your nickname, campus, wave, tribe and photo.')}</p>
            <ContactsForm account={student.id} submitLabel={t('Save and continue')} saved={async () => { await reload(); next() }}
              actions={submit => <Actions back={back} skip={next}>{submit}</Actions>} />
          </>}
          {step === 'signin' && <>
            <SignInStep {...props} />
            <Actions back={back}><Button variant="primary" onClick={next}>{t('Continue')}</Button></Actions>
          </>}
          {step === 'done' && <>
            {!staff && <DoneStep student={student} reload={reload} />}
            <Actions back={back}><Button variant="primary" onClick={done}>{t('Start using 21ID')}</Button></Actions>
          </>}
        </div>
      </div>
    </div>
  </main>
}
