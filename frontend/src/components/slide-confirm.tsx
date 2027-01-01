import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import { ChevronsRight } from 'lucide-react'
import './slide-confirm.css'

/** The same control as auth-api's consent page (static/slide.js): a full drag, a tap,
    Enter or Space confirms; an incomplete drag never produces a click. */
export function SlideConfirm({ children, label, disabled, slideOnly, onConfirm }: {
  children: ReactNode; label: string; disabled?: boolean
  /** A tap or a mouse click does nothing: only a full drag, or the keyboard. */
  slideOnly?: boolean; onConfirm: () => void
}) {
  const rail = useRef<HTMLDivElement>(null)
  const knob = useRef<HTMLButtonElement>(null)
  const fill = useRef<HTMLSpanElement>(null)
  const gesture = useRef<{ id: number; x: number }>(null)
  const suppress = useRef(false)
  const timer = useRef<number>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])

  const max = () => Math.max(0, rail.current!.clientWidth - knob.current!.offsetWidth - 8)
  function reset() {
    gesture.current = null
    rail.current?.classList.remove('dragging', 'done')
    if (knob.current) knob.current.style.left = ''
    if (fill.current) fill.current.style.width = ''
  }
  function lost(pointer: number) {
    if (gesture.current?.id !== pointer) return
    suppress.current = true
    reset()
  }

  return <div className="slide" ref={rail}>
    <span ref={fill} className="slide-fill" aria-hidden />
    <span className="slide-label" aria-hidden>{children}</span>
    <button ref={knob} type="button" className="knob" aria-label={label} disabled={disabled}
      onPointerDown={event => {
        if (!event.isPrimary || event.button !== 0 || rail.current!.classList.contains('done')) return
        suppress.current = false
        gesture.current = { id: event.pointerId, x: event.clientX }
        event.currentTarget.setPointerCapture(event.pointerId)
        rail.current!.classList.add('dragging')
      }}
      onPointerMove={event => {
        const start = gesture.current
        if (!start || start.id !== event.pointerId) return
        const delta = event.clientX - start.x
        suppress.current ||= Math.abs(delta) > 4
        const offset = Math.max(0, Math.min(max(), delta))
        event.currentTarget.style.left = `${4 + offset}px`
        fill.current!.style.width = `${event.currentTarget.offsetWidth + offset}px`
      }}
      onPointerUp={event => {
        const start = gesture.current
        if (!start || start.id !== event.pointerId) return
        const delta = event.clientX - start.x
        suppress.current ||= Math.abs(delta) > 4
        if (delta <= 4 || delta < max() - 4) { reset(); return }
        gesture.current = null
        rail.current!.classList.remove('dragging')
        rail.current!.classList.add('done')
        timer.current = window.setTimeout(() => {
          reset()
          if (!knob.current?.disabled) onConfirm()
        }, matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 180)
      }}
      onPointerCancel={event => lost(event.pointerId)}
      onLostPointerCapture={event => lost(event.pointerId)}
      onClick={event => {
        // A click made by Enter, Space or assistive technology has no click count.
        if (((slideOnly || suppress.current) && event.detail !== 0) || rail.current!.classList.contains('done')) return
        onConfirm()
      }}>
      <ChevronsRight size={24} aria-hidden />
    </button>
  </div>
}
