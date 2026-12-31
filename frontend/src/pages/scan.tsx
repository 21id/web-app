import { useCallback, useEffect, useRef, useState } from 'react'
import { authorize } from './hardware'
import { Fingerprint, AppWindow, Camera, Check, CircleCheck, ImagePlus, QrCode, ScanLine, ShieldAlert, X } from 'lucide-react'
import { api, RequestError } from '../api'
import type { QrPreview } from '../api'
import { PublicQrDialog } from '../components/public-qr-dialog'
import { QrCamera, readQrImage } from '../components/qr-camera'
import { Button, ErrorMessage, Heading, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { qrToken, scanToken } from '../qr'
import './scan.css'

const invalidLink = 'This sign-in link is invalid. Get a new QR code from the other device.'

/** The device that shows the code, as the server saw it; fields are null when unknown. */
export type QrRequest = QrPreview & { device?: string | null; ip?: string | null; city?: string | null; country?: string | null }
export type ScopeInfo = { id: string; titles: Record<string, string>; sensitive?: boolean; provider?: { name: string } | null }
/** Why a code can no longer be used. */
type QrClosed = 'expired' | 'used'

export function qrClosed(error: unknown): QrClosed | undefined {
  const code = error instanceof RequestError ? error.code : undefined
  return code === 'qr_expired' ? 'expired' : code === 'qr_used' ? 'used' : undefined
}

const errorTexts: Record<string, string> = {
  qr_passkey_required: 'Approve this request with a passkey.',
}

function message(error: unknown) {
  const code = error instanceof RequestError ? error.code : undefined
  if (code && Object.hasOwn(errorTexts, code)) return errorTexts[code]
  return error instanceof Error ? error.message : 'Unable to check this sign-in request.'
}

const focus = (node: HTMLElement | null) => node?.focus()

export function QrOutcome({ outcome, passkey, reset }: { outcome: QrClosed | 'approved' | 'denied'; passkey?: boolean; reset: () => void }) {
  const t = useT()
  const [title, text] = {
    approved: ['Sign-in approved', passkey ? 'Return to the other device to continue in the portal.' : 'Return to the other device to review the permissions and continue.'],
    denied: ['Sign-in blocked', 'That device was not signed in. Never approve a code someone else sent you.'],
    expired: ['Code expired', 'Refresh the QR code on the other device and scan it again.'],
    used: ['Code already used', 'This code was answered before. If that wasn’t you, check your devices and sign out any you don’t know.'],
  }[outcome]
  return <Panel className="scan-panel" title={t(title)}>
    <p className="muted" role="status" tabIndex={-1} ref={focus}>{t(text)}</p>
    {outcome === 'used' && <a className="button secondary" href="/settings/security">{t('Open Security')}</a>}
    <Button onClick={reset}>{t('Scan another code')}</Button>
  </Panel>
}

export function QrReview({ request, nickname, catalog, pending, error, hardware, decide, passkey }: {
  request: QrRequest; nickname: string; catalog: ScopeInfo[]; pending: boolean; error: string; hardware?: boolean
  decide: (approve: boolean) => void; passkey: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const portal = request.purpose === 'portal_passkey'
  const terminal = request.purpose === 'terminal'
  const unknown = t('Unknown')
  return <Panel className="scan-panel" title={t('Approve sign-in?')}>
    <div className="scan-app"><div className="tile-icon"><AppWindow size={21} aria-hidden /></div><div><strong>{request.name}</strong><span>{request.domain}</span></div></div>
    <p className="muted">{t(portal ? 'Approving signs you in to the portal on the device showing the QR code.' : terminal ? 'Approving signs you in on the device showing the QR code.' : 'Approving signs you in on the device showing the QR code. You’ll review and grant permissions on that device.')}</p>
    <dl className="scan-device" aria-label={t('Requesting device')}>
      <div><dt>{t('Account')}</dt><dd>{nickname}</dd></div>
      <div><dt>{t('Device')}</dt><dd>{request.device || unknown}</dd></div>
      <div><dt>{t('IP address')}</dt><dd>{request.ip || unknown}</dd></div>
      <div><dt>{t('Place')}</dt><dd>{[request.city, request.country].filter(Boolean).join(', ') || unknown}</dd></div>
    </dl>
    {!portal && !terminal && <div className="scan-scopes"><h3>{t('Requested permissions')}</h3>
      {request.scopes.length ? <ul>{request.scopes.map(id => {
        const scope = catalog.find(item => item.id === id)
        return <li key={id}>{scope?.titles[locale] ?? scope?.titles.en ?? id}
          {scope?.provider && ` ${t('(through {provider})', { provider: scope.provider.name })}`}
          {scope?.sensitive && <strong> · {t('Sensitive')}</strong>}
        </li>
      })}</ul> : <p>{t('None requested.')}</p>}
    </div>}
    {request.secure ? <p className="chip secure-review"><CircleCheck size={18} aria-hidden />{t('Secure application')}</p> : <p className="scan-warning"><ShieldAlert size={20} aria-hidden />{t('Unverified application — check the website')}</p>}
    <p className="muted">{t('Approve only if this is your own screen.')}</p>
    <ErrorMessage>{error && t(error)}</ErrorMessage>
    {pending && <p className="muted" role="status">{t('Sending your decision…')}</p>}
    <div className="scan-actions scan-decision">
      <Button icon={X} variant="danger" disabled={pending} onClick={() => decide(false)}>{t('This isn’t me')}</Button>
      {hardware && !terminal && <Button icon={Fingerprint} disabled={pending} onClick={passkey}>{t('Approve with a passkey')}</Button>}
      {!portal && <Button icon={Check} variant="primary" disabled={pending} onClick={() => decide(true)}>{t('Approve sign-in')}</Button>}
      {portal && !hardware && <p>{t('Passkey sign-in is unavailable on this portal.')}</p>}
    </div>
  </Panel>
}

function Review({ token, account, nickname, reset, hardware }: { hardware?: boolean; token: string; account: string; nickname: string; reset: () => void }) {
  const t = useT()
  const [request, setRequest] = useState<QrRequest>()
  const [catalog, setCatalog] = useState<ScopeInfo[]>([])
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [outcome, setOutcome] = useState<QrClosed | 'approved' | 'denied'>()
  const [attempt, setAttempt] = useState(0)
  const submitting = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    void fetch('/auth/scopes', { cache: 'no-store', signal: controller.signal }).then(async response => {
      const data: unknown = response.ok ? await response.json() : null
      if (Array.isArray(data) && data.every(item => typeof item?.id === 'string' && item.titles)) setCatalog(data)
    }).catch(() => undefined) // Permissions stay listed by their identifiers.
    return () => controller.abort()
  }, [])

  useEffect(() => {
    let active = true
    let expiry: ReturnType<typeof setTimeout> | undefined
    setError('')
    void api<QrRequest>('/qr/preview', 'POST', { token }, account).then(value => {
      if (!active) return
      setRequest(value)
      const remaining = Date.parse(value.expires_at) - Date.now()
      expiry = setTimeout(() => setOutcome(current => current ?? 'expired'), Number.isFinite(remaining) ? Math.max(0, remaining) : 0)
    }).catch((error: unknown) => {
      if (!active) return
      const closed = qrClosed(error)
      if (closed) setOutcome(closed)
      else setError(message(error))
    })
    return () => {
      active = false
      clearTimeout(expiry)
    }
  }, [token, account, attempt])

  async function decide(approve: boolean, biometric = false) {
    if (!request || submitting.current) return
    submitting.current = true
    setPending(true)
    setError('')
    try {
      if (biometric) await authorize('login', account, undefined, token)
      else await api('/qr/decision', 'POST', { token, approve }, account)
      setOutcome(approve ? 'approved' : 'denied')
    } catch (error) {
      const closed = qrClosed(error)
      if (closed) setOutcome(closed)
      else setError(message(error))
    } finally {
      submitting.current = false
      setPending(false)
    }
  }

  if (outcome) return <QrOutcome outcome={outcome} passkey={request?.purpose === 'portal_passkey'} reset={reset} />

  if (!request) return <Panel className="scan-panel">
    <ErrorMessage>{error && t(error)}</ErrorMessage>
    {error ? <div className="scan-actions"><Button variant="primary" onClick={() => setAttempt(attempt + 1)}>{t('Try again')}</Button><Button onClick={reset}>{t('Scan another code')}</Button></div>
      : <p role="status">{t('Checking sign-in request…')}</p>}
  </Panel>

  return <QrReview request={request} nickname={nickname} catalog={catalog} pending={pending} error={error} hardware={hardware}
    decide={approve => { void decide(approve) }} passkey={() => { void decide(true, true) }} />
}

