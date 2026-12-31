import { useEffect, useRef, useState } from 'react'
import { Camera } from 'lucide-react'
import { Button, ErrorMessage } from './ui'
import { useT } from '../i18n'

export function CameraCapture({ onPhoto, busy }: { onPhoto: (file: File) => void; busy: boolean }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 1920 }, height: { ideal: 1440 } }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(() => { if (active) setFailed(true) })
    return () => {
      active = false
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [])

  function capture() {
    const frame = video.current
    if (!frame || !frame.videoWidth || !frame.videoHeight) return
    const canvas = document.createElement('canvas')
    const scale = Math.min(1, 1600 / Math.max(frame.videoWidth, frame.videoHeight))
    canvas.width = Math.round(frame.videoWidth * scale)
    canvas.height = Math.round(frame.videoHeight * scale)
    const context = canvas.getContext('2d')
    if (!context) return
    context.drawImage(frame, 0, 0, canvas.width, canvas.height)
    canvas.toBlob(blob => {
      if (blob && video.current) onPhoto(new File([blob], 'camera.jpg', { type: 'image/jpeg' }))
    }, 'image/jpeg', 0.9)
  }

  return <><ErrorMessage>{failed ? t('Unable to open your camera. You can still upload a photo.') : ''}</ErrorMessage><video ref={video} className="camera-preview" autoPlay muted playsInline hidden={failed} onCanPlay={() => setReady(true)} />
    {!failed && <Button icon={Camera} variant="primary" disabled={!ready || busy} onClick={capture}>{busy ? t('Uploading…') : t('Use camera photo')}</Button>}
  </>
}
