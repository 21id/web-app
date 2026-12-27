import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Camera, ScanFace, ShieldCheck, LockKeyhole } from 'lucide-react'
import { api, RequestError, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { Avatar, Button, Dialog, ErrorMessage } from './ui'
import { useT } from '../i18n'
import './face.css'

/** Screen-reader and fallback text; on screen the ring segment shows the direction. */
const poses = {
  left: 'Turn your head left',
  right: 'Turn your head right',
  up: 'Tilt your head up',
  down: 'Tilt your head down',
}
/** A matched face signs in directly. Only when the server requires a second factor does this return the email-code challenge. */
export function secondFactorChallenge(result: AuthStatus, enroll: boolean) {
  if (result.status !== 'second_factor') return undefined
  if (enroll || !result.id) throw new Error('Face verification failed. Try again.')
  return { id: result.id, demo_code: result.demo_code }
}

export async function submitFaceCode(second: { id: string }, code: string, signal: AbortSignal, account?: string) {
  const result = await api<AuthStatus>('/face/verify', 'POST', { id: second.id, code: code.trim() }, account)
  await waitForSignIn(second.id, result, signal)
}

type Pose = keyof typeof poses
type Challenge = { id: string; directions: Pose[]; expires_at: string }
export type LiveFrame = { face: 'ok' | 'none' | 'many' | 'small' | 'busy'; centered: boolean; step: number; progress: number; done: boolean; failed: boolean; debug?: FaceDebug }
type FaceDebug = { size: [number, number]; box: number[] | null; points: number[] | null; offsets: Record<string, number> | null; thresholds: Record<string, number> }

const developerKey = '21id:developer'
/** A switch for this device only: shows what the camera check measures. */
export const developerMode = () => { try { return localStorage.getItem(developerKey) === 'on' } catch { return false } }
export function setDeveloperMode(on: boolean) {
  if (on) localStorage.setItem(developerKey, 'on')
  else localStorage.removeItem(developerKey)
}

/** The detected box and landmarks over the mirrored preview, cropped like the video. */
function DebugOverlay({ debug }: { debug: FaceDebug }) {
  const [width, height] = debug.size
  const { box, points } = debug
  return <svg className="face-debug" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="xMidYMid slice" aria-hidden>
    {box && <rect x={box[0]} y={box[1]} width={box[2]} height={box[3]} />}
    {points && [0, 1, 2, 3, 4].map(i => <circle key={i} cx={points[2 * i]} cy={points[2 * i + 1]} r={width / 160} />)}
  </svg>
}

// Numbers only, in English: this is a diagnostic readout.
function DebugValues({ frame, want }: { frame: LiveFrame; want?: string }) {
  const { offsets, thresholds } = frame.debug!
  return <pre className="face-debug-values">{[
    `face ${frame.face} · centred ${frame.centered ? 'yes' : 'no'} · step ${Math.min(frame.step + 1, 4)}/4 ${want ?? '-'}`,
    ...Object.entries(thresholds).map(([d, limit]) => `${d.padEnd(5)} ${(offsets?.[d] ?? 0).toFixed(3).padStart(6)} / ${limit.toFixed(3)}`),
  ].join('\n')}</pre>
}

// Segment centres on the mirrored preview: the person's own left is the screen's left.
const segmentAngles: Record<Pose, number> = { right: 0, down: 90, left: 180, up: 270 }

function arc(angle: number) {
  const point = (degrees: number) => `${(150 + 144 * Math.cos(degrees * Math.PI / 180)).toFixed(1)} ${(150 + 144 * Math.sin(degrees * Math.PI / 180)).toFixed(1)}`
  return `M${point(angle - 36)} A144 144 0 0 1 ${point(angle + 36)}`
}

/** How full each segment is: finished turns are full, the asked one follows the head. */
export function segmentFill(directions: Pose[], step: number, progress: number): Partial<Record<Pose, number>> {
  return Object.fromEntries(directions.slice(0, step + 1).map((pose, index) => [pose, index < step ? 1 : Math.min(Math.max(progress, 0), 1)]))
}

function FaceRing({ fill = {}, want }: { fill?: Partial<Record<Pose, number>>; want?: Pose }) {
  return <div className="face-guide" aria-hidden>
    <svg className="face-ring" viewBox="0 0 300 300" data-want={want}>
      {(Object.keys(segmentAngles) as Pose[]).map(pose => {
        const value = fill[pose] ?? 0
        const d = arc(segmentAngles[pose])
        return <g key={pose} data-segment={pose} className={pose === want ? 'active' : value >= 1 ? 'done' : undefined}>
          <path className="track" d={d} />
          {/* Fills from the middle of the segment outwards. */}
          <path className="value" d={d} pathLength={1} strokeDasharray={`${value} 2`} strokeDashoffset={-(1 - value) / 2} opacity={value > 0 ? 1 : 0} />
        </g>
      })}
    </svg>
  </div>
}

const tips = {
  light: 'Face a window or lamp. Avoid bright light behind you.',
  inside: 'Keep your whole face inside the circle.',
  uncover: 'Take off masks and dark glasses.',
  closer: 'Move closer, about half an arm away.',
  alone: 'Make sure nobody else is in the picture.',
  turn: 'Turn your head towards the blue arc until it fills.',
  straight: 'Start by looking straight at the camera.',
  stay: 'Stay on this screen until every step is done.',
}

const failures: Record<string, { message: string; tips?: (keyof typeof tips)[] }> = {
  face_unavailable: { message: 'Face ID is unavailable right now.' },
  face_busy: { message: 'Face ID is busy. Wait a moment and try again.' },
  consent_required: { message: 'Please agree to the camera check first.' },
  wrong_account: { message: 'The signed-in account changed. Close this and start again.' },
  account_changed: { message: 'The signed-in account changed. Close this and start again.' },
  reauth_required: { message: 'Sign in again before setting up Face ID.' },
  rate_limited: { message: 'Too many tries. Wait a little and try again.' },
  too_many_failures: { message: 'Face ID is paused after too many failed tries. Use Telegram or school email.' },
  capture_expired: { message: 'That check timed out. Start a new one.' },
  enrollment_cancelled: { message: 'Setup was cancelled. Start again.' },
  video_invalid: { message: 'We couldn’t read the video. Try again.' },
  video_unreadable: { message: 'We couldn’t read the video. Try again.' },
  video_too_short: { message: 'The video was too short.', tips: ['stay'] },
  capture_reused: { message: 'That video was already used. Record a new one.' },
  no_face: { message: 'We couldn’t see your face.', tips: ['light', 'inside', 'uncover'] },
  multiple_faces: { message: 'We saw more than one face.', tips: ['alone'] },
  face_too_small: { message: 'Your face was too far away.', tips: ['closer', 'inside'] },
  movement_not_matched: { message: 'We couldn’t follow your head turns.', tips: ['straight', 'turn'] },
  not_verified: { message: 'We couldn’t confirm it’s you.', tips: ['light', 'straight', 'uncover'] },
  email_unavailable: { message: 'We can’t send the email code right now. Use Telegram.' },
  code_invalid: { message: 'Wrong code. Tries left: {count}.' },
  code_used: { message: 'This code was already used. Start again.' },
  account_unavailable: { message: 'This account can’t sign in with Face ID.' },
}

type FaceProblem = {
  /** English source text, translated at render time. */
  message: string
  values?: Record<string, number>
  tips: string[]
  /** Which step a head-turn check stopped at, and how far that turn got. */
  note?: { message: string; values?: Record<string, number> }
  /** A fresh set of directions for the same attempt: record again without starting over. */
  retry?: Challenge
  waitSeconds: number
  reauth: boolean
  /** Face ID cannot succeed now; only another sign-in method helps. */
  blocked: boolean
}

function movementNote(body: Record<string, unknown> | undefined): FaceProblem['note'] {
  const step = Number(body?.step)
  if (!Number.isFinite(step)) return undefined
  if (Number(body?.wrong) > 2) return { message: 'Too many turns went the other way.' }
  if (step === 0) return { message: 'We couldn’t get a steady look straight ahead.' }
  return { message: 'Step {step} of 4: we saw {percent}% of the turn.', values: { step, percent: Number(body?.reached) } }
}

export function faceProblem(error: unknown): FaceProblem {
  const request = error instanceof RequestError ? error : undefined
  const code = request?.code ?? ''
  const known = Object.hasOwn(failures, code) ? failures[code] : undefined
  const left = Number(request?.body?.attempts_left)
  const wait = Number(request?.body?.retry_after)
  return {
    message: code === 'code_invalid' && !Number.isFinite(left) ? 'Wrong code. Try again.'
      : known?.message ?? (error instanceof Error ? error.message : 'Face verification failed. Try again.'),
    values: Number.isFinite(left) ? { count: left } : undefined,
    tips: (known?.tips ?? []).map(tip => tips[tip]),
    note: code === 'movement_not_matched' ? movementNote(request?.body) : undefined,
    retry: request?.body?.retry as Challenge | undefined,
    waitSeconds: wait > 0 ? Math.ceil(wait) : 0,
    reauth: code === 'reauth_required' || request?.status === 428,
    blocked: code === 'too_many_failures' || code === 'face_unavailable' || code === 'account_unavailable' || code === 'email_unavailable',
  }
}

function FaceHelp({ problem }: { problem: FaceProblem }) {
  const t = useT()
  return <div className="notice face-help" role="alert">
    <strong>{t(problem.message, problem.values)}</strong>
    {problem.note && <p>{t(problem.note.message, problem.note.values)}</p>}
    {problem.tips.length > 0 && <ul>{problem.tips.map(tip => <li key={tip}>{t(tip)}</li>)}</ul>}
  </div>
}

type CameraProblem = 'unsupported' | 'denied' | 'missing' | 'busy'

export function cameraProblem(error: unknown): CameraProblem {
  const name = error instanceof Error ? error.name : ''
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'denied'
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'missing'
  return 'busy'
}

const cameraHelp: Record<CameraProblem, { message: string; tips: string[] }> = {
  unsupported: { message: 'This browser cannot open the camera for this check.', tips: ['Open 21ID in Chrome or Safari.'] },
  denied: { message: 'Camera access is blocked.', tips: ['Tap the lock or camera icon next to the address and allow the camera.', 'In Telegram, also allow the camera in your phone settings.'] },
  missing: { message: 'No camera was found on this device.', tips: [] },
  busy: { message: 'Your camera couldn’t start.', tips: ['Close other apps that use the camera, then try again.'] },
}

function CameraHelp({ problem, retry }: { problem: CameraProblem; retry: () => void }) {
  const t = useT()
  const { message, tips } = cameraHelp[problem]
  return <div className="notice face-help" role="alert">
    <strong>{t(message)}</strong>
    {tips.length > 0 && <ul>{tips.map(tip => <li key={tip}>{t(tip)}</li>)}</ul>}
    {problem !== 'unsupported' && <Button icon={Camera} onClick={retry}>{t('Try camera again')}</Button>}
  </div>
}

declare global {
  interface Window {
    bind21Slide?: (rail: HTMLElement, accept: () => void) => () => void
  }
}

function FaceSlider({ activate, practice = false }: { activate: () => void; practice?: boolean }) {
  const t = useT()
  const rail = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (rail.current) return window.bind21Slide?.(rail.current, activate)
  }, [activate])
  return <div ref={rail} className="slide face-slide" data-slide>
    <span className="slide-fill" aria-hidden />
    <span className="slide-label" aria-hidden>{practice ? t('Slide to start practice') : t('Slide to agree')}</span>
    <button className="knob face-slide-knob" type="button" onClick={activate} aria-label={practice ? t('Start camera practice') : t('Agree to use Face ID')} aria-describedby="face-consent-note">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3 21 12 7 21Z"/></svg>
    </button>
  </div>
}