/** Telegram's own QR scanner: faster than a web camera, and it works where the webview blocks one. */
function telegramScanner() {
  const app = window.Telegram?.WebApp
  return app?.initData && app.showScanQrPopup && app.isVersionAtLeast?.('6.4') ? app : undefined
}

export function ScanPage({ account, nickname, hardware, photo, publicUrl }: { hardware?: boolean; account: string; nickname: string; photo?: string; publicUrl: string | null }) {
  const t = useT()
  const [token, setToken] = useState(() => qrToken(location.hash))
  // Opening this page on a phone means "scan now": no extra tap for the camera.
  const [camera, setCamera] = useState(() => !location.hash && !telegramScanner() && Boolean(window.matchMedia?.('(pointer: coarse)').matches))
  const [reading, setReading] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [fallback, setFallback] = useState(false)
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

  const scanInTelegram = useCallback(() => {
    const app = telegramScanner()
    if (!app) return
    setCamera(false)
    setFallback(false)
    setError('')
    try {
      app.showScanQrPopup?.({ text: t('Point at the sign-in code on the other screen') }, value => {
        // Another code keeps the scanner open.
        if (!scanToken(value, location.origin)) return false
        scan(value)
        app.closeScanQrPopup?.()
        return true
      })
    } catch {
      // Some clients offer the method and refuse the call.
      setFallback(true)
      setCamera(true)
    }
  }, [scan, t])
  const opened = useRef(false)
  useEffect(() => {
    if (opened.current || location.hash) return
    opened.current = true
    scanInTelegram()
  }, [scanInTelegram])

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
    <Heading title={t('Scan sign-in QR')} subtitle={t('Use the QR code shown on the device you want to sign in to.')} />
    {token ? <Review hardware={hardware} key={token} token={token} account={account} nickname={nickname} reset={() => {
      if (location.hash) history.replaceState(history.state, '', `${location.pathname}${location.search}`)
      setToken('')
    }} /> : <Panel className="scan-panel">
      {camera && fallback && <p className="muted" role="status">{t('Telegram’s scanner didn’t open. The in-app camera is used instead.')}</p>}
      {camera && <QrCamera onScan={scan} />}
      <div className="scan-actions">
        {telegramScanner() && <Button icon={ScanLine} variant="primary" disabled={reading} onClick={scanInTelegram}>{t('Scan QR code')}</Button>}
        <Button icon={telegramScanner() ? Camera : ScanLine} variant={camera || telegramScanner() ? 'secondary' : 'primary'} disabled={reading} onClick={() => { setCamera(!camera); setFallback(false); setError('') }}>{camera ? t('Stop camera') : telegramScanner() ? t('Use in-app camera') : t('Open camera')}</Button>
        <Button icon={ImagePlus} disabled={reading} onClick={() => upload.current?.click()}>{reading ? t('Reading image…') : t('Upload QR image')}</Button>
        <input ref={upload} type="file" accept="image/*" hidden onChange={event => {
          const file = event.currentTarget.files?.[0]
          event.currentTarget.value = ''
          if (file) void loadImage(file)
        }} />
        <Button icon={QrCode} onClick={() => { setCamera(false); setSharing(true) }}>{t('Show my QR')}</Button>
      </div>
      <form className="form scan-link" onSubmit={event => {
        event.preventDefault()
        scan(String(new FormData(event.currentTarget).get('link') ?? ''))
      }}>
        <label>{t('Or paste a sign-in link')}<input name="link" type="url" inputMode="url" autoComplete="off" autoCapitalize="none" maxLength={400} required /></label>
        <Button type="submit" disabled={reading}>{t('Open link')}</Button>
      </form>
      <ErrorMessage>{error && t(error)}</ErrorMessage>
    </Panel>}
    {sharing && <PublicQrDialog nickname={nickname} photo={photo} url={publicUrl} close={() => setSharing(false)} />}
  </>
}
