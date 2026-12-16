import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { BadgeCheck, Camera, CreditCard, ImagePlus, MapPin, Pencil, ScanFace, Send, Users, Waves } from 'lucide-react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { EmailSignIn, TelegramLink } from '../auth'
import { CameraCapture } from '../components/camera'
import { FaceCapture, FaceIntro, FacePractice } from '../components/face'
import { PhotoCrop } from '../components/photo-crop'
import { Avatar, Button, Dialog, ErrorMessage, Heading, Jump, Panel } from '../components/ui'
import { PeerProfile } from './peers'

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
  const [editing, setEditing] = useState(false)
  const [photoOpen, setPhotoOpen] = useState(false)
  const [photoError, setPhotoError] = useState('')
  const [cameraOpen, setCameraOpen] = useState(false)
  const [photo, setPhoto] = useState<File>()
  const [fromCamera, setFromCamera] = useState(false)
  const [faceDialog, setFaceDialog] = useState<'intro' | 'capture' | 'reauthenticate' | 'practice' | 'remove' | ''>(() => student.face_enrolled || !faceAvailable || facePromptSeen(student.id) ? '' : 'intro')
  const upload = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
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

  function previewPhoto(file?: File, captured = false) {
    if (!file) return
    if (file.size > 5 * 1024 * 1024) {
      setPhotoError('Choose a photo up to 5 MiB.')
      return
    }
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      setPhotoError('Choose a JPEG, PNG or WebP photo.')
      return
    }
    setPhotoError('')
    setCameraOpen(false)
    setFromCamera(captured)
    setPhoto(file)
  }

  async function uploadPhoto(image: Blob) {
    const form = new FormData()
    form.append('file', image, 'profile.jpg')
    if (await save('/photo', 'POST', form)) {
      closePhoto()
      if ((faceAvailable || facePractice) && !student.face_enrolled && !facePromptSeen(student.id)) setFaceDialog('intro')
    }
  }

  function closePhoto() {
    setPhotoOpen(false)
    setCameraOpen(false)
    setPhoto(undefined)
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
    const body = Object.fromEntries(['name', 'surname', 'phone_number', 'isic'].map(key => [key, String(form.get(key) ?? '').trim()]))
    if (await save('/me', 'PATCH', body)) setEditing(false)
  }

  return <>
    <Heading title="My profile" subtitle="Your School 21 identity and personal details." action={<Button icon={Pencil} onClick={() => setEditing(true)}>Edit profile</Button>} />
    <div className="profile-grid">
      <Panel className="identity-panel">
        <div className="identity-decoration" aria-hidden />
        <div className="identity-portrait"><Avatar url={student.photo_url} nickname={student.nickname} /><button className="icon-button photo-button" onClick={() => { setPhotoError(''); setPhotoOpen(true) }} aria-label="Change profile photo"><Camera size={17} /></button></div>
        <span className="chip verified"><BadgeCheck size={15} aria-hidden /> Verified student</span>
        <h2>{fullName || student.nickname}</h2><p className="handle">{student.nickname}</p>
        <div className="identity-tags">{student.campus && <span><MapPin size={15} aria-hidden />{student.campus}</span>}{student.wave && <span><Waves size={16} aria-hidden />{student.wave}</span>}</div>
      </Panel>
      <Panel className="profile-card-summary">
        <div className="tile-icon"><CreditCard size={23} aria-hidden /></div><h2>Student card</h2>
        <p>{student.card ? 'Access your digital Intercampus Student Identity Card.' : 'Issue your digital Intercampus Student Identity Card.'}</p>
        <Jump href="/card">{student.card ? 'View student card' : 'Open student card'}</Jump>
      </Panel>
      <Panel title="Personal information">
        <dl className="facts">
          <div><dt>Given name</dt><dd>{student.name || '—'}</dd></div>
          <div><dt>Surname</dt><dd>{student.surname || '—'}</dd></div>
          <div><dt>Tribe</dt><dd>{tribeName || '—'}</dd></div>
          <div><dt>Phone number</dt><dd>{student.phone_number || '—'}</dd></div>
          <div><dt>ISIC number</dt><dd>{student.isic || '—'}</dd></div>
        </dl>
      </Panel>
      <Panel title="Communities">
        {student.communities.length ? <ul className="community-list">{student.communities.map((community, index) => <li key={`${community}-${index}`}><Users size={17} aria-hidden />{community}</li>)}</ul> : <p className="muted">No communities to display.</p>}
      </Panel>
      <PeerProfile key={student.id} account={student.id} />
      <Panel title="Sign-in methods" className="profile-signin">
        <div className="list-row"><span className="tile-icon"><ScanFace size={19} aria-hidden /></span>
          <div className="row-copy"><strong>21ID Face ID</strong><span>{student.face_enrolled ? (faceAvailable ? 'Enabled for sign-in' : 'Enrolled; sign-in unavailable') : faceAvailable ? 'Camera-based sign-in' : facePractice ? 'Camera practice' : 'Unavailable'}</span></div>
          {student.face_enrolled ? <Button onClick={() => setFaceDialog('remove')} disabled={busy}>Remove</Button> : <Button onClick={() => setFaceDialog('intro')}>{faceAvailable ? 'Set up' : facePractice ? 'Try practice' : 'View options'}</Button>}
        </div>
        {student.telegram_linked === false && <div className="list-row"><span className="tile-icon"><Send size={19} aria-hidden /></span><div className="row-copy"><strong>Telegram</strong><span>Link your Telegram account to sign in with the bot.</span></div><TelegramLink account={student.id} /></div>}
      </Panel>
    </div>
    {faceDialog === 'intro' && <FaceIntro available={faceAvailable} practice={facePractice} tryCamera={()=>setFaceDialog('practice')} nickname={student.nickname} photo={student.photo_url} start={() => setFaceDialog(faceAvailable ? 'capture' : 'practice')} close={closeFace} />}
    {faceDialog === 'practice' && facePractice && <FacePractice close={closeFace} />}
    {faceDialog === 'capture' && faceAvailable && <Dialog title="Set up Face ID" close={closeFace}><FaceCapture nickname={student.nickname} enroll account={student.id} cancel={closeFace} reauthenticate={() => setFaceDialog('reauthenticate')} complete={async () => { await reload(); closeFace() }} /></Dialog>}
    {faceDialog === 'reauthenticate' && faceAvailable && <Dialog title="Verify school email for Face ID" close={closeFace}><EmailSignIn nickname={student.nickname} complete={async () => setFaceDialog('capture')} /></Dialog>}
    {faceDialog === 'remove' && <Dialog title="Remove Face ID?" close={closeFace}><p className="muted">You’ll need to set up Face ID again before you can sign in with your camera.</p><ErrorMessage>{error}</ErrorMessage><div className="dialog-actions"><Button onClick={closeFace}>Cancel</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save('/face', 'DELETE')) closeFace() }}>{busy ? 'Removing…' : 'Remove Face ID'}</Button></div></Dialog>}
    {editing && <Dialog title="Edit profile" close={() => setEditing(false)}><form className="form" onSubmit={update}>
      <div className="field-grid"><label>Given name<input name="name" autoComplete="given-name" maxLength={80} defaultValue={student.name} /></label><label>Surname<input name="surname" autoComplete="family-name" maxLength={80} defaultValue={student.surname} /></label></div>
      <label>Phone number<input name="phone_number" type="tel" autoComplete="tel" pattern="\+?[0-9 \(\)\-]{5,25}" title="5 to 25 digits, spaces, parentheses or hyphens, with an optional leading +" maxLength={26} defaultValue={student.phone_number} /></label>
      <label>ISIC number<input name="isic" pattern="[A-Za-z0-9 \-]{1,32}" title="Letters, digits, spaces or hyphens" maxLength={32} defaultValue={student.isic} /></label>
      <ErrorMessage>{error}</ErrorMessage>
      <Button type="submit" variant="primary" disabled={busy}>{busy ? 'Saving…' : 'Save changes'}</Button>
    </form></Dialog>}
    {photoOpen && <Dialog title={photo ? 'Crop profile photo' : 'Change profile photo'} close={closePhoto}><ErrorMessage>{photoError || error}</ErrorMessage>
      {photo ? <PhotoCrop file={photo} busy={busy} cancel={() => setPhoto(undefined)} retake={fromCamera ? () => {
        setPhoto(undefined)
        if (typeof navigator.mediaDevices?.getUserMedia === 'function') setCameraOpen(true)
        else requestAnimationFrame(() => camera.current?.click())
      } : undefined} save={uploadPhoto} /> : <><p className="muted">JPEG, PNG or WebP, up to 5 MiB.</p>
      <div className="form"><Button icon={ImagePlus} onClick={() => upload.current?.click()} disabled={busy}>Upload photo</Button><Button icon={Camera} onClick={() => {
        if (typeof navigator.mediaDevices?.getUserMedia === 'function') setCameraOpen(open => !open)
        else camera.current?.click()
      }} disabled={busy}>{cameraOpen ? 'Close camera' : 'Take a photo'}</Button>
      {cameraOpen && <CameraCapture onPhoto={file => previewPhoto(file, true)} busy={busy} />}
      </div>
      <input ref={upload} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; previewPhoto(file) }} />
      <input ref={camera} type="file" accept="image/*" capture="user" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; previewPhoto(file, true) }} />
    </>}
    </Dialog>}
  </>
}
