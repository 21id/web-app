import { useEffect, useRef, useState } from 'react'
import { useT } from '../i18n'
import { ErrorMessage } from './ui'

function scanFrame(canvas: HTMLCanvasElement, source: CanvasImageSource, width: number, height: number) {
  const scale = Math.min(1, 1280 / Math.max(width, height))
  const sampleWidth = Math.max(1, Math.round(width * scale))
  const sampleHeight = Math.max(1, Math.round(height * scale))
  if (canvas.width !== sampleWidth) canvas.width = sampleWidth
  if (canvas.height !== sampleHeight) canvas.height = sampleHeight
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('Canvas unavailable')
  context.drawImage(source, 0, 0, canvas.width, canvas.height)
  return context.getImageData(0, 0, canvas.width, canvas.height)
}

export async function readQrImage(file: File) {
  const source = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = source
    const [{ default: decode }] = await Promise.all([import('jsqr'), image.decode()])
    const frame = scanFrame(document.createElement('canvas'), image, image.naturalWidth, image.naturalHeight)
    return decode(frame.data, frame.width, frame.height)?.data
  } finally {
    URL.revokeObjectURL(source)
  }
}

export function QrCamera({ onScan }: { onScan: (value: string) => void }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    let next: ReturnType<typeof setTimeout> | undefined

    async function start() {
      const { default: decode } = await import('jsqr')
      if (!active) return
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false })
      const frame = video.current
      if (!active || !frame) {
        stream.getTracks().forEach(track => track.stop())
        return
      }
      frame.srcObject = stream
      const canvas = document.createElement('canvas')

      function scan() {
        if (!active || !frame) return
        if (!document.hidden && frame.videoWidth && frame.videoHeight && frame.readyState >= 2) {
          const pixels = scanFrame(canvas, frame, frame.videoWidth, frame.videoHeight)
          const result = decode(pixels.data, pixels.width, pixels.height)
          if (result) {
            stream?.getTracks().forEach(track => track.stop())
            onScan(result.data)
            return
          }
        }
        next = setTimeout(scan, 210)
      }

      await frame.play()
      scan()
    }

    void start().catch(() => {
      stream?.getTracks().forEach(track => track.stop())
      if (active) setFailed(true)
    })
    return () => {
      active = false
      clearTimeout(next)
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [onScan])

  return <>
    <ErrorMessage>{failed ? t('Unable to open the camera. Upload a QR image or paste the sign-in link below.') : ''}</ErrorMessage>
    {!failed && <div className="scan-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline aria-label={t('QR camera preview')} onCanPlay={() => setReady(true)} />
      {ready ? <span className="scan-target" aria-hidden /> : <p role="status">{t('Opening camera…')}</p>}
    </div>}
  </>
}
