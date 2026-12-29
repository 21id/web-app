// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { click, find, fire, held, page, refusal, reply, routes, sent, settle, setup, show, shows, submit, type, field, until, offline } from '../../test/harness'
import { FakeStream, fakeCamera, fakeCanvas } from '../../test/media'
import { RequestError } from '../api'
import { cameraProblem, faceProblem, FaceCapture, FaceIntro, FacePractice, keyFrames, RoomFaceSetting, setDeveloperMode, useTerminalChoice } from './face'

setup()

const challenge = () => ({ id: 'ch', directions: ['left'], expires_at: new Date(Date.now() + 60_000).toISOString() })
const frame = { face: 'ok' as const, centered: true, step: 1, progress: 1, done: true, failed: false }
const canPlay = () => fire(document.querySelector('video')!, new Event('canplay'))
async function capture(element: React.ReactNode) {
  fakeCamera()
  fakeCanvas()
  await show(element)
  await canPlay()
}
const passing = (finish: object = { status: 'ready' }) => {
  routes['POST /face/start'] = challenge
  routes['POST /face/frame'] = frame
  routes['POST /face/finish'] = finish
}

describe('problems in words', () => {
  it('copes with a wrong code without a count and with something that is not an error', () => {
    expect(faceProblem(new RequestError(400, 'no', 'code_invalid')).message).toBe('Wrong code. Try again.')
    expect(faceProblem('boom').message).toBe('Face verification failed. Try again.')
    expect(faceProblem(new RequestError(400, 'x', 'movement_not_matched', {})).note).toBeUndefined()
    expect(cameraProblem('boom')).toBe('busy')
  })

  it('submits the last photos when nobody was ever centred or seen', () => {
    const shot = (image: number) => ({ image, frame: { ...frame, face: 'none' as const, centered: false, done: false, step: 0 } })
    expect(keyFrames([1, 2, 3, 4, 5, 6, 7, 8].map(shot))).toEqual([3, 4, 5, 6, 7, 8])
  })
})

describe('the camera check under strain', () => {
  it('says when no photo could be taken', async () => {
    passing()
    fakeCamera()
    fakeCanvas()
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(null))
    let now = Date.now()
    vi.spyOn(Date, 'now').mockImplementation(() => now += 6000)
    await show(<FaceCapture complete={vi.fn()} />)
    await canPlay()
    await shows('The camera didn’t take photos.')
    expect(sent('POST', '/face/finish')).toHaveLength(0)
  })

  it('releases a camera that opens after the dialog was closed', async () => {
    let grant!: (stream: FakeStream) => void
    fakeCamera(() => new Promise(resolve => { grant = resolve }))
    await show(<FacePractice close={vi.fn()} />)
    await show(null)
    const stream = new FakeStream()
    grant(stream)
    await settle()
    expect(stream.stopped).toBe(true)
  })

  it('forgets a refusal that arrives after the dialog was closed', async () => {
    let refuse!: () => void
    fakeCamera(() => new Promise((_, reject) => { refuse = () => reject(new Error('late')) }))
    await show(<FacePractice close={vi.fn()} />)
    await show(null)
    refuse()
    await settle()
    expect(page()).toBe('')
  })

  it.each([['finish'], ['frame']] as const)('does not report a %s answer that arrives after closing', async step => {
    passing()
    const slow = held(step === 'frame' ? frame : { status: 'ready' })
    routes[`POST /face/${step}`] = slow.route
    const complete = vi.fn()
    await capture(<FaceCapture complete={complete} />)
    await until(() => sent('POST', `/face/${step}`).length, step)
    await show(null)
    await slow.release()
    await settle(250)
    expect(complete).not.toHaveBeenCalled()
  })

  it.each([
    [{ status: 'confirm', id: 'f1', nickname: 'neo' }, 'Yes, sign in', '/face/confirm'],
    [{ status: 'second_factor', id: 's1' }, 'Verify code', '/face/verify'],
  ])('says why the last step failed: %#', async (finish, action, path) => {
    passing(finish)
    routes[`POST ${path}`] = offline()
    const complete = vi.fn()
    await capture(<FaceCapture nickname="neo" complete={complete} cancel={vi.fn()} />)
    await until(() => [...document.querySelectorAll('button')].some(node => node.textContent === action), action)
    if (path === '/face/verify') {
      await type(field('Verification code'), '123456')
      await submit(field('Verification code'))
    } else await click(action)
    await shows('Failed to fetch')
    expect(complete).not.toHaveBeenCalled()
  })

  it.each([
    ['confirm', '/face/confirm'], ['verify', '/face/verify'],
  ])('drops a late %s answer after closing', async (kind, path) => {
    passing(kind === 'confirm' ? { status: 'confirm', id: 'f1', nickname: 'neo' } : { status: 'second_factor', id: 's1' })
    let fail!: () => void
    routes[`POST ${path}`] = () => new Promise(resolve => { fail = () => resolve(reply(500, { message: 'late' })) })
    const complete = vi.fn()
    await capture(<FaceCapture nickname="neo" complete={complete} />)
    await shows(kind === 'confirm' ? 'Is this you?' : 'Enter the code sent to')
    if (kind === 'confirm') await click('Yes, sign in')
    else {
      await type(field('Verification code'), '123456')
      await submit(field('Verification code'))
    }
    await show(null)
    fail()
    await settle()
    expect(complete).not.toHaveBeenCalled()
  })

  it('shows the developer readout without offsets or checks', async () => {
    setDeveloperMode(true)
    routes['POST /face/start'] = challenge
    let frames = 0
    const slow = held()
    routes['POST /face/frame'] = () => frames++ ? slow.route() : { ...frame, face: 'none', centered: false, done: false, step: 0, debug: { size: [640, 480], threshold: 0.2 } }
    await capture(<FaceCapture complete={vi.fn()} />)
    await shows('face none · centred no · turn left · photos 1')
    await show(null)
    setDeveloperMode(false)
    await slow.release(frame)
  })

  it('turns the slider of the shell into the consent button', async () => {
    const release = vi.fn()
    let accept!: () => void
    window.bind21Slide = (_, done) => { accept = done; return release }
    const start = vi.fn()
    await show(<FaceIntro practice close={vi.fn()} start={start} />)
    accept()
    expect(start).toHaveBeenCalled()
    await show(null)
    expect(release).toHaveBeenCalled()
    delete window.bind21Slide
  })

  it('offers practice beside a real setup whose earlier choice is still loading', async () => {
    const slow = held({ enabled: false, enrolled: false, choice: null })
    routes['GET /face/room'] = slow.route
    const tryCamera = vi.fn()
    function Intro() {
      return <FaceIntro available practice nickname="neo" terminals={useTerminalChoice('a1', true)} close={vi.fn()} start={vi.fn()} tryCamera={tryCamera} />
    }
    await show(<Intro />)
    expect(page()).toContain('Loading…')
    await click('Try camera practice')
    expect(tryCamera).toHaveBeenCalled()
    await show(null)
    await slow.release()
  })

  it('says why terminal recognition cannot be read, and ignores a late answer', async () => {
    routes['GET /face/room'] = refusal(500, 'Cannot read')
    await show(<ul><RoomFaceSetting account="a1" /></ul>)
    await shows('Cannot read')
    expect(find('Try again')).toBeUndefined()
    await show(null)
    const slow = held()
    routes['GET /face/room'] = slow.route
    await show(<ul><RoomFaceSetting account="a2" /></ul>)
    await show(null)
    await slow.release({ enabled: true, enrolled: true, choice: 'on' })
    expect(page()).toBe('')
  })
})
