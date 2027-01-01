// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { find, fire, settle, setup, show } from '../../test/harness'
import { SlideConfirm } from './slide-confirm'

setup()

const pointer = (type: string, clientX: number, extra: object = {}) =>
  { const { button = 0, ...rest } = extra as { button?: number }; return Object.assign(new MouseEvent(type, { bubbles: true, clientX, button }), { pointerId: 1, isPrimary: true, ...rest }) }

async function slider(onConfirm: () => void, props: { slideOnly?: boolean } = {}) {
  await show(<SlideConfirm label="Agree" onConfirm={onConfirm} {...props}>Slide</SlideConfirm>)
  const knob = find('Agree') as HTMLButtonElement
  knob.setPointerCapture = () => undefined
  Object.defineProperty(knob.parentElement!, 'clientWidth', { value: 200 })
  Object.defineProperty(knob, 'offsetWidth', { value: 40 })
  return knob
}

describe('the slider of a consent', () => {
  it('confirms once after a full drag and ignores other pointers', async () => {
    const onConfirm = vi.fn()
    const knob = await slider(onConfirm, { slideOnly: true })
    await fire(knob, pointer('pointerdown', 0, { button: 2 }))
    await fire(knob, pointer('pointermove', 300))
    await fire(knob, pointer('pointerdown', 0))
    await fire(knob, pointer('pointermove', 300, { pointerId: 2 }))
    await fire(knob, pointer('pointerup', 300, { pointerId: 2 }))
    expect(knob.style.left).toBe('')
    await fire(knob, pointer('pointermove', 300))
    expect(knob.style.left).toBe('156px')
    await fire(knob, pointer('pointerup', 300))
    await fire(knob, pointer('pointerdown', 0))
    await settle(20)
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('goes back after half a drag or a cancelled one, without the click counting', async () => {
    const onConfirm = vi.fn()
    const knob = await slider(onConfirm)
    await fire(knob, pointer('pointerdown', 0))
    await fire(knob, pointer('pointermove', 60))
    await fire(knob, pointer('pointerup', 60))
    await fire(knob, new MouseEvent('click', { bubbles: true, detail: 1 }))
    await fire(knob, pointer('pointerdown', 0))
    await fire(knob, pointer('pointermove', 60))
    await fire(knob, pointer('pointercancel', 60, { pointerId: 2 }))
    expect(knob.style.left).not.toBe('')
    await fire(knob, pointer('pointercancel', 60))
    expect(knob.style.left).toBe('')
    expect(onConfirm).not.toHaveBeenCalled()
    await fire(knob, new MouseEvent('click', { bubbles: true, detail: 0 }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })
})
