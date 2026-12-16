import { useEffect, useRef, useState } from 'react'
import { Move, ZoomIn } from 'lucide-react'
import { Button, ErrorMessage } from './ui'
import { useT } from '../i18n'

const outputSize = 1000

export function PhotoCrop({ file, busy, cancel, retake, save }: { file: File; busy: boolean; cancel: () => void; retake?: () => void; save: (image: Blob) => Promise<void> }) {
  const t = useT()
  const [image, setImage] = useState<HTMLImageElement>()
  const [zoom, setZoom] = useState(1)
  const [horizontal, setHorizontal] = useState(50)
  const [vertical, setVertical] = useState(50)
  const [encoding, setEncoding] = useState(false)
  const [error, setError] = useState<'' | 'open' | 'prepare'>('')
  const drag = useRef<{ x: number; y: number; horizontal: number; vertical: number; width: number }>(null)
  const side = image ? Math.min(image.naturalWidth, image.naturalHeight) / zoom : 1
  const extraX = image ? image.naturalWidth - side : 0
  const extraY = image ? image.naturalHeight - side : 0
  const x = extraX * horizontal / 100
  const y = extraY * vertical / 100

  useEffect(() => {
    const url = URL.createObjectURL(file)
    const loaded = new Image()
    loaded.src = url
    void loaded.decode().then(() => setImage(loaded)).catch(() => setError('open'))
    return () => URL.revokeObjectURL(url)
  }, [file])
  const message = error === 'open' ? t('This photo could not be opened. Choose another image.') : error === 'prepare' ? t('Unable to prepare this photo. Try another image.') : ''

  async function submit() {
    if (!image) return
    setEncoding(true)
    setError('')
    try {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = outputSize
      const context = canvas.getContext('2d')
      if (!context) throw new Error()
      context.fillStyle = 'white'
      context.fillRect(0, 0, outputSize, outputSize)
      context.drawImage(image, x, y, side, side, 0, 0, outputSize, outputSize)
      const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.93))
      if (!blob) throw new Error()
      await save(blob)
    } catch {
      setError('prepare')
    } finally {
      setEncoding(false)
    }
  }

  return <div className="form">
    {image && <><div className="crop-preview" onPointerDown={event => {
      event.currentTarget.setPointerCapture(event.pointerId)
      drag.current = { x: event.clientX, y: event.clientY, horizontal, vertical, width: event.currentTarget.clientWidth }
    }} onPointerMove={event => {
      const origin = drag.current
      if (!origin) return
      const adjust = (start: number, delta: number, extra: number) => Math.max(0, Math.min(100, start - 100 * delta * side / (origin.width * extra)))
      if (extraX) setHorizontal(adjust(origin.horizontal, event.clientX - origin.x, extraX))
      if (extraY) setVertical(adjust(origin.vertical, event.clientY - origin.y, extraY))
    }} onLostPointerCapture={() => { drag.current = null }}>
      <img alt={t('Cropped profile photo preview')} draggable={false} src={image.src} style={{ width: `${image.naturalWidth / side * 100}%`, height: `${image.naturalHeight / side * 100}%`, left: `${-x / side * 100}%`, top: `${-y / side * 100}%` }} />
    </div>
    <p className="crop-hint muted"><Move size={16} aria-hidden />{t('Drag to reposition your photo.')}</p>
    <label>{t('Zoom')} <ZoomIn size={16} aria-hidden /><input type="range" min={1} max={3} step={0.01} value={zoom} onChange={event => setZoom(+event.target.value)} /></label>
    {(extraX > 0 || extraY > 0) && <div className="field-grid">
      {extraX > 0 && <label>{t('Horizontal position')}<input type="range" value={horizontal} onChange={event => setHorizontal(+event.target.value)} /></label>}
      {extraY > 0 && <label>{t('Vertical position')}<input type="range" value={vertical} onChange={event => setVertical(+event.target.value)} /></label>}
    </div>}</>}
    <ErrorMessage>{message}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={retake ?? cancel} disabled={encoding || busy}>{retake ? t('Retake photo') : t('Choose another')}</Button><Button variant="primary" disabled={!image || encoding || busy} onClick={() => { void submit() }}>{encoding || busy ? t('Saving…') : t('Save photo')}</Button></div>
  </div>
}
