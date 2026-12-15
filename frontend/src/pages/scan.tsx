import { useCallback, useEffect, useRef, useState } from 'react'
import { authorize } from './hardware'
import { Fingerprint, AppWindow, Check, CircleCheck, ImagePlus, ScanLine, ShieldAlert, X } from 'lucide-react'
import { api } from '../api'
import type { QrPreview } from '../api'
import { scopes } from '../applications'
import { QrCamera, readQrImage } from '../components/qr-camera'
import { Button, ErrorMessage, Heading, Panel } from '../components/ui'
import { qrToken, scanToken } from '../qr'

const invalidLink = 'This sign-in link is invalid. Get a new QR code from the other device.'

function message(error: unknown) {
  return error instanceof Error ? error.message : 'Unable to check this sign-in request.'
}

function Review({ token, account, reset, hardware }: { hardware?:boolean; token: string; account: string; reset: () => void }) {
  const [preview, setPreview] = useState<QrPreview>()
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [expired, setExpired] = useState(false)
  const [decision, setDecision] = useState<boolean>()
  const submitting = useRef(false)

  useEffect(() => {
    let active = true
    let expiry: ReturnType<typeof setTimeout> | undefined
    void api<QrPreview>('/qr/preview', 'POST', { token }, account).then(value => {
      if (!active) return
      setPreview(value)
      const remaining = Date.parse(value.expires_at) - Date.now()
      expiry = setTimeout(() => setExpired(true), Number.isFinite(remaining) ? Math.max(0, remaining) : 0)
    }).catch((error: unknown) => { if (active) setError(message(error)) })
    return () => {
      active = false
      clearTimeout(expiry)
    }
  }, [token, account])

  async function decide(approve: boolean, biometric=false) {
    if (!preview || expired || submitting.current) return
    submitting.current = true
    setPending(true)
    setError('')
    try {
      if (biometric) await authorize('login', account, undefined, token)
      else await api('/qr/decision', 'POST', { token, approve }, account)
      setDecision(approve)
    } catch (error) {
      setError(message(error))
    } finally {
      submitting.current = false
      setPending(false)
    }
  }

  if (decision !== undefined) return <Panel className="scan-panel" title={decision ? 'Sign-in approved' : 'Sign-in denied'}>
    <p className="muted" role="status">{decision ? (preview?.purpose === 'portal_passkey' ? 'Return to the other device to continue in the portal.' : 'Return to the other device to review the permissions and continue.') : 'This request can no longer be used to sign in.'}</p>
    <Button onClick={reset}>Scan another code</Button>
  </Panel>

  if (!preview) return <Panel className="scan-panel">
    <ErrorMessage>{error}</ErrorMessage>
    {error ? <Button onClick={reset}>Scan another code</Button> : <p role="status">Checking sign-in request…</p>}
  </Panel>

  return <Panel className="scan-panel" title="Approve sign-in?">
    <div className="scan-app"><div className="tile-icon"><AppWindow size={21} aria-hidden /></div><div><strong>{preview.name}</strong><span>{preview.domain}</span></div></div>
    <p className="muted">{preview.purpose === 'portal_passkey' ? 'Approving signs you in to the portal on the device showing the QR code.' : 'Approving signs you in on the device showing the QR code. You’ll review and grant permissions on that device.'}</p>
    {preview.purpose !== 'portal_passkey' && <div className="scan-scopes"><h3>Requested permissions</h3>
      {preview.scopes.length ? <ul>{preview.scopes.map(scope => <li key={scope}>{scopes.find(([id]) => id === scope)?.[1] ?? scope}</li>)}</ul> : <p>None requested.</p>}
    </div>}
    {preview.secure ? <p className="chip secure-review"><CircleCheck size={18} aria-hidden />Secure application</p> : <p className="scan-warning"><ShieldAlert size={20} aria-hidden />This application has not been security reviewed.</p>}
    <ErrorMessage>{error || (expired ? 'This request expired. Get a new QR code from the other device.' : '')}</ErrorMessage>
    {pending && <p className="muted" role="status">Sending your decision…</p>}
    <div className="scan-actions">
      {expired ? <Button disabled={pending} onClick={reset}>Scan another code</Button> : <>
        <Button icon={X} disabled={pending} onClick={() => { void decide(false) }}>Deny</Button>
        {hardware&&<Button icon={Fingerprint} disabled={pending} onClick={()=>void decide(true,true)}>Approve with a passkey</Button>}
        {preview.purpose !== 'portal_passkey' && <Button icon={Check} variant="primary" disabled={pending} onClick={() => { void decide(true) }}>Approve sign-in</Button>}
        {preview.purpose === 'portal_passkey' && !hardware && <p>Passkey sign-in is unavailable on this portal.</p>}
      </>}
    </div>
  </Panel>
}

export function ScanPage({ account, hardware }: {hardware?:boolean; account: string }) {
  const [token, setToken] = useState(() => qrToken(location.hash))
  const [camera, setCamera] = useState(false)
  const [reading, setReading] = useState(false)
  const [error, setError] = useState(() => location.hash && !qrToken(location.hash) ? invalidLink : '')
  const upload = useRef<HTMLInputElement>(null)

  useEffect(() => {
    function openLink() {
      const found = qrToken(location.hash)
      setCamera(false)
      setToken(found)
      setError(location.hash && !found ? invalidLink : '')
    }
    window.addEventListener('hashchange', openLink)
    return () => window.removeEventListener('hashchange', openLink)
  }, [])

  const scan = useCallback((value: string) => {
    const found = scanToken(value, location.origin)
    setCamera(false)
    setError(found ? '' : 'This is not a 21ID sign-in QR code or link.')
    if (found) setToken(found)
  }, [])

  async function loadImage(file: File) {
    setCamera(false)
    setError('')
    setReading(true)
    try {
      const value = await readQrImage(file)
      if (value) scan(value)
      else setError('No QR code found. Choose an image with the full code visible.')
    } catch {
      setError('Unable to read this image. Choose another image or paste the sign-in link.')
    } finally {
      setReading(false)
    }
  }

  return <>
    <Heading title="Scan sign-in QR" subtitle="Use the QR code shown on the device you want to sign in to." />
    {token ? <Review hardware={hardware} key={token} token={token} account={account} reset={() => {
      if (location.hash) history.replaceState(history.state, '', `${location.pathname}${location.search}`)
      setToken('')
    }} /> : <Panel className="scan-panel">
      {camera && <QrCamera onScan={scan} />}
      <div className="scan-actions"><Button icon={ScanLine} variant={camera ? 'secondary' : 'primary'} disabled={reading} onClick={() => { setCamera(!camera); setError('') }}>{camera ? 'Stop camera' : 'Open camera'}</Button>
        <Button icon={ImagePlus} disabled={reading} onClick={() => upload.current?.click()}>{reading ? 'Reading image…' : 'Upload QR image'}</Button>
        <input ref={upload} type="file" accept="image/*" hidden onChange={event => {
          const file = event.currentTarget.files?.[0]
          event.currentTarget.value = ''
          if (file) void loadImage(file)
        }} />
      </div>
      <form className="form scan-link" onSubmit={event => {
        event.preventDefault()
        scan(String(new FormData(event.currentTarget).get('link') ?? ''))
      }}>
        <label>Or paste a sign-in link<input name="link" type="url" inputMode="url" autoComplete="off" autoCapitalize="none" maxLength={400} required /></label>
        <Button type="submit" disabled={reading}>Open link</Button>
      </form>
      <ErrorMessage>{error}</ErrorMessage>
    </Panel>}
  </>
}
