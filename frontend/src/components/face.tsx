import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Camera, ScanFace, ShieldCheck, UserRound, LockKeyhole } from 'lucide-react'
import { api, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { Avatar, Button, Dialog, ErrorMessage } from './ui'
import './face.css'

const poses = {
  center: { text: 'Look straight ahead', Icon: UserRound },
  left: { text: 'Turn your head left', Icon: ArrowLeft },
  right: { text: 'Turn your head right', Icon: ArrowRight },
  up: { text: 'Tilt your head up', Icon: ArrowUp },
  down: { text: 'Tilt your head down', Icon: ArrowDown },
}
type Pose = keyof typeof poses
type Challenge = { id: string; directions: Pose[]; expires_at: string }

declare global {
  interface Window {
    bind21Slide?: (rail: HTMLElement, accept: () => void) => () => void
  }
}

function FaceSlider({ activate, practice = false }: { activate: () => void; practice?: boolean }) {
  const rail = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (rail.current) return window.bind21Slide?.(rail.current, activate)
  }, [activate])
  return <div ref={rail} className="slide face-slide" data-slide>
    <span className="slide-fill" aria-hidden />
    <span className="slide-label" aria-hidden>{practice ? 'Slide to start practice' : 'Slide to agree'}</span>
    <button className="knob face-slide-knob" type="button" onClick={activate} aria-label={practice ? 'Start camera practice' : 'Agree to use Face ID'} aria-describedby="face-consent-note">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3 21 12 7 21Z"/></svg>
    </button>
  </div>
}

export function FaceIntro({ available, practice, nickname, photo, close, start, register, tryCamera }: {
  available?: boolean; practice?: boolean; nickname?: string; photo?: string; register?: () => Promise<void>; tryCamera?: () => void; close: () => void; start: () => void
}) {
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function setup() {
    if (!register || busy) return
    setError('')
    setBusy(true)
    try { await register(); close() } catch(e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <Dialog title={register ? 'Use Face ID or device unlock?' : available ? 'Set up 21ID Face ID' : practice ? 'Face ID camera practice' : '21ID Face ID'} close={close}>
    <div className="face-illustration" aria-hidden><div className="face-orbit" /><div className="face-emblem"><Avatar url={photo} nickname={nickname ?? ''} /><ScanFace size={113} strokeWidth={1.1} /></div><span><ShieldCheck size={23} /></span></div>
    {register ? <>
      <ul className="face-benefits">
        <li><span className="tile-icon"><ScanFace size={21}/></span><div><strong>Sign in with a passkey</strong><p>Confirm with Face ID, a fingerprint or your usual screen lock.</p></div></li>
        <li><span className="tile-icon"><LockKeyhole size={21}/></span><div><strong>Keep your biometrics private</strong><p>Your device handles verification. 21ID receives a signed response.</p></div></li>
        <li><span className="tile-icon"><ShieldCheck size={21}/></span><div><strong>You stay in control</strong><p>Revoke a passkey at any time in Devices.</p></div></li>
      </ul>
      <p id="face-consent-note" className="muted">Slide to agree to register a passkey for this 21ID account.</p>
      {busy ? <p role="status">Confirm on your device…</p> : <FaceSlider activate={()=>void setup()}/>}
      <ErrorMessage>{error}</ErrorMessage>
      {practice && tryCamera && <button type="button" className="text-button" onClick={tryCamera}>Try camera practice</button>}
    </> : available ? <>
      <ul className="face-benefits">
        <li><span className="tile-icon"><ScanFace size={21} aria-hidden /></span><div><strong>Sign in with your face</strong><p>Your camera check uses the trusted photo on your School 21 account.</p></div></li>
        <li><span className="tile-icon"><ShieldCheck size={21} aria-hidden /></span><div><strong>Confirm you’re present</strong><p>Follow a short series of head movements so 21ID can check that you’re there.</p></div></li>
        <li><span className="tile-icon"><LockKeyhole size={21} aria-hidden /></span><div><strong>Manage Face ID anytime</strong><p>You can remove your enrollment from your profile.</p></div></li>
      </ul>
      <p className="muted face-consent-note" id="face-consent-note">By sliding to agree, you consent to 21ID using your biometric face data for sign-in.</p>
      <FaceSlider activate={start} />
    </> : practice ? <div className="face-intro-actions">
      <p className="muted" id="face-consent-note">Try the camera prompts in this demo. Your video stays on this device. Practice does not verify your identity or enable Face ID.</p>
      <FaceSlider activate={start} practice />
    </div> : <div className="face-intro-actions">
      <p className="muted">Face ID is unavailable. Set up a passkey in Devices to sign in with your device’s screen unlock.</p>
      <a href="/devices" className="button primary"><LockKeyhole size={17} aria-hidden />Open Devices</a>
    </div>}
    <button className="text-button" type="button" onClick={close}>{available || register ? 'Don’t use Face ID' : 'Close'}</button>
  </Dialog>
}

function useFaceCamera(video: { current: HTMLVideoElement | null }, requiresRecording: boolean) {
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    if (!navigator.mediaDevices?.getUserMedia || (requiresRecording && !window.MediaRecorder)) {
      setError('This browser cannot open the camera for this check.')
      return
    }
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 24 } }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(() => { if (active) setError('Unable to open your camera. Check your camera permissions and try again.') })
    return () => {
      active = false
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [requiresRecording, video])
  return error
}

