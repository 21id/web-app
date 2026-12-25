import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Camera, ScanFace, ShieldCheck, UserRound, LockKeyhole } from 'lucide-react'
import { api, RequestError, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { Avatar, Button, Dialog, ErrorMessage } from './ui'
import { useT } from '../i18n'
import './face.css'

const poses = {
  center: { text: 'Look straight ahead', Icon: UserRound },
  left: { text: 'Turn your head left', Icon: ArrowLeft },
  right: { text: 'Turn your head right', Icon: ArrowRight },
  up: { text: 'Tilt your head up', Icon: ArrowUp },
  down: { text: 'Tilt your head down', Icon: ArrowDown },
}
/** A matching face alone never completes sign-in: only a ready status does. Returns the second-factor challenge, or undefined when the result is final. */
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
      <p className="muted" id="face-consent-note">{t('By sliding to agree, you consent to 21ID comparing this camera capture with your enrolled face reference.')}</p>
      <FaceSlider activate={start} />
    </div> : available ? <>
      <ul className="face-benefits">
        <li><span className="tile-icon"><ScanFace size={21} aria-hidden /></span><div><strong>{t('Sign in with your face')}</strong><p>{t('Enrollment captures an encrypted face reference. Sign in again with school email or Telegram before setup or replacement.')}</p></div></li>
        <li><span className="tile-icon"><ShieldCheck size={21} aria-hidden /></span><div><strong>{t('Confirm you’re present')}</strong><p>{t('Follow a short series of head movements. This check may not stop sophisticated impersonation.')}</p></div></li>
        <li><span className="tile-icon"><LockKeyhole size={21} aria-hidden /></span><div><strong>{t('Manage Face ID anytime')}</strong><p>{t('You can remove your enrollment from your profile.')}</p></div></li>
      </ul>
      <p className="muted face-consent-note" id="face-consent-note">{t('By sliding to agree, you consent to 21ID using your biometric face data for sign-in.')}</p>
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
  const t = useT()
  const [failure, setFailure] = useState<'unsupported' | 'denied'>()
  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    if (!navigator.mediaDevices?.getUserMedia || (requiresRecording && !window.MediaRecorder)) {
      setFailure('unsupported')
      return
    }
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 24 } }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(() => { if (active) setFailure('denied') })
    return () => {
      active = false
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [requiresRecording, video])
  return failure === 'unsupported' ? t('This browser cannot open the camera for this check.')
    : failure === 'denied' ? t('Unable to open your camera. Check your camera permissions and try again.') : ''
}

const practicePoses: Pose[] = ['center', 'left', 'right', 'up']

export function FacePractice({ close }: { close: () => void }) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [ready, setReady] = useState(false)
  const [step, setStep] = useState(-1)
  const error = useFaceCamera(video, false)
  const pose = poses[practicePoses[step]]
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
      {pose && <p className="face-direction" aria-live="polite"><pose.Icon size={26} aria-hidden /><strong>{t(pose.text)}</strong><span>{step + 1} / {practicePoses.length}</span></p>}
      {complete && <p role="status">{t('Practice complete.')}</p>}
      {!error && <div className="face-preview" hidden={complete}>
        <video ref={video} className="camera-preview" autoPlay muted playsInline onCanPlay={() => setReady(true)} />
        <div className="face-guide" aria-hidden />
      </div>}
      <ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions">
        <Button onClick={close}>{complete ? t('Done') : t('Close practice')}</Button>
        {!error && !complete && <Button variant="primary" disabled={!ready} onClick={advance}>{step < 0 ? t('Begin prompts') : step === practicePoses.length - 1 ? t('Finish practice') : t('Next prompt')}</Button>}
      </div>
    </div>
  </Dialog>
}

