import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Camera, ScanFace, ShieldCheck, LockKeyhole } from 'lucide-react'
import { api, RequestError, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { Avatar, Button, Dialog, ErrorMessage, Row, Switch } from './ui'
import { useT } from '../i18n'
import './face.css'

/** Screen-reader and fallback text; on screen the ring segment shows the direction. */
const poses = {
  left: 'Turn your head a little to the left',
  right: 'Turn your head a little to the right',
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
type FaceDebug = {
  size: [number, number]; box: number[] | null; points: number[] | null; offsets: Record<string, number> | null; threshold: number
  checks: { live: number; min_live: number; moire: number; max_moire: number; framed: boolean } | null
}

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
function DebugValues({ frame, want, sent }: { frame: LiveFrame; want?: string; sent: number }) {
  const { offsets, threshold, checks } = frame.debug!
  return <pre className="face-debug-values">{[
    `face ${frame.face} · centred ${frame.centered ? 'yes' : 'no'} · turn ${want ?? '-'} · photos ${sent}`,
    ...Object.entries(offsets ?? {}).map(([d, value]) => `${d.padEnd(5)} ${value.toFixed(3).padStart(6)} / ${threshold.toFixed(3)}`),
    ...checks ? [
      `live ${checks.live.toFixed(1)} (needs ${checks.min_live.toFixed(1)}) · screen grid ${checks.moire} (max ${checks.max_moire}) · outline ${checks.framed ? 'yes' : 'no'}`,
    ] : [],
  ].join('\n')}</pre>
}

// Segment centres on the mirrored preview: the person's own left is the screen's left.
const segmentAngles: Record<Pose, number> = { right: 0, left: 180 }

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
  real: 'Use your own face, not a photo or a screen.',
  closer: 'Move closer, about half an arm away.',
  alone: 'Make sure nobody else is in the picture.',
  turn: 'Turn your head a little towards the blue arc.',
  straight: 'Start by looking straight at the camera.',
}

const failures: Record<string, { message: string; tips?: (keyof typeof tips)[] }> = {
  face_unavailable: { message: 'Face ID is unavailable right now.' },
  face_busy: { message: 'Face ID is busy. Wait a moment and try again.' },
  consent_required: { message: 'Please agree to the camera check first.' },
  wrong_account: { message: 'The signed-in account changed. Close this and start again.' },
  account_changed: { message: 'The signed-in account changed. Close this and start again.' },
  reauth_required: { message: 'Nothing was changed. To do this, confirm it’s you.' },
  rate_limited: { message: 'Too many tries. Wait a little and try again.' },
  too_many_failures: { message: 'Face ID is paused after too many failed tries. Use Telegram or school email.' },
  capture_expired: { message: 'That check timed out. Start a new one.' },
  enrollment_cancelled: { message: 'Setup was cancelled. Start again.' },
  capture_invalid: { message: 'We couldn’t read the photos. Try again.' },
  capture_reused: { message: 'Those photos were already used. Try again.' },
  not_live: { message: 'We couldn’t confirm a live person.', tips: ['real', 'light'] },
  not_recognised: { message: 'We couldn’t sign you in by face. Use your nickname.' },
  no_face: { message: 'We couldn’t see your face.', tips: ['light', 'inside', 'uncover'] },
  multiple_faces: { message: 'We saw more than one face.', tips: ['alone'] },
  face_too_small: { message: 'Your face was too far away.', tips: ['closer', 'inside'] },
  movement_not_matched: { message: 'We couldn’t follow your head turn.', tips: ['straight', 'turn'] },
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
  /** Face ID cannot succeed now; only another sign-in method helps. */
  blocked: boolean
}

function movementNote(body: Record<string, unknown> | undefined): FaceProblem['note'] {
  const step = Number(body?.step)
  if (!Number.isFinite(step)) return undefined
  if (step === 0) return { message: 'We couldn’t get a steady look straight ahead.' }
  return { message: 'We saw {percent}% of the turn.', values: { percent: Number(body?.reached) } }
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

export type RoomFace = { enabled: boolean; enrolled: boolean; choice: 'on' | 'off' | null }

/** Whether terminals may recognise the student once Face ID is set up: on, unless they turned it off before. */
export function useTerminalChoice(account: string, wanted: boolean) {
  const [on, setOn] = useState<boolean>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!wanted) return
    let active = true
    setError('')
    void api<RoomFace>('/face/room', 'GET', undefined, account)
      .then(row => { if (active) setOn(row.choice !== 'off') })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account, wanted, attempt])
  return { on, change: setOn, error, retry: () => setAttempt(value => value + 1) }
}

