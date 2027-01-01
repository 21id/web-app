// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { calls, click, dialog, find, fire, held, page, refusal, reply, routes, sent, setup, settle, show, shows, until } from '../../test/harness'
import { FakeStream, fakeCamera, fakeCanvas, noCamera } from '../../test/media'
import { FaceCapture, FaceIntro, FacePractice, RoomFaceSetting, setDeveloperMode, useTerminalChoice } from './face'

setup()

const later = () => new Date(Date.now() + 60_000).toISOString()
const challenge = () => ({ id: 'ch', directions: ['left', 'right'], expires_at: later() })
const frame = { face: 'ok', centered: true, step: 2, progress: 1, done: true, failed: false }
const video = () => document.querySelector('video')!
const canPlay = () => fire(video(), new Event('canplay'))
/** The camera opens and the check runs by itself. */
async function capture(element: React.ReactNode, ready = true) {
  fakeCamera()
  fakeCanvas()
  await show(element)
  if (ready) await canPlay()
}
const passing = (finish: object = { status: 'ready' }) => {
  routes['POST /face/start'] = challenge
  routes['POST /face/frame'] = frame
  routes['POST /face/finish'] = finish
}

describe('the face check', () => {
  it('sends the photos and finishes signing in', async () => {
    passing()
    const complete = vi.fn(async () => undefined)
    await capture(<FaceCapture nickname="neo" complete={complete} account="a1" />)
    await until(() => complete.mock.calls.length, 'signed in')
    expect(sent('POST', '/face/start')[0].body).toEqual({ nickname: 'neo', enroll: false, consent: true })
    const finish = sent('POST', '/face/finish')[0]
    expect((finish.body as FormData).get('id')).toBe('ch')
    expect((finish.body as FormData).getAll('frames').length).toBeGreaterThan(0)
    expect(finish.account).toBe('a1')
  })

  it('asks who was found before signing in', async () => {
    passing({ status: 'confirm', id: 'f1', nickname: 'neo' })
    routes['POST /face/confirm'] = { status: 'ready' }
    const complete = vi.fn(async () => undefined)
    await capture(<FaceCapture complete={complete} />)
    await shows('Is this you?')
    expect(complete).not.toHaveBeenCalled()
    await click('Yes, sign in')
    expect(sent('POST', '/face/confirm')[0].body).toEqual({ id: 'f1', accept: true })
    expect(complete).toHaveBeenCalledTimes(1)
  })

  it('falls back to the nickname when the student says it is someone else', async () => {
    passing({ status: 'confirm', id: 'f1', nickname: 'neo' })
    routes['POST /face/confirm'] = refusal(500, 'Server error')
    const complete = vi.fn()
    const typeNickname = vi.fn()
    await capture(<FaceCapture complete={complete} typeNickname={typeNickname} />)
    await shows('Is this you?')
    await click('No, it’s not me')
    await shows('Server error')
    routes['POST /face/confirm'] = { status: 'rejected' }
    await click('No, it’s not me')
    expect(typeNickname).toHaveBeenCalled()
    expect(complete).not.toHaveBeenCalled()
  })

  it('shows the number on a new browser and signs in once approved in Telegram', async () => {
    passing({ status: 'approve', id: 'ch', number: 57 })
    routes['POST /face/approve'] = { status: 'ready' }
    const complete = vi.fn(async () => undefined)
    await capture(<FaceCapture nickname="neo" complete={complete} />)
    await shows('57')
    await settle(2100)
    await until(() => complete.mock.calls.length, 'approval')
    expect(sent('POST', '/face/approve')[0].body).toEqual({ id: 'ch' })
  })

  it('keeps waiting while Telegram has not answered, then says it was refused', async () => {
    passing({ status: 'approve', id: 'ch', number: 31 })
    routes['POST /face/approve'] = { status: 'waiting' }
    const complete = vi.fn(async () => undefined)
    const cancel = vi.fn()
    await capture(<FaceCapture nickname="neo" complete={complete} cancel={cancel} />)
    await shows('31')
    await settle(2100)
    expect(sent('POST', '/face/approve')).toHaveLength(1)
    routes['POST /face/approve'] = refusal(403, 'x', 'approval_rejected')
    await settle(2100)
    expect(sent('POST', '/face/approve')).toHaveLength(2)
    expect(complete).not.toHaveBeenCalled()
    expect(page()).not.toContain('31')
    await click('Cancel')
    expect(cancel).toHaveBeenCalled()
  }, 10_000)

  it.each([
    [refusal(429, 'x', 'rate_limited', { retry_after: 2 }), 'Too many tries.', 'Try again in 2 s'],
    [refusal(401, 'x', 'not_recognised'), 'We couldn’t sign you in by face.', 'Try again'],
    [refusal(503, 'x', 'face_unavailable'), 'Face ID is unavailable right now.', undefined],
  ])('explains a refusal and offers another try only when it can help: %#', async (route, message, retry) => {
    routes['POST /face/start'] = route
    await capture(<FaceCapture complete={vi.fn()} cancel={vi.fn()} />)
    await shows(message)
    if (retry) expect(find(retry)).toBeTruthy()
    else expect(find('Try again')).toBeUndefined()
  })

  it('counts the pause down and then records again', async () => {
    routes['POST /face/start'] = refusal(429, 'x', 'rate_limited', { retry_after: 1 })
    await capture(<FaceCapture complete={vi.fn()} />)
    await settle(1100)
    passing()
    await click('Try again')
    await until(() => sent('POST', '/face/finish').length)
  })

  it('records a retry with the directions the server gave for the same attempt', async () => {
    passing(refusal(400, 'x', 'movement_not_matched', { step: 1, reached: 40, retry: { ...challenge(), id: 'again' } }))
    await capture(<FaceCapture nickname="neo" enroll room complete={vi.fn()} />)
    await shows('We saw 40% of the turn.')
    expect(sent('POST', '/face/start')[0].body).toEqual({ nickname: 'neo', enroll: true, consent: true, room: true })
    routes['POST /face/finish'] = refusal(400, 'x', 'movement_not_matched', { step: 0 })
    await click('Try again')
    await shows('We couldn’t get a steady look straight ahead.')
    expect(sent('POST', '/face/start')).toHaveLength(1)
  })

  it.each([
    [{ id: 'x', directions: [], expires_at: later() }, 'The camera instructions are unavailable.'],
    [{ id: 'x', directions: ['left'], expires_at: '2000-01-01T00:00:00Z' }, 'The camera challenge expired.'],
  ])('refuses an unusable challenge: %#', async (body, message) => {
    routes['POST /face/start'] = body
    await capture(<FaceCapture complete={vi.fn()} />)
    await shows(message)
  })

  it('guides the face into the circle and gives up after three failed frames', async () => {
    const replies = ['none', 'many', 'small', 'busy']
    routes['POST /face/start'] = challenge
    const shown: string[] = []
    routes['POST /face/frame'] = () => {
      shown.push(document.querySelector('.face-guidance')!.textContent!)
      const face = replies.shift()
      return face ? { ...frame, face, centered: false, step: 0, progress: 0, done: false } : reply(500, { message: 'Frames are broken' })
    }
    await capture(<FaceCapture complete={vi.fn()} />)
    await until(() => page().includes('Frames are broken'), 'gave up')
    expect(shown).toEqual(expect.arrayContaining(['We couldn’t see your face.', 'Make sure nobody else is in the picture.', 'Move closer, about half an arm away.']))
  })

  it('shows the asked turn and, in developer mode, what the check measures', async () => {
    setDeveloperMode(true)
    routes['POST /face/start'] = challenge
    const slow = held()
    let frames = 0
    routes['POST /face/frame'] = () => frames++ ? slow.route() : {
      ...frame, step: 0, progress: 0.5, done: false,
      debug: { size: [640, 480], box: [1, 2, 3, 4], points: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], offsets: { left: 0.1 }, threshold: 0.2, checks: { live: 1, min_live: 0.5, moire: 1, max_moire: 2, framed: true } },
    }
    routes['POST /face/finish'] = { status: 'ready' }
    await capture(<FaceCapture complete={vi.fn(async () => undefined)} />)
    await shows('Turn your head a little to the left')
    await shows('outline yes')
    expect((sent('POST', '/face/frame')[0].body as FormData).get('debug')).toBe('true')
    await slow.release(frame)
    setDeveloperMode(false)
    expect(localStorage.length).toBe(0)
  })

  it('stops quietly when closed in the middle of a check', async () => {
    const slow = held()
    routes['POST /face/start'] = slow.route
    const complete = vi.fn()
    await capture(<FaceCapture complete={complete} />)
    await show(null)
    await slow.release(challenge())
    expect(complete).not.toHaveBeenCalled()
    expect(sent('POST', '/face/frame')).toHaveLength(0)
  })

  it.each([
    ['NotAllowedError', 'Camera access is blocked.'],
    ['NotFoundError', 'No camera was found on this device.'],
    ['NotReadableError', 'Your camera couldn’t start.'],
  ])('explains a camera that does not open (%s) and tries it again', async (name, message) => {
    const open = fakeCamera(async () => { throw Object.assign(new Error('x'), { name }) })
    await show(<FaceCapture complete={vi.fn()} />)
    await shows(message)
    await click('Try camera again')
    expect(open).toHaveBeenCalledTimes(2)
    expect(calls).toHaveLength(0)
  })

  it('says when the browser has no camera access at all', async () => {
    noCamera()
    await show(<FaceCapture complete={vi.fn()} />)
    await shows('This browser cannot open the camera')
    expect(find('Try camera again')).toBeUndefined()
  })
})

