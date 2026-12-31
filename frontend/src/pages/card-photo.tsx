import { useRef, useState } from 'react'
import { Camera, Check, ImagePlus } from 'lucide-react'
import { api } from '../api'
import type { CardDraft } from '../card-orders'
import { CameraCapture } from '../components/camera'
import { PhotoCrop } from '../components/photo-crop'
import { Button, Dialog, ErrorMessage } from '../components/ui'
import { useT } from '../i18n'

/** A 3:4 photo for printing. The profile photo is not changed. */
export function CardPhotoDialog({ account, rules, saved, close }: {
  account: string; rules: CardDraft['photo_rules']
  /** Uses the new photo; the dialog stays open with the message when this fails. */
  saved: (draft: CardDraft) => Promise<void> | void
  close: () => void
}) {
  const t = useT()
  const [file, setFile] = useState<File>()
  const [camera, setCamera] = useState(false)
  const [fromCamera, setFromCamera] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const upload = useRef<HTMLInputElement>(null)
  const capture = useRef<HTMLInputElement>(null)
  const minimum = { width: rules.min_width, height: rules.min_height }
  const canStream = () => typeof navigator.mediaDevices?.getUserMedia === 'function'

  function choose(next?: File, captured = false) {
    if (!next) return
    if (next.size > rules.max_bytes && !captured) return setError('Choose a photo up to 5 MiB.')
    if (!captured && !rules.formats.includes(next.type)) return setError('Choose a JPEG, PNG or WebP photo.')
    setError('')
    setCamera(false)
    setFromCamera(captured)
    setFile(next)
  }
  async function send(image: Blob) {
    setBusy(true)
    setError('')
    try {
      const form = new FormData()
      form.append('file', image, 'card.jpg')
      await saved(await api<CardDraft>('/issuance/photo', 'PUT', form, account))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Request failed. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return <Dialog title={t('Photo for the card')} close={close}>
    <ErrorMessage>{error}</ErrorMessage>
    {file ? <PhotoCrop key={`${file.name}-${file.lastModified}-${file.size}`} file={file} busy={busy} shape={{ ratio: 3 / 4, height: 1600, minimum }} cancel={() => { setFile(undefined); setError('') }}
      retake={fromCamera ? () => { setFile(undefined); if (canStream()) setCamera(true) } : undefined} save={send} /> : <div className="card-photo-choice">
      <ul className="photo-rules">
        <li><Check size={16} aria-hidden />{t('At least {size} pixels', { size: `${minimum.width}×${minimum.height}` })}</li>
        <li><Check size={16} aria-hidden />{t('Your whole face, looking at the camera')}</li>
        <li><Check size={16} aria-hidden />{t('A plain, light background')}</li>
        <li><Check size={16} aria-hidden />{t('No hat and no dark glasses')}</li>
      </ul>
      <p className="muted">{t('A person checks every photo before printing. Your profile photo stays as it is.')}</p>
      {camera ? <><CameraCapture onPhoto={photo => choose(photo, true)} busy={busy} /><Button onClick={() => setCamera(false)}>{t('Close camera')}</Button></> : <div className="card-photo-buttons">
        <Button variant="primary" icon={ImagePlus} disabled={busy} onClick={() => upload.current?.click()}>{t('Upload photo')}</Button>
        <Button icon={Camera} disabled={busy} onClick={() => { if (canStream()) setCamera(true); else capture.current?.click() }}>{t('Take a photo')}</Button>
      </div>}
    </div>}
    <input ref={upload} type="file" accept={rules.formats.join(',')} aria-label={t('Upload photo')} hidden onChange={event => { const next = event.currentTarget.files?.[0]; event.currentTarget.value = ''; choose(next) }} />
    <input ref={capture} type="file" accept="image/*" capture="user" aria-label={t('Take a photo')} hidden onChange={event => { const next = event.currentTarget.files?.[0]; event.currentTarget.value = ''; choose(next, true) }} />
  </Dialog>
}