export function FaceCapture({ nickname, enroll = false, account, consent = true, complete, cancel, reauthenticate }: {
  nickname: string; enroll?: boolean; account?: string; consent?: boolean; complete: () => Promise<void>; cancel: () => void; reauthenticate?: () => void
}) {
  const t = useT()
  const video = useRef<HTMLVideoElement>(null)
  const operation = useRef<AbortController>(null)
  const [ready, setReady] = useState(false)
  const [phase, setPhase] = useState<'idle' | 'starting' | 'recording' | 'checking'>('idle')
  const [step, setStep] = useState({ current: 0, length: 0, pose: 'center' as Pose })
  const [error, setError] = useState('')
  const [needsProof, setNeedsProof] = useState(false)
  const [second, setSecond] = useState<{ id: string; demo_code?: string }>()
  const [code, setCode] = useState('')
  const [verifying, setVerifying] = useState(false)
  const cameraError = useFaceCamera(video, true)
  useEffect(() => () => operation.current?.abort(), [])

  async function record() {
    const stream = video.current?.srcObject
    if (!(stream instanceof MediaStream) || operation.current) return
    const controller = new AbortController()
    const { signal } = controller
    operation.current = controller
    setError('')
    setPhase('starting')
    let started = false
    try {
      const challenge = await api<Challenge>('/face/start', 'POST', { nickname, enroll, consent }, account)
      started = true
      if (signal.aborted) return
      const directions: Pose[] = ['center', ...challenge.directions]
      if (directions.length < 2 || directions.some(direction => !Object.hasOwn(poses, direction))) throw new Error(t('The camera instructions are unavailable. Try again.'))
      const expires = Date.parse(challenge.expires_at)
      if (Number.isFinite(expires) && expires <= Date.now()) throw new Error(t('The camera challenge expired. Try again.'))
      const mimeType = ['video/webm;codecs=vp8', 'video/webm', 'video/mp4'].find(type => MediaRecorder.isTypeSupported(type))
      const recorder = new MediaRecorder(stream, { mimeType, videoBitsPerSecond: 700_000 })
      const chunks: Blob[] = []
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
      const recorded = new Promise<Blob>((resolve, reject) => {
        recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType }))
        recorder.onerror = () => reject(new Error(t('Unable to record video. Try again.')))
        signal.addEventListener('abort', () => { if (recorder.state !== 'inactive') recorder.stop() }, { once: true })
        recorder.start()
      })
      setPhase('recording')
      const advance = async () => {
        for (const [index, pose] of directions.entries()) {
          if (signal.aborted || recorder.state !== 'recording') break
          setStep({ current: index + 1, length: directions.length, pose })
          await new Promise(resolve => window.setTimeout(resolve, 2400))
        }
        if (recorder.state === 'recording') recorder.stop()
      }
      const [clip] = await Promise.all([recorded, advance()])
      if (signal.aborted) return
      if (!clip.size) throw new Error(t('The camera didn’t capture video. Try again.'))
      setPhase('checking')
      const data = new FormData()
      data.append('id', challenge.id)
      data.append('video', clip, clip.type.includes('mp4') ? 'face.mp4' : 'face.webm')
      const result = await api<AuthStatus>('/face/finish', 'POST', data, account)
      let challengeStep: ReturnType<typeof secondFactorChallenge>
      try { challengeStep = secondFactorChallenge(result, enroll) } catch { throw new Error(t('Face verification failed. Try again.')) }
      if (challengeStep) {
        // A matching face is not enough: the same student must enter a school-email code.
        if (video.current?.srcObject instanceof MediaStream) video.current.srcObject.getTracks().forEach(track => track.stop())
        if (!signal.aborted) setSecond(challengeStep)
        return
      }
      await waitForSignIn(challenge.id, result, signal)
      if (!signal.aborted) await complete()
    } catch (error) {
      if (!signal.aborted) {
        setError(error instanceof Error ? error.message : t('Face verification failed. Try again.'))
        setNeedsProof(enroll && (started || error instanceof RequestError && error.status === 428))
      }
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
    setError('')
    setVerifying(true)
    try {
      await submitFaceCode(second, code, controller.signal, account)
      if (!controller.signal.aborted) await complete()
    } catch (error) {
      if (!controller.signal.aborted) setError(error instanceof Error ? error.message : t('Face verification failed. Try again.'))
    } finally {
      operation.current = null
      setVerifying(false)
    }
  }

  if (second) return <form className="form face-capture" onSubmit={e => { void verifyCode(e) }}>
    <p>{t('Enter the code sent to')} <strong>{nickname}@student.21-school.ru</strong>.</p>
    {second.demo_code && <p>{t('Local demo code')} <strong>{second.demo_code}</strong></p>}
    <label>{t('Verification code')}<input value={code} onChange={e => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required maxLength={6} spellCheck={false} autoFocus /></label>
    <ErrorMessage>{error}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={cancel}>{t('Cancel')}</Button><Button variant="primary" type="submit" disabled={verifying}>{verifying ? t('Please wait…') : t('Verify code')}</Button></div>
  </form>

  const { text, Icon } = poses[step.pose]
  return <div className="form face-capture">
    {phase === 'recording' ? <p className="face-direction" aria-live="polite"><Icon size={26} aria-hidden /><strong>{t(text)}</strong><span>{step.current} / {step.length}</span></p> : <p className="muted">{phase === 'checking' ? t('Checking your video…') : t('Position your face inside the oval and follow the directions when they appear.')}</p>}
    {!cameraError && <div className="face-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline onCanPlay={() => setReady(true)} />
      <div className="face-guide" aria-hidden />
      {phase === 'recording' && <span className="face-recording">{t('Recording')}</span>}
    </div>}
    <ErrorMessage>{cameraError || error}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={cancel}>{t('Cancel')}</Button>{needsProof && reauthenticate
      ? <Button variant="primary" onClick={reauthenticate}>{t('Verify school email again')}</Button>
      : !cameraError && <Button icon={Camera} variant="primary" disabled={!ready || phase !== 'idle'} onClick={() => { void record() }}>{phase === 'starting' ? t('Starting…') : phase === 'checking' ? t('Checking…') : t('Start camera check')}</Button>}</div>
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
