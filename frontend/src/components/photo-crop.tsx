import { useEffect, useRef, useState } from 'react'
import { Move, ZoomIn } from 'lucide-react'
import { Button, ErrorMessage } from './ui'
import { useT } from '../i18n'
import { cropArea, outputSize } from '../card-orders'

/** What a cropped picture must be; without `minimum` it is a square profile photo. */
export interface CropShape { ratio: number; height: number; minimum?: { width: number; height: number } }
const square: CropShape = { ratio: 1, height: 1000 }

export function PhotoCrop({ file, busy, cancel, retake, save, shape = square }: { shape?: CropShape; file: File; busy: boolean; cancel: () => void; retake?: () => void; save: (image: Blob) => Promise<void> }) {
  const t = useT()
  const [image, setImage] = useState<HTMLImageElement>()
  const [zoom, setZoom] = useState(1)
  const [horizontal, setHorizontal] = useState(50)
  const [vertical, setVertical] = useState(50)
  const [encoding, setEncoding] = useState(false)
  const [error, setError] = useState<'' | 'open' | 'prepare'>('')
  const drag = useRef<{ x: number; y: number; horizontal: number; vertical: number; width: number }>(null)
  const natural = { width: image?.naturalWidth ?? 1, height: image?.naturalHeight ?? 1 }
  const { x, y, width, height } = cropArea(natural, shape.ratio, zoom, horizontal, vertical)
  const extraX = natural.width - width
  const extraY = natural.height - height
  // The profile photo keeps its fixed size; a photo for printing is never enlarged.
  const output = shape.minimum ? outputSize({ x, y, width, height }, shape.ratio, shape.height) : { width: shape.height * shape.ratio, height: shape.height }
  const small = Boolean(image && shape.minimum && (output.width < shape.minimum.width || output.height < shape.minimum.height))
  const wholeSmall = small && zoom === 1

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
      canvas.width = output.width
      canvas.height = output.height
      const context = canvas.getContext('2d')
      if (!context) throw new Error()
      context.fillStyle = 'white'
      context.fillRect(0, 0, output.width, output.height)
      context.drawImage(image, x, y, width, height, 0, 0, output.width, output.height)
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
    {image && <><div className="crop-preview" style={{ aspectRatio: shape.ratio }} onPointerDown={event => {
      event.currentTarget.setPointerCapture(event.pointerId)
      drag.current = { x: event.clientX, y: event.clientY, horizontal, vertical, width: event.currentTarget.clientWidth }
    }} onPointerMove={event => {
      const origin = drag.current
      if (!origin) return
      const adjust = (start: number, delta: number, extra: number) => Math.max(0, Math.min(100, start - 100 * delta * width / (origin.width * extra)))
      if (extraX) setHorizontal(adjust(origin.horizontal, event.clientX - origin.x, extraX))
      if (extraY) setVertical(adjust(origin.vertical, event.clientY - origin.y, extraY))
    }} onLostPointerCapture={() => { drag.current = null }}>
      <img alt={t('Cropped profile photo preview')} draggable={false} src={image.src} style={{ width: `${image.naturalWidth / width * 100}%`, height: `${image.naturalHeight / height * 100}%`, left: `${-x / width * 100}%`, top: `${-y / height * 100}%` }} />
    </div>
    {small && <p className="notice" role="alert">{t(wholeSmall ? 'This photo is too small to print sharply: {size}. At least {minimum} is needed. Choose another photo.' : 'Zoomed in too far to print sharply: {size}. At least {minimum} is needed.', { size: `${output.width}×${output.height}`, minimum: `${shape.minimum!.width}×${shape.minimum!.height}` })}</p>}
    <p className="crop-hint muted"><Move size={16} aria-hidden />{t('Drag to reposition your photo.')}</p>
    <label>{t('Zoom')} <ZoomIn size={16} aria-hidden /><input type="range" min={1} max={3} step={0.01} value={zoom} onChange={event => setZoom(+event.target.value)} /></label>
    {(extraX > 0 || extraY > 0) && <div className="field-grid">
      {extraX > 0 && <label>{t('Horizontal position')}<input type="range" value={horizontal} onChange={event => setHorizontal(+event.target.value)} /></label>}
      {extraY > 0 && <label>{t('Vertical position')}<input type="range" value={vertical} onChange={event => setVertical(+event.target.value)} /></label>}
    </div>}</>}
    <ErrorMessage>{message}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={retake ?? cancel} disabled={encoding || busy}>{retake ? t('Retake photo') : t('Choose another')}</Button><Button variant="primary" disabled={!image || small || encoding || busy} onClick={() => { void submit() }}>{encoding || busy ? t('Saving…') : t('Save photo')}</Button></div>
  </div>
}