export function FaceIntro({ available, practice, signingIn, nickname, photo, close, start, tryCamera }: {
  available?: boolean; practice?: boolean; signingIn?: boolean; nickname?: string; photo?: string; tryCamera?: () => void; close: () => void; start: () => void
}) {
  const t = useT()
  return <Dialog title={available ? signingIn ? t('Sign in with 21ID Face ID') : t('Set up 21ID Face ID') : practice ? t('Face ID camera practice') : t('21ID Face ID')} close={close}>
    <div className="face-illustration" aria-hidden><div className="face-orbit" /><div className="face-emblem"><Avatar url={photo} nickname={nickname ?? ''} /><ScanFace size={113} strokeWidth={1.1} /></div><span><ShieldCheck size={23} /></span></div>
    {available && signingIn ? <div className="face-intro-actions">
      <p className="muted" id="face-consent-note">{t('Slide to let 21ID compare this capture with your saved face data.')}</p>
      <FaceSlider activate={start} />
    </div> : available ? <>
      <ul className="face-benefits">
        <li><span className="tile-icon"><ScanFace size={21} aria-hidden /></span><div><strong>{t('Sign in with your face')}</strong><p>{t('Enrollment captures an encrypted face reference, not a video.')}</p></div></li>
        <li><span className="tile-icon"><ShieldCheck size={21} aria-hidden /></span><div><strong>{t('Confirm you’re present')}</strong><p>{t('You turn your head a few times. A good fake may still pass.')}</p></div></li>
        <li><span className="tile-icon"><LockKeyhole size={21} aria-hidden /></span><div><strong>{t('Manage Face ID anytime')}</strong><p>{t('Remove it any time. Telegram and school email always work.')}</p></div></li>
      </ul>
      <p className="muted face-consent-note" id="face-consent-note">{t('Slide to let 21ID use your face data for sign-in.')}</p>
      <FaceSlider activate={start} />
      {practice && tryCamera && <button type="button" className="text-button" onClick={tryCamera}>{t('Try camera practice')}</button>}
    </> : practice ? <div className="face-intro-actions">
      <p className="muted" id="face-consent-note">{t('Try the camera prompts in this demo. Your video stays on this device. Practice does not verify your identity or enable Face ID.')}</p>
      <FaceSlider activate={start} practice />
    </div> : <div className="face-intro-actions">
      <p className="muted">{t('Face ID is unavailable. Set up a passkey in Devices to sign in with your device’s screen unlock.')}</p>
      <a href="/devices" className="button primary"><LockKeyhole size={17} aria-hidden />{t('Open Devices')}</a>
    </div>}
    <button className="text-button" type="button" onClick={close}>{available ? t('Don’t use Face ID') : t('Close')}</button>
  </Dialog>
}