/** The one-time consent before setup. Signing in goes straight to the camera. */
export function FaceIntro({ available, practice, nickname, photo, terminals, close, start, tryCamera }: {
  available?: boolean; practice?: boolean; nickname?: string; photo?: string; tryCamera?: () => void; close: () => void; start: () => void
  /** Needed for a real setup; `on` is undefined until the earlier choice is known. */
  terminals?: ReturnType<typeof useTerminalChoice>
}) {
  const t = useT()
  return <Dialog title={available ? t('Set up 21ID Face ID') : practice ? t('Face ID camera practice') : t('21ID Face ID')} close={close}>
    <div className="face-illustration" aria-hidden><div className="face-orbit" /><div className="face-emblem"><Avatar url={photo} nickname={nickname ?? ''} /><ScanFace size={113} strokeWidth={1.1} /></div><span><ShieldCheck size={23} /></span></div>
    {available ? <>
      <ul className="face-benefits">
        <li><span className="tile-icon"><ScanFace size={21} aria-hidden /></span><div><strong>{t('Sign in with your face')}</strong><p>{t('We keep an encrypted face reference, not photos.')}</p></div></li>
        <li><span className="tile-icon"><ShieldCheck size={21} aria-hidden /></span><div><strong>{t('Confirm you’re present')}</strong><p>{t('A photo check and a small head turn. A good fake may still pass.')}</p></div></li>
        <li><span className="tile-icon"><LockKeyhole size={21} aria-hidden /></span><div><strong>{t('Manage Face ID anytime')}</strong><p>{t('Remove it any time. Telegram and school email always work.')}</p></div></li>
      </ul>
      {terminals?.on === undefined ? terminals?.error ? <><ErrorMessage>{terminals.error}</ErrorMessage><Button onClick={terminals.retry}>{t('Try again')}</Button></> : <p role="status" className="muted">{t('Loading…')}</p> : <>
        <div className="face-terminals"><span className="tile-icon"><Camera size={21} aria-hidden /></span>
          <div><strong>{t('Recognition at terminals')}</strong><p>{t('Terminals and door cameras can recognise you. On by default. You can turn it off here or later in Security.')}</p></div>
          <Switch label={t('Recognition at terminals')} on={terminals.on} change={terminals.change} /></div>
        <p className="muted face-consent-note" id="face-consent-note">{t('Slide to let 21ID use your face data for sign-in, also without typing your nickname.')}</p>
        <FaceSlider activate={start} />
      </>}
      {practice && tryCamera && <button type="button" className="text-button" onClick={tryCamera}>{t('Try camera practice')}</button>}
    </> : practice ? <div className="face-intro-actions">
      <p className="muted" id="face-consent-note">{t('Try the camera prompts in this demo. Your video stays on this device. Practice does not verify your identity or enable Face ID.')}</p>
      <FaceSlider activate={start} practice />
    </div> : <div className="face-intro-actions">
      <p className="muted">{t('Face ID is unavailable. Set up a passkey to sign in with your device’s screen unlock.')}</p>
      <a href="/settings/security" className="button primary"><LockKeyhole size={17} aria-hidden />{t('Open Security')}</a>
    </div>}
    <button className="text-button" type="button" onClick={close}>{available ? t('Don’t use Face ID') : t('Close')}</button>
  </Dialog>
}

