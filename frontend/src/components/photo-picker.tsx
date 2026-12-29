import { useRef, useState } from 'react'
import { Camera, ImagePlus } from 'lucide-react'
import type { Save } from '../api'
import { useT } from '../i18n'
import { CameraCapture } from './camera'
import { PhotoCrop } from './photo-crop'
import { Button, ErrorMessage } from './ui'

/** Upload or take a photo, crop it and save it as the profile photo. */
export function PhotoPicker({ save, busy, error, done, primary = false }: { save: Save; busy: boolean; error: string; done: () => void; primary?: boolean }) {
  const t = useT()
  const [problem, setProblem] = useState('')
  const [cameraOpen, setCameraOpen] = useState(false)
  const [photo, setPhoto] = useState<File>()
  const [fromCamera, setFromCamera] = useState(false)
  const upload = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)

  function preview(file?: File, captured = false) {
    if (!file) return
    if (file.size > 5 * 1024 * 1024) return setProblem('Choose a photo up to 5 MiB.')
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) return setProblem('Choose a JPEG, PNG or WebP photo.')
    setProblem('')
    setCameraOpen(false)
    setFromCamera(captured)
    setPhoto(file)
  }

  async function send(image: Blob) {
    const form = new FormData()
    form.append('file', image, 'profile.jpg')
    if (await save('/photo', 'POST', form)) {
      setPhoto(undefined)
      done()
    }
  }

  const canStream = () => typeof navigator.mediaDevices?.getUserMedia === 'function'

  return <>
    <ErrorMessage>{problem ? t(problem) : error}</ErrorMessage>
    {photo ? <PhotoCrop file={photo} busy={busy} cancel={() => setPhoto(undefined)} retake={fromCamera ? () => {
      setPhoto(undefined)
      if (canStream()) setCameraOpen(true)
      else requestAnimationFrame(() => camera.current?.click())
    } : undefined} save={send} /> : <>
      <p className="muted">{t('JPEG, PNG or WebP, up to 5 MiB.')}</p>
      <div className="photo-choices">
        <Button icon={ImagePlus} variant={primary && !cameraOpen ? 'primary' : 'secondary'} onClick={() => upload.current?.click()} disabled={busy}>{t('Upload photo')}</Button>
        <Button icon={Camera} disabled={busy} onClick={() => {
          if (canStream()) setCameraOpen(open => !open)
          else camera.current?.click()
        }}>{cameraOpen ? t('Close camera') : t('Take a photo')}</Button>
        {cameraOpen && <CameraCapture onPhoto={file => preview(file, true)} busy={busy} />}
      </div>
      <input ref={upload} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; preview(file) }} />
      <input ref={camera} type="file" accept="image/*" capture="user" hidden onChange={event => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; preview(file, true) }} />
    </>}
  </>
}