const practicePoses: Pose[] = ['center', 'left', 'right', 'up']

export function FacePractice({ close }: { close: () => void }) {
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

  return <Dialog title="Face ID camera practice" close={close}>
    <div className="form face-capture">
      <p className="muted">Practice only. Video is never recorded or uploaded.</p>
      {pose && <p className="face-direction" aria-live="polite"><pose.Icon size={26} aria-hidden /><strong>{pose.text}</strong><span>{step + 1} / {practicePoses.length}</span></p>}
      {complete && <p role="status">Practice complete.</p>}
      {!error && <div className="face-preview" hidden={complete}>
        <video ref={video} className="camera-preview" autoPlay muted playsInline onCanPlay={() => setReady(true)} />
        <div className="face-guide" aria-hidden />
      </div>}
      <ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions">
        <Button onClick={close}>{complete ? 'Done' : 'Close practice'}</Button>
        {!error && !complete && <Button variant="primary" disabled={!ready} onClick={advance}>{step < 0 ? 'Begin prompts' : step === practicePoses.length - 1 ? 'Finish practice' : 'Next prompt'}</Button>}
      </div>
    </div>
  </Dialog>
}

export function FaceCapture({ nickname, enroll = false, account, consent = true, complete, cancel }: {
  nickname: string; enroll?: boolean; account?: string; consent?: boolean; complete: () => Promise<void>; cancel: () => void
}) {
  const video = useRef<HTMLVideoElement>(null)
  const operation = useRef<AbortController>(null)
  const [ready, setReady] = useState(false)
  const [phase, setPhase] = useState<'idle' | 'starting' | 'recording' | 'checking'>('idle')
  const [step, setStep] = useState({ current: 0, length: 0, pose: 'center' as Pose })
  const [error, setError] = useState('')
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
    try {
      const challenge = await api<Challenge>('/face/start', 'POST', { nickname, enroll, consent }, account)
      if (signal.aborted) return
      const directions: Pose[] = ['center', ...challenge.directions]
      if (directions.length < 2 || directions.some(direction => !Object.hasOwn(poses, direction))) throw new Error('The camera instructions are unavailable. Try again.')
      const expires = Date.parse(challenge.expires_at)
      if (Number.isFinite(expires) && expires <= Date.now()) throw new Error('The camera challenge expired. Try again.')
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
      if (!clip.size) throw new Error('The camera didn’t capture video. Try again.')
      setPhase('checking')
      const data = new FormData()
      data.append('id', challenge.id)
      data.append('video', clip, clip.type.includes('mp4') ? 'face.mp4' : 'face.webm')
      const result = await api<AuthStatus>('/face/finish', 'POST', data, account)
      await waitForSignIn(challenge.id, result, signal)
      if (!signal.aborted) await complete()
    } catch (error) {
      if (!signal.aborted) setError(error instanceof Error ? error.message : 'Face verification failed. Try again.')
    } finally {
      controller.abort()
      operation.current = null
      if (video.current) setPhase('idle')
    }
  }

  const { text, Icon } = poses[step.pose]
  return <div className="form face-capture">
    {phase === 'recording' ? <p className="face-direction" aria-live="polite"><Icon size={26} aria-hidden /><strong>{text}</strong><span>{step.current} / {step.length}</span></p> : <p className="muted">{phase === 'checking' ? 'Checking your video…' : 'Position your face inside the oval and follow the directions when they appear.'}</p>}
    {!cameraError && <div className="face-preview">
      <video ref={video} className="camera-preview" autoPlay muted playsInline onCanPlay={() => setReady(true)} />
      <div className="face-guide" aria-hidden />
      {phase === 'recording' && <span className="face-recording">Recording</span>}
    </div>}
    <ErrorMessage>{cameraError || error}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={cancel}>Cancel</Button>{!cameraError && <Button icon={Camera} variant="primary" disabled={!ready || phase !== 'idle'} onClick={() => { void record() }}>{phase === 'starting' ? 'Starting…' : phase === 'checking' ? 'Checking…' : 'Start camera check'}</Button>}</div>
  </div>
}
