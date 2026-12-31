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

const generic = 'Unable to open the camera. Upload a QR image or paste the sign-in link below.'
const decoderFailed = 'The QR reader couldn’t start. Reload the page or paste the sign-in link below.'
const cameraErrors: Record<string, string> = {
  NotAllowedError: 'Camera access was denied. Allow it in your browser or app settings, or upload a QR image or paste the sign-in link below.',
  SecurityError: 'Camera access was denied. Allow it in your browser or app settings, or upload a QR image or paste the sign-in link below.',
  NotFoundError: 'No camera found. Upload a QR image or paste the sign-in link below.',
  OverconstrainedError: 'No camera found. Upload a QR image or paste the sign-in link below.',
}

/** Why this page cannot ask for a camera at all. */
function unavailable() {
  if (window.isSecureContext === false) return 'The camera needs a secure (HTTPS) connection. Upload a QR image or paste the sign-in link below.'
  if (!navigator.mediaDevices?.getUserMedia) return 'This app can’t use the camera. Upload a QR image or paste the sign-in link below.'
  return ''
}

/** The in-app scanner. jsQR decodes, so it does not depend on BarcodeDetector. */
export function QrCamera({ onScan }: { onScan: (value: string) => void }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  const [failure, setFailure] = useState(unavailable)

  useEffect(() => {
    if (unavailable()) return
    let active = true
    let stream: MediaStream | undefined
    let next: ReturnType<typeof setTimeout> | undefined
    const release = () => stream?.getTracks().forEach(track => track.stop())
    const fail = (message: string) => {
      release()
      if (active) setFailure(message)
    }

    async function start() {
      const loaded = await import('jsqr').catch(() => undefined)
      if (!loaded) return fail(decoderFailed)
      const decode = loaded.default
      if (!active) return
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false })
      const frame = video.current
      if (!active || !frame) return release()
      frame.srcObject = stream
      const canvas = document.createElement('canvas')

      function scan() {
        if (!active || !frame) return
        if (!document.hidden && frame.videoWidth && frame.videoHeight && frame.readyState >= 2) {
          let result
          try {
            const pixels = scanFrame(canvas, frame, frame.videoWidth, frame.videoHeight)
            result = decode(pixels.data, pixels.width, pixels.height)
          } catch {
            return fail(decoderFailed)
          }
          if (result) {
            release()
            onScan(result.data)
            return
          }
        }
        next = setTimeout(scan, 210)
      }

      await frame.play()
      scan()
    }

    void start().catch((error: unknown) => {
      const name = error instanceof Error || error instanceof DOMException ? error.name : ''
      fail(Object.hasOwn(cameraErrors, name) ? cameraErrors[name] : generic)
    })
    return () => {
      active = false
      clearTimeout(next)
      release()
    }
  }, [onScan])

  return <>
    <ErrorMessage>{failure && t(failure)}</ErrorMessage>
    {!failure && <div className="scan-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline aria-label={t('QR camera preview')} onCanPlay={() => setReady(true)} />
      {ready ? <span className="scan-target" aria-hidden /> : <p role="status">{t('Opening camera…')}</p>}
    </div>}
  </>
}
