import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Camera, ScanFace, ShieldCheck, UserRound, LockKeyhole } from 'lucide-react'
import { api, waitForSignIn } from '../api'
import type { AuthStatus } from '../api'
import { Button, Dialog, ErrorMessage } from './ui'

const poses = {
  center: { text: 'Look straight ahead', Icon: UserRound },
  left: { text: 'Turn your head left', Icon: ArrowLeft },
  right: { text: 'Turn your head right', Icon: ArrowRight },
  up: { text: 'Tilt your head up', Icon: ArrowUp },
  down: { text: 'Tilt your head down', Icon: ArrowDown },
}
type Pose = keyof typeof poses
type Challenge = { id: string; directions: Pose[]; expires_at: string }

export function FaceIntro({ available, close, start }: { available?: boolean; close: () => void; start: () => void }) {
  const [consent, setConsent] = useState(0)
  return <Dialog title="Do you want to use 21ID’s Face ID?" close={close}>
    <div className="face-illustration" aria-hidden><div className="face-orbit" /><ScanFace size={82} strokeWidth={1.1} /><span><ShieldCheck size={23} /></span></div>
    <ul className="face-benefits">
      <li><span className="tile-icon"><ScanFace size={21} aria-hidden /></span><div><strong>Sign in with your face</strong><p>Your camera check uses the trusted photo on your School 21 account. Changing your profile photo leaves that reference in place.</p></div></li>
      <li><span className="tile-icon"><ShieldCheck size={21} aria-hidden /></span><div><strong>Confirm you’re present</strong><p>Follow a short series of head movements so 21ID can check that you’re there.</p></div></li>
      <li><span className="tile-icon"><LockKeyhole size={21} aria-hidden /></span><div><strong>Manage Face ID anytime</strong><p>You can remove your enrollment from your profile.</p></div></li>
    </ul>
    <p className="muted face-consent-note" id="face-consent-note">By sliding to agree, you acknowledge the security check and consent to 21ID using your biometric face data for sign-in.</p>
    <label className="consent-slider" style={{ '--consent-progress': `${consent}%` } as React.CSSProperties}>
      <span aria-hidden>Slide to agree <ArrowRight size={17} /></span>
      <input type="range" min={0} max={100} step={5} value={consent} aria-label="Slide to agree to Face ID" aria-describedby="face-consent-note"
        onPointerDown={event => {
          const box = event.currentTarget.getBoundingClientRect()
          const thumb = box.left + 25 + (box.width - 50) * consent / 100
          if (Math.abs(event.clientX - thumb) > 30) event.preventDefault()
        }}
        onChange={event => {
          const value = event.currentTarget.valueAsNumber
          setConsent(value)
          if (value === 100 && available) start()
        }} />
    </label>
    {available === false && <p role="status" className="muted face-unavailable">Face ID is currently unavailable.</p>}
    <button className="text-button" type="button" onClick={close}>Don’t use Face ID</button>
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
  const [cameraError, setCameraError] = useState('')
  useEffect(() => {
    let active = true
    let stream: MediaStream | undefined
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setCameraError('This browser cannot capture video for Face ID.')
      return
    }
    void navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 24 } }, audio: false }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
    }).catch(() => { if (active) setCameraError('Unable to open your camera. Check your camera permissions and try again.') })
    return () => {
      active = false
      operation.current?.abort()
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [])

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