describe('camera practice', () => {
  it('walks through the prompts without sending anything and releases the camera', async () => {
    const stream = new FakeStream()
    fakeCamera(async () => stream)
    const close = vi.fn()
    await show(<FacePractice close={close} />)
    await canPlay()
    await click('Begin prompts')
    await shows('Turn your head a little to the left')
    await click('Next prompt')
    await click('Finish practice')
    await shows('Practice complete.')
    expect(stream.stopped).toBe(true)
    expect(calls).toHaveLength(0)
    await click('Done')
    expect(close).toHaveBeenCalled()
  })
})

describe('setting up Face ID', () => {
  function Intro({ start }: { start: (terminals: boolean) => void }) {
    const terminals = useTerminalChoice('a1', true)
    return <FaceIntro available practice terminals={terminals} close={() => undefined} start={() => start(terminals.on!)} tryCamera={() => undefined} />
  }

  it('waits for the earlier terminal choice, lets it be changed and starts only after consent', async () => {
    routes['GET /face/room'] = refusal(500, 'Cannot read your choice')
    const start = vi.fn()
    await show(<Intro start={start} />)
    await shows('Cannot read your choice')
    expect(find('Agree to use Face ID')).toBeUndefined()
    routes['GET /face/room'] = { enabled: false, enrolled: false, choice: 'off' }
    await click('Try again', dialog())
    const toggle = document.querySelector<HTMLElement>('[role=switch]')!
    expect(toggle.getAttribute('aria-checked')).toBe('false')
    await click(toggle)
    expect(start).not.toHaveBeenCalled()
    await click('Agree to use Face ID')
    expect(start).toHaveBeenCalledWith(true)
  })

  it('points to passkeys where Face ID is unavailable and offers practice in a demo', async () => {
    const start = vi.fn()
    await show(<FaceIntro close={() => undefined} start={start} />)
    await shows('Set up a passkey')
    await show(<FaceIntro practice close={() => undefined} start={start} />)
    await click('Start camera practice')
    expect(start).toHaveBeenCalled()
  })

  it('saves terminal recognition at once and keeps the old value when refused', async () => {
    routes['GET /face/room'] = { enabled: false, enrolled: true, choice: null }
    routes['PUT /face/room'] = { enabled: true }
    routes['DELETE /face/room'] = refusal(428, 'Confirm it is you')
    await act(async () => { await show(<ul><RoomFaceSetting account="a1" /></ul>) })
    const toggle = () => document.querySelector<HTMLElement>('[role=switch]')!
    await click(toggle())
    expect(toggle().getAttribute('aria-checked')).toBe('true')
    await click(toggle())
    await shows('Confirm it is you')
    expect(toggle().getAttribute('aria-checked')).toBe('true')
  })
})