function useFaceCamera(video: { current: HTMLVideoElement | null }, requiresRecording: boolean) {
  const [problem, setProblem] = useState<CameraProblem>()
  const [ready, setReady] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    setReady(false)
    setProblem(undefined)
    if (!navigator.mediaDevices?.getUserMedia || (requiresRecording && !window.MediaRecorder)) {
      setProblem('unsupported')
      return
    }
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 24 } }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(error => { if (active) setProblem(cameraProblem(error)) })
    return () => {
      active = false
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [requiresRecording, video, attempt])
  return { problem, ready, onCanPlay: () => setReady(true), reopen: () => setAttempt(value => value + 1) }
}

const practicePoses: Pose[] = ['left', 'right', 'up', 'down']

export function FacePractice({ close }: { close: () => void }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [step, setStep] = useState(-1)
  const camera = useFaceCamera(video, false)
  const pose = step < 0 ? undefined : practicePoses[step]
  const complete = step === practicePoses.length
  function advance() {
    if (step === practicePoses.length - 1 && video.current?.srcObject instanceof MediaStream) {
      video.current.srcObject.getTracks().forEach(track => track.stop())
      video.current.srcObject = null
    }
    setStep(step + 1)
  }

  return <Dialog title={t('Face ID camera practice')} close={close}>
    <div className="form face-capture">
      <p className="muted">{t('Practice only. Video is never recorded or uploaded.')}</p>
      <p className="visually-hidden" aria-live="polite">{pose && t(poses[pose])}</p>
      {complete && <p role="status">{t('Practice complete.')}</p>}
      {camera.problem ? <CameraHelp problem={camera.problem} retry={camera.reopen} /> : <div className="face-preview" hidden={complete}>
        <video ref={video} className="camera-preview" autoPlay muted playsInline aria-label={t('Your camera preview')} onCanPlay={camera.onCanPlay} />
        <FaceRing fill={step < 0 ? {} : segmentFill(practicePoses, step, 1)} want={pose} />
      </div>}
      <div className="dialog-actions">
        <Button onClick={close}>{complete ? t('Done') : t('Close practice')}</Button>
        {!camera.problem && !complete && <Button variant="primary" disabled={!camera.ready} onClick={advance}>{step < 0 ? t('Begin prompts') : step === practicePoses.length - 1 ? t('Finish practice') : t('Next prompt')}</Button>}
      </div>
    </div>
  </Dialog>
}

