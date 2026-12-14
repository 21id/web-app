import { useEffect, useRef, useState } from 'react'
import { Camera } from 'lucide-react'
import { Button, ErrorMessage } from './ui'

export function CameraCapture({ onPhoto, busy }: { onPhoto: (file: File) => void; busy: boolean }) {
  const video = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(() => { if (active) setError('Unable to open your camera. You can still upload a photo.') })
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

  return <><ErrorMessage>{error}</ErrorMessage><video ref={video} className="camera-preview" autoPlay muted playsInline hidden={Boolean(error)} onCanPlay={() => setReady(true)} />
    {!error && <Button icon={Camera} variant="primary" disabled={!ready || busy} onClick={capture}>{busy ? 'Uploading…' : 'Use camera photo'}</Button>}
  </>
}