function useFaceCamera(video: { current: HTMLVideoElement | null }) {
  const [problem, setProblem] = useState<CameraProblem>()
  const [ready, setReady] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    setReady(false)
    setProblem(undefined)
    if (!navigator.mediaDevices?.getUserMedia) {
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
  }, [video, attempt])
  return { problem, ready, onCanPlay: () => setReady(true), reopen: () => setAttempt(value => value + 1) }
}

const practicePoses: Pose[] = ['left', 'right']

export function FacePractice({ close }: { close: () => void }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [step, setStep] = useState(-1)
  const camera = useFaceCamera(video)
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
  const scale = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight))
  canvas.width = Math.round(video.videoWidth * scale)
  canvas.height = Math.round(video.videoHeight * scale)
  canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height)
  return new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.85))
}

/** The photos to submit: the straight-ahead ones and the last of each turn, in order. */
export function keyFrames<T>(shots: { image: T; frame: LiveFrame }[]): T[] {
  const keep = new Set<number>()
  const last = (end: number, count: number) => { for (let i = Math.max(0, end - count + 1); i <= end; i += 1) keep.add(i) }
  const centred = shots.findIndex(shot => shot.frame.centered)
  if (centred >= 0) last(centred, 4)
  shots.forEach((shot, index) => { if (index && shot.frame.step > shots[index - 1].frame.step) last(index, 3) })
  // A check that never got there is still submitted, so the server can say why.
  if (centred < 0 || !shots[shots.length - 1].frame.done) last(shots.length - 1, 6)
  const kept = shots.filter((_, index) => keep.has(index))
  // Every submitted photo needs exactly one face; a check without any is still sent so the server can say why.
  const good = kept.filter(shot => shot.frame.face === 'ok')
  return (good.length ? good : kept).slice(-16).map(shot => shot.image)
}

/** Sends photos for live guidance until every turn is seen; returns the ones to submit. */
async function guide(challenge: Challenge, video: HTMLVideoElement, account: string | undefined, signal: AbortSignal, show: (frame: LiveFrame, sent: number) => void) {
  const canvas = document.createElement('canvas')
  const deadline = Date.now() + 20_000
  const shots: { image: Blob; frame: LiveFrame }[] = []
  let failures = 0
  while (!signal.aborted && Date.now() < deadline) {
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
        if (frame.face !== 'busy') shots.push({ image, frame })
        show(frame, shots.length)
        if (frame.done || frame.failed) break
      } catch (error) {
        failures += 1
        if (failures === 3) throw error
      }
    }
    await pause(Math.max(0, 200 - (Date.now() - sent)))
  }
  return shots.length ? keyFrames(shots) : []
}

type Found = { id: string; nickname: string }