const pause = (ms: number) => new Promise(resolve => window.setTimeout(resolve, ms))

async function previewFrame(video: HTMLVideoElement, canvas: HTMLCanvasElement) {
  // The same size as the clip, so that live guidance and the final check agree.
  const scale = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight))
  canvas.width = Math.round(video.videoWidth * scale)
  canvas.height = Math.round(video.videoHeight * scale)
  canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height)
  return new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.75))
}

/**
 * Asks the server how far the head turned until every step is seen. Resolves when the
 * clip can be sent. If guidance fails, falls back to timed written prompts.
 */
async function guide(challenge: Challenge, video: HTMLVideoElement, account: string | undefined, signal: AbortSignal, show: (frame: LiveFrame) => void, fallback: (step: number) => void) {
  const canvas = document.createElement('canvas')
  const deadline = Date.now() + 25_000
  let failures = 0
  while (!signal.aborted && Date.now() < deadline && failures < 3) {
    const sent = Date.now()
    const image = await previewFrame(video, canvas)
    if (image) {
      const data = new FormData()
      data.append('id', challenge.id)
      data.append('image', image, 'frame.jpg')
      if (developerMode()) data.append('debug', 'true')
      try {
        const frame = await api<LiveFrame>('/face/frame', 'POST', data, account)
        failures = 0
        if (signal.aborted) return
        show(frame)
        if (frame.done || frame.failed) return
      } catch {
        failures += 1
      }
    } else failures += 1
    await pause(Math.max(0, 200 - (Date.now() - sent)))
  }
  if (failures < 3) return
  for (const step of challenge.directions.keys()) {
    if (signal.aborted) return
    fallback(step)
    await pause(3000)
  }
}

