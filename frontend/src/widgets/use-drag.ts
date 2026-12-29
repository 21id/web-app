import { useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'

const edge = 90

/** Drags a tile by its handle with a mouse, pen or finger. The list changes once, on release:
    moving nodes under a finger would end the gesture. */
export function useDrag(drop: (id: string, target: string) => void) {
  const [drag, setDrag] = useState<{ id: string; over?: string }>()
  const end = useRef<() => void>(undefined)
  useEffect(() => () => end.current?.(), [])

  function start(event: ReactPointerEvent<HTMLElement>, id: string) {
    if (event.button) return
    const tile = event.currentTarget.closest<HTMLElement>('[data-item]')
    if (!tile) return
    event.preventDefault()
    const { pointerId } = event
    const from = { x: event.clientX, y: event.clientY + scrollY }
    let at = { x: event.clientX, y: event.clientY }
    let over: string | undefined
    let frame = 0
    const place = () => {
      tile.style.transform = `translate(${at.x - from.x}px, ${at.y + scrollY - from.y}px)`
      // The dragged tile lets pointer events through, so this is the tile below it.
      const next = document.elementFromPoint(at.x, at.y)?.closest<HTMLElement>('[data-item]')?.dataset.item
      if (next !== over) { over = next === id ? undefined : next; setDrag({ id, over }) }
    }
    const scroll = () => {
      const step = at.y < edge ? at.y - edge : at.y > innerHeight - edge ? at.y - innerHeight + edge : 0
      if (step) { scrollBy(0, step / 6); place() }
      frame = requestAnimationFrame(scroll)
    }
    const move = (next: PointerEvent) => {
      if (next.pointerId !== pointerId) return
      at = { x: next.clientX, y: next.clientY }
      place()
    }
    const stop = () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', release)
      window.removeEventListener('pointercancel', stop)
      window.removeEventListener('keydown', escape)
      tile.style.transform = ''
      end.current = undefined
      setDrag(undefined)
    }
    const release = (next: PointerEvent) => {
      if (next.pointerId !== pointerId) return
      stop()
      if (over) drop(id, over)
    }
    const escape = (next: KeyboardEvent) => { if (next.key === 'Escape') stop() }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', release)
    window.addEventListener('pointercancel', stop)
    window.addEventListener('keydown', escape)
    frame = requestAnimationFrame(scroll)
    end.current = stop
    setDrag({ id })
  }
  return { drag, start }
}