/** The check starts by itself as soon as the camera does; a button appears only to try again. */
export function FaceCapture({ nickname, enroll = false, room, account, complete, cancel, typeNickname }: {
  /** Left out on sign-in: the face is searched for and the student confirms who they are. */
  nickname?: string; enroll?: boolean; account?: string; complete: () => Promise<void>; cancel?: () => void
  /** First setup only: the student's choice about terminals and door cameras. */
  room?: boolean
  typeNickname?: () => void
}) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const operation = useRef<AbortController>(null)
  const saved = useRef<Challenge>(undefined)
  // "canplay" also fires after a stall, which must not spend another try.
  const started = useRef(false)
  const [phase, setPhase] = useState<'idle' | 'starting' | 'looking' | 'checking'>('idle')
  const [turns, setTurns] = useState<{ directions: Pose[]; frame?: LiveFrame; sent: number }>({ directions: [], sent: 0 })
  const [found, setFound] = useState<Found>()
  const [problem, setProblem] = useState<FaceProblem>()
  const [wait, setWait] = useState(0)
  const [second, setSecond] = useState<{ id: string; demo_code?: string }>()
  const [code, setCode] = useState('')
  const [verifying, setVerifying] = useState(false)
  const camera = useFaceCamera(video)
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
        : await api<Challenge>('/face/start', 'POST', { nickname, enroll, consent: true, room }, account)
      if (signal.aborted) return
      const { directions } = challenge
      if (!directions.length || directions.some(direction => !Object.hasOwn(poses, direction))) throw new Error('The camera instructions are unavailable. Try again.')
      if (Date.parse(challenge.expires_at) <= Date.now()) throw new Error('The camera challenge expired. Try again.')
      setTurns({ directions, sent: 0 })
      setPhase('looking')
      const photos = await guide(challenge, video.current!, account, signal,
        (frame, sent) => setTurns({ directions, frame, sent }))
      if (signal.aborted) return
      if (!photos.length) throw new Error('The camera didn’t take photos. Try again.')
      setPhase('checking')
      const data = new FormData()
      data.append('id', challenge.id)
      photos.forEach((photo, index) => data.append('frames', photo, `${index}.jpg`))
      const result = await api<AuthStatus & { nickname?: string }>('/face/finish', 'POST', data, account)
      if (result.status === 'confirm') {
        stopCamera()
        if (!signal.aborted) setFound({ id: result.id!, nickname: result.nickname! })
        return
      }
      await proceed(result, challenge.id, signal)
    } catch (error) {
      if (!signal.aborted) fail(error)
    } finally {
      controller.abort()
      operation.current = null
      if (video.current) setPhase('idle')
    }
  }

  function stopCamera() {
    if (video.current?.srcObject instanceof MediaStream) video.current.srcObject.getTracks().forEach(track => track.stop())
  }

  async function proceed(result: AuthStatus, id: string, signal: AbortSignal) {
      const challengeStep = secondFactorChallenge(result, enroll)
      if (challengeStep) {
        // Optional server setting: the same student also enters a school-email code.
        stopCamera()
        if (!signal.aborted) setSecond(challengeStep)
        return
      }
      await waitForSignIn(id, result, signal)
      if (!signal.aborted) await complete()
  }

  async function answer(accept: boolean) {
    if (!found || operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setProblem(undefined)
    setVerifying(true)
    try {
      const result = await api<AuthStatus>('/face/confirm', 'POST', { id: found.id, accept }, account)
      if (!accept) typeNickname?.()
      else await proceed(result, found.id, controller.signal)
    } catch (error) {
      if (!controller.signal.aborted) setProblem(faceProblem(error))
    } finally {
      operation.current = null
      setVerifying(false)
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

  function reopenCamera() {
    started.current = false
    camera.reopen()
  }

  function cameraReady() {
    camera.onCanPlay()
    if (started.current) return
    started.current = true
    void record()
  }

  function restart() {
    setSecond(undefined)
    setFound(undefined)
    setProblem(undefined)
    setCode('')
    reopenCamera()
  }

  const who = found?.nickname ?? nickname ?? ''
  if (found && !second) return <div className="form face-capture face-confirm">
    <Avatar nickname={found.nickname} />
    <h2>{t('Is this you?')}</h2>
    <p><strong>{found.nickname}</strong></p>
    {problem && <FaceHelp problem={problem} />}
    <div className="dialog-actions">
      <Button onClick={() => { void answer(false) }} disabled={verifying}>{t('No, it’s not me')}</Button>
      <Button variant="primary" onClick={() => { void answer(true) }} disabled={verifying}>{verifying ? t('Please wait…') : t('Yes, sign in')}</Button>
    </div>
  </div>

  if (second) return <form className="form face-capture" onSubmit={e => { void verifyCode(e) }}>
    <p>{t('Enter the code sent to')} <strong>{who}@student.21-school.ru</strong>.</p>
    {second.demo_code && <p>{t('Local demo code')} <strong>{second.demo_code}</strong></p>}
    <label>{t('Verification code')}<input value={code} onChange={e => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required maxLength={6} spellCheck={false} autoFocus /></label>
    {problem && <FaceHelp problem={problem} />}
    <div className="dialog-actions"><Button onClick={restart} disabled={verifying}>{t('Start again')}</Button><Button variant="primary" type="submit" disabled={verifying}>{verifying ? t('Please wait…') : t('Verify code')}</Button></div>
  </form>

  const { directions, frame, sent } = turns
  const live = phase === 'looking'
  const want = live && frame?.centered ? directions[frame.step] : undefined
  const guidance = !frame?.centered
    ? frame?.face === 'none' ? 'We couldn’t see your face.' : frame?.face === 'many' ? 'Make sure nobody else is in the picture.' : frame?.face === 'small' ? 'Move closer, about half an arm away.' : 'Look straight ahead'
    : want ? poses[want] : 'Look straight ahead'
  return <div className="form face-capture">
    <p className="muted face-guidance" hidden={Boolean(camera.problem)}>{live ? t(guidance) : !camera.ready ? t('Allow the camera if your browser asks.') : phase === 'checking' ? t('Checking your photos…') : enroll ? t('Put your face in the circle, then turn your head a little to each side.') : t('Put your face in the circle, then turn your head a little.')}</p>
    <p className="visually-hidden" aria-live="assertive" aria-atomic="true">{want && t(poses[want])}</p>
    {live && <progress className="visually-hidden" max={directions.length} value={frame?.step ?? 0} aria-label={t('Camera check progress')} />}
    {camera.problem ? <CameraHelp problem={camera.problem} retry={reopenCamera} /> : <div className="face-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline aria-label={t('Your camera preview')} onCanPlay={cameraReady} />
      {live && frame?.debug && <DebugOverlay debug={frame.debug} />}
      <FaceRing fill={phase === 'idle' || !frame ? {} : segmentFill(directions, frame.step, frame.progress)} want={want} />
      {live && <span className="face-recording">{t('Taking photos')}</span>}
    </div>}
    {developerMode() && frame?.debug && <DebugValues frame={frame} want={directions[frame.step]} sent={sent} />}
    {problem && <FaceHelp problem={problem} />}
    {(enroll || (!problem && !camera.problem)) && <p className="muted face-consent-note">{enroll ? t('You can always sign in with Telegram or school email.') : t('21ID compares your photos with saved face data and doesn’t keep them.')}</p>}
    <div className="dialog-actions">
      {cancel && <Button onClick={cancel}>{t('Cancel')}</Button>}
      {problem && !camera.problem && !problem.blocked && <Button icon={Camera} variant="primary" disabled={!camera.ready || wait > 0} onClick={() => { void record() }}>{wait > 0 ? t('Try again in {seconds} s', { seconds: wait }) : t('Try again')}</Button>}
    </div>
    {typeNickname && <button type="button" className="text-button" onClick={typeNickname}>{nickname ? t('Use another nickname') : t('Use my nickname instead')}</button>}
  </div>
}

/** Whether terminals and door cameras recognise the student; saved at once. */
export function RoomFaceSetting({ account }: { account: string }) {
  const t = useT()
  const [enabled, setEnabled] = useState<boolean>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    void api<RoomFace>('/face/room', 'GET', undefined, account)
      .then(row => { if (active) setEnabled(row.enabled) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account])
  async function change(on: boolean) {
    setBusy(true)
    setError('')
    try {
      setEnabled((await api<{ enabled: boolean }>('/face/room', on ? 'PUT' : 'DELETE', undefined, account)).enabled)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return <>
    <Row icon={Camera} title={t('Recognition at terminals')}
      detail={enabled ? t('Terminals and door cameras can recognise you. Turn your head when asked.') : t('Terminals and door cameras do not recognise you.')}>
      <Switch label={t('Recognition at terminals')} on={enabled ?? false} disabled={enabled === undefined || busy} change={on => { void change(on) }} />
    </Row>
    {error && <li><ErrorMessage>{error}</ErrorMessage></li>}
  </>
}
