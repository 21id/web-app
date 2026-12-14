import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { BadgeCheck, Camera, CreditCard, ImagePlus, MapPin, Pencil, Users, Waves } from 'lucide-react'
import type { Save, Student } from '../api'
import { CameraCapture } from '../components/camera'
import { Avatar, Button, Dialog, ErrorMessage, Heading, Jump, Panel } from '../components/ui'

export function Profile({ student, save, busy, error }: { student: Student; save: Save; busy: boolean; error: string }) {
  const [editing, setEditing] = useState(false)
  const [photoOpen, setPhotoOpen] = useState(false)
  const [photoError, setPhotoError] = useState('')
  const [cameraOpen, setCameraOpen] = useState(false)
  const upload = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
  const fullName = [student.name, student.surname].filter(Boolean).join(' ')

  async function uploadPhoto(file?: File) {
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
    const form = new FormData()
    form.append('file', file)
    if (await save('/photo', 'POST', form)) closePhoto()
  }

  function closePhoto() {
    setPhotoOpen(false)
    setCameraOpen(false)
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
          <div><dt>Phone number</dt><dd>{student.phone_number || '—'}</dd></div>
          <div><dt>ISIC number</dt><dd>{student.isic || '—'}</dd></div>
        </dl>
      </Panel>
      <Panel title="Communities">
        {student.communities.length ? <ul className="community-list">{student.communities.map((community, index) => <li key={`${community}-${index}`}><Users size={17} aria-hidden />{community}</li>)}</ul> : <p className="muted">No communities to display.</p>}
      </Panel>
    </div>
    {editing && <Dialog title="Edit profile" close={() => setEditing(false)}><form className="form" onSubmit={update}>
      <div className="field-grid"><label>Given name<input name="name" autoComplete="given-name" maxLength={80} defaultValue={student.name} /></label><label>Surname<input name="surname" autoComplete="family-name" maxLength={80} defaultValue={student.surname} /></label></div>
      <label>Phone number<input name="phone_number" type="tel" autoComplete="tel" pattern="\+?[0-9 \(\)\-]{5,25}" title="5 to 25 digits, spaces, parentheses or hyphens, with an optional leading +" maxLength={26} defaultValue={student.phone_number} /></label>
      <label>ISIC number<input name="isic" pattern="[A-Za-z0-9 \-]{1,32}" title="Letters, digits, spaces or hyphens" maxLength={32} defaultValue={student.isic} /></label>
      <ErrorMessage>{error}</ErrorMessage>
      <Button type="submit" variant="primary" disabled={busy}>{busy ? 'Saving…' : 'Save changes'}</Button>
    </form></Dialog>}
    {photoOpen && <Dialog title="Change profile photo" close={closePhoto}><p className="muted">JPEG, PNG or WebP, up to 5 MiB.</p><ErrorMessage>{photoError || error}</ErrorMessage>
      <div className="form"><Button icon={ImagePlus} onClick={() => upload.current?.click()} disabled={busy}>Upload photo</Button><Button icon={Camera} onClick={() => {
        if (navigator.mediaDevices) setCameraOpen(open => !open)
        else camera.current?.click()
      }} disabled={busy}>{cameraOpen ? 'Close camera' : 'Take a photo'}</Button>
      {cameraOpen && <CameraCapture onPhoto={file => { void uploadPhoto(file) }} busy={busy} />}
      </div>
      <input ref={upload} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; void uploadPhoto(file) }} />
      <input ref={camera} type="file" accept="image/*" capture="user" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; void uploadPhoto(file) }} />
    </Dialog>}
  </>
}
