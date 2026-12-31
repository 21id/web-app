// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { carriedNickname } from '../auth'
import { FaceCapture } from './face'

class FakeStream { getTracks() { return [{ stop: vi.fn() }] } }

let root: Root
const host = document.createElement('div')
const start = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ code: 'face_busy', message: 'Busy' }), { status: 503 }))
const camera = vi.fn(async () => new FakeStream())

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('MediaStream', FakeStream)
  vi.stubGlobal('fetch', start)
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: camera } })
  root = createRoot(host)
  await act(async () => root.render(<FaceCapture complete={vi.fn()} typeNickname={vi.fn()} />))
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const canPlay = () => act(async () => { host.querySelector('video')!.dispatchEvent(new Event('canplay')) })

it('starts the check with the camera, without a click, and only once', async () => {
  expect(camera).toHaveBeenCalledTimes(1)
  expect(start).not.toHaveBeenCalled()
  await canPlay()
  expect(start).toHaveBeenCalledTimes(1)
  expect(start.mock.calls[0][0]).toBe('/api/face/start')
  // After a failure the student decides: a stalled video must not spend another try.
  await canPlay()
  expect(start).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain('Try again')
})

it('accepts only a nickname from the hosted page', () => {
  expect(carriedNickname('#nickname=alice')).toBe('alice')
  expect(carriedNickname('#nickname=a%20b')).toBe('')
  expect(carriedNickname('')).toBe('')
})