export function FaceCapture({ nickname, enroll = false, account, consent = true, complete, cancel, reauthenticate }: {
  nickname: string; enroll?: boolean; account?: string; consent?: boolean; complete: () => Promise<void>; cancel: () => void; reauthenticate?: () => void
}) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const operation = useRef<AbortController>(null)
  const saved = useRef<Challenge>(undefined)
  const [phase, setPhase] = useState<'idle' | 'starting' | 'recording' | 'checking'>('idle')
  const [turns, setTurns] = useState<{ directions: Pose[]; frame?: LiveFrame; written?: boolean }>({ directions: [] })
  const [problem, setProblem] = useState<FaceProblem>()
  const [wait, setWait] = useState(0)
  const [second, setSecond] = useState<{ id: string; demo_code?: string }>()
  const [code, setCode] = useState('')
  const [verifying, setVerifying] = useState(false)
  const camera = useFaceCamera(video, true)
  useEffect(() => () => operation.current?.abort(), [])
  useEffect(() => {
    if (wait <= 0) return
    const timer = window.setTimeout(() => setWait(wait - 1), 1000)
    return () => window.clearTimeout(timer)
  }, [wait])

  function fail(error: unknown) {
    const next = faceProblem(error)
    saved.current = next.retry
    setProblem(next)
    setWait(next.waitSeconds)
  }

  async function record() {
    const stream = video.current?.srcObject
    if (!(stream instanceof MediaStream) || operation.current) return
    const controller = new AbortController()
    const { signal } = controller
    operation.current = controller
    setProblem(undefined)
    setPhase('starting')
    try {
      const retry = saved.current
      saved.current = undefined
      const challenge = retry && Date.parse(retry.expires_at) > Date.now() ? retry
        : await api<Challenge>('/face/start', 'POST', { nickname, enroll, consent }, account)
      if (signal.aborted) return
      const { directions } = challenge
      if (!directions.length || directions.some(direction => !Object.hasOwn(poses, direction))) throw new Error('The camera instructions are unavailable. Try again.')
      if (Date.parse(challenge.expires_at) <= Date.now()) throw new Error('The camera challenge expired. Try again.')
      setTurns({ directions })
      const mimeType = ['video/webm;codecs=vp8', 'video/webm', 'video/mp4'].find(type => MediaRecorder.isTypeSupported(type))
      const recorder = new MediaRecorder(stream, { mimeType, videoBitsPerSecond: 700_000 })
      const chunks: Blob[] = []
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
      const recorded = new Promise<Blob>((resolve, reject) => {
        recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType }))
        recorder.onerror = () => reject(new Error('Unable to record video. Try again.'))
        signal.addEventListener('abort', () => { if (recorder.state !== 'inactive') recorder.stop() }, { once: true })
        recorder.start()
      })
      setPhase('recording')
      const follow = async () => {
        await guide(challenge, video.current!, account, signal,
          frame => setTurns({ directions, frame }),
          step => setTurns({ directions, written: true, frame: { face: 'ok', centered: true, step, progress: 1, done: false, failed: false } }))
        // A moment more, so the last turn is in the clip too.
        await pause(500)
        if (recorder.state === 'recording') recorder.stop()
      }
      const [clip] = await Promise.all([recorded, follow()])
      if (signal.aborted) return
      if (!clip.size) throw new Error('The camera didn’t capture video. Try again.')
      setPhase('checking')
      const data = new FormData()
      data.append('id', challenge.id)
      data.append('video', clip, clip.type.includes('mp4') ? 'face.mp4' : 'face.webm')
      const result = await api<AuthStatus>('/face/finish', 'POST', data, account)
      const challengeStep = secondFactorChallenge(result, enroll)
      if (challengeStep) {
        // Optional server setting: the same student also enters a school-email code.
        if (video.current?.srcObject instanceof MediaStream) video.current.srcObject.getTracks().forEach(track => track.stop())
        if (!signal.aborted) setSecond(challengeStep)
        return
      }
      await waitForSignIn(challenge.id, result, signal)
      if (!signal.aborted) await complete()
    } catch (error) {
      if (!signal.aborted) fail(error)
    } finally {
      controller.abort()
      operation.current = null
      if (video.current) setPhase('idle')
    }
  }

  async function verifyCode(event: FormEvent) {
    event.preventDefault()
    if (!second || operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setProblem(undefined)
    setVerifying(true)
    try {
      await submitFaceCode(second, code, controller.signal, account)
      if (!controller.signal.aborted) await complete()
    } catch (error) {
      if (!controller.signal.aborted) setProblem(faceProblem(error))
    } finally {
      operation.current = null
      setVerifying(false)
    }
  }

  function restart() {
    setSecond(undefined)
    setProblem(undefined)
    setCode('')
    camera.reopen()
  }

  const leave = <Button onClick={cancel}>{enroll ? t('Cancel') : t('Use Telegram or email')}</Button>

  if (second) return <form className="form face-capture" onSubmit={e => { void verifyCode(e) }}>
    <p>{t('Enter the code sent to')} <strong>{nickname}@student.21-school.ru</strong>.</p>
    {second.demo_code && <p>{t('Local demo code')} <strong>{second.demo_code}</strong></p>}
    <label>{t('Verification code')}<input value={code} onChange={e => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required maxLength={6} spellCheck={false} autoFocus /></label>
    {problem && <FaceHelp problem={problem} />}
    <div className="dialog-actions">{leave}<Button onClick={restart} disabled={verifying}>{t('Start again')}</Button><Button variant="primary" type="submit" disabled={verifying}>{verifying ? t('Please wait…') : t('Verify code')}</Button></div>
  </form>

  const { directions, frame, written } = turns
  const live = phase === 'recording'
  const want = live && frame?.centered ? directions[frame.step] : undefined
  const guidance = !frame?.centered
    ? frame?.face === 'none' ? 'We couldn’t see your face.' : frame?.face === 'many' ? 'Make sure nobody else is in the picture.' : frame?.face === 'small' ? 'Move closer, about half an arm away.' : 'Look straight ahead'
    : written && want ? poses[want] : 'Slowly turn your head towards the blue arc.'
  return <div className="form face-capture">
    <p className="muted face-guidance">{live ? t(guidance) : phase === 'checking' ? t('Checking your video…') : t('Put your face in the circle, then turn your head towards each blue arc.')}</p>
    <p className="visually-hidden" aria-live="assertive" aria-atomic="true">{want && t(poses[want])}</p>
    {live && <progress className="visually-hidden" max={directions.length} value={frame?.step ?? 0} aria-label={t('Camera check progress')} />}
    {camera.problem ? <CameraHelp problem={camera.problem} retry={camera.reopen} /> : <div className="face-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline aria-label={t('Your camera preview')} onCanPlay={camera.onCanPlay} />
      {live && frame?.debug && <DebugOverlay debug={frame.debug} />}
      <FaceRing fill={phase === 'idle' || !frame ? {} : segmentFill(directions, frame.step, frame.progress)} want={want} />
      {phase === 'recording' && <span className="face-recording">{t('Recording')}</span>}
    </div>}
    {developerMode() && frame?.debug && <DebugValues frame={frame} want={directions[frame.step]} />}
    {problem && <FaceHelp problem={problem} />}
    {enroll && <p className="muted face-consent-note">{t('You can always sign in with Telegram or school email.')}</p>}
    <div className="dialog-actions">{leave}{problem?.reauth && reauthenticate
      ? <Button variant="primary" onClick={reauthenticate}>{t('Sign in again')}</Button>
      : !camera.problem && !problem?.blocked && <Button icon={Camera} variant="primary" disabled={!camera.ready || phase !== 'idle' || wait > 0} onClick={() => { void record() }}>{phase === 'starting' ? t('Starting…') : phase === 'checking' ? t('Checking…') : wait > 0 ? t('Try again in {seconds} s', { seconds: wait }) : problem ? t('Try again') : t('Start camera check')}</Button>}</div>
  </div>
}

type RoomFace = { enabled: boolean; enrolled: boolean }

/** Separate, revocable opt-in to being recognised by door cameras (only offered once Face ID is enrolled). */
export function RoomFaceSetting() {
  const t = useT()
  const [state, setState] = useState<RoomFace | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    api<RoomFace>('/face/room').then(next => { if (active) setState(next) }).catch(() => { if (active) setState(null) })
    return () => { active = false }
  }, [])
  if (!state?.enrolled) return null
  async function change(enable: boolean) {
    setBusy(true)
    setError('')
    try {
      await api('/face/room', enable ? 'PUT' : 'DELETE')
      setState({ enrolled: true, enabled: enable })
    } catch (e) {
      setError(e instanceof Error ? e.message : t('Something went wrong. Please try again.'))
    } finally {
      setBusy(false)
    }
  }
  return <div className="list-row">
    <span className="tile-icon"><Camera size={19} aria-hidden /></span>
    <div className="row-copy">
      <strong>{t('Room door camera')}</strong>
      <span>{state.enabled ? t('Door cameras can recognise you in rooms you booked. Turn your head when asked.') : t('Let door cameras recognise you in rooms you booked. Nothing is stored from the camera.')}</span>
      <ErrorMessage>{error}</ErrorMessage>
    </div>
    <Button onClick={() => change(!state.enabled)} disabled={busy}>{state.enabled ? t('Turn off') : t('Turn on')}</Button>
  </div>
}
