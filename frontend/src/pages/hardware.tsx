import { useEffect, useState } from 'react'
import { Fingerprint, IdCard, Trash2 } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { useT } from '../i18n'
import { api, RequestError } from '../api'
import { RecentSignIn } from '../components/recent-sign-in'
import { Button, Dialog, ErrorMessage, Panel, Row } from '../components/ui'

type Keys = {
  devices: { id: string; label: string; created_at: string; revoked_at?: string }[]
  history: { event: string; at: string }[]
}
type Options = {
  ceremony: string
  publicKey: PublicKeyCredentialCreationOptionsJSON & PublicKeyCredentialRequestOptionsJSON
}

export async function authorize(kind: 'register' | 'login', account?: string, label?: string, scan?: string) {
  if (
    !window.PublicKeyCredential?.parseRequestOptionsFromJSON ||
    !window.PublicKeyCredential?.parseCreationOptionsFromJSON
  )
    throw new Error('Open 21ID in a browser that supports passkeys.')
  const options = await api<Options>(
    scan ? '/hardware/approve-qr/begin' : '/hardware/' + kind + '/options',
    'POST',
    { scan },
    account,
  )
  const credential =
    kind === 'register'
      ? await navigator.credentials.create({
          publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(options.publicKey),
        })
      : await navigator.credentials.get({
          publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(options.publicKey),
        })
  if (!(credential instanceof PublicKeyCredential)) throw new Error('Verification cancelled.')
  await api(
    scan ? '/hardware/approve-qr/finish' : '/hardware/' + kind + '/verify',
    'POST',
    { scan, ceremony: options.ceremony, credential: credential.toJSON(), label },
    account,
  )
}

export function HardwareLogin({ complete, cards = true }: { complete: () => Promise<void>; cards?: boolean }) {
  const t = useT()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [code, setCode] = useState('')
  const [phone, setPhone] = useState<{ scan: string; poll: string }>()
  useEffect(() => {
    if (!code) return
    const controller = new AbortController()
    async function poll() {
      while (!controller.signal.aborted) {
        await new Promise((resolve) => setTimeout(resolve, 1800))
        if (controller.signal.aborted) return
        const response = await api<{ status: string }>('/hardware/card/poll', 'POST', { ceremony: code })
        if (controller.signal.aborted) return
        if (response.status === 'approved') {
          await complete()
          return
        }
        if (response.status !== 'pending') throw new Error('Reader request expired.')
      }
    }
    void poll().catch((e) => {
      setError(e.message)
      setCode('')
    })
    return () => controller.abort()
  }, [code, complete])
  useEffect(() => {
    if (!phone) return
    let active = true
    async function pollPhone() {
      while (active) {
        await new Promise((resolve) => setTimeout(resolve, 1800))
        if (!active) return
        const result = await api<{ status: string }>('/hardware/phone/poll', 'POST', { poll: phone!.poll })
        if (!active) return
        if (result.status === 'approved') { await complete(); return }
        if (result.status !== 'pending') throw new Error('Phone sign-in expired or was denied.')
      }
    }
    void pollPhone().catch((e) => { if (active) { setError(e.message); setPhone(undefined) } })
    return () => { active = false }
  }, [phone, complete])
  async function startPhone() {
    setError('')
    setBusy(true)
    try { setPhone(await api<{ scan: string; poll: string }>('/hardware/phone/start', 'POST', {})) }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function start(card: boolean) {
    setError('')
    setBusy(true)
    try {
      if (card) setCode((await api<{ ceremony: string }>('/hardware/card/options', 'POST', {})).ceremony)
      else {
        await authorize('login')
        await complete()
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button icon={Fingerprint} disabled={busy} onClick={() => void start(false)}>
        {t('Sign in with a passkey')}
      </Button>
      <Button icon={Fingerprint} disabled={busy} onClick={() => void startPhone()}>
        {t('Sign in with a passkey on your phone')}
      </Button>
      {cards && <Button icon={IdCard} disabled={busy} onClick={() => void start(true)}>
        {t('Sign in with a 21ID card')}
      </Button>}
      <ErrorMessage>{error && t(error)}</ErrorMessage>
      {phone && <Dialog title={t('Use your phone passkey')} close={() => setPhone(undefined)}>
        <p>{t('Scan with your phone, sign in to the portal there, and approve with your passkey. Only approve a request you started.')}</p>
        <QRCodeSVG size={220} marginSize={4} value={`${location.origin}/scan#${phone.scan}`} />
      </Dialog>}
      {code && (
        <Dialog
          title={t('Use an authorized reader')}
          close={() => {
            void api('/hardware/card/cancel', 'POST', { ceremony: code }).catch(() => undefined)
            setCode('')
          }}
        >
          <p>
            {t('Scan this request with your reader app, then tap your 21ID card. Only scan requests from your own sign-in screen.')}
          </p>
          <QRCodeSVG size={220} marginSize={4} value={code} />
        </Dialog>
      )}
    </>
  )
}

export function HardwareDevices({ account }: { account: string }) {
  const t = useT()
  const [keys, setKeys] = useState<Keys>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [label, setLabel] = useState('My device')
  const [revision, setRevision] = useState(0)
  const [reauth, setReauth] = useState(false)
  useEffect(() => {
    let active = true
    void api<Keys>('/hardware/devices', 'POST', {}, account)
      .then((data) => {
        if (active) setKeys(data)
      })
      .catch((e) => {
        if (active) setError(e.message)
      })
    return () => {
      active = false
    }
  }, [account, revision])
  async function change(id?: string) {
    setBusy(true)
    setError('')
    setReauth(false)
    try {
      if (id) await api('/hardware/revoke', 'POST', { id }, account)
      else await authorize('register', account, label.trim())
      setRevision((n) => n + 1)
    } catch (e) {
      if (e instanceof RequestError && e.code === 'recent_sign_in_required') setReauth(true)
      else setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Panel title={t('Device passkeys')}>
      <div className="form">
        <p className="muted">
          {t('Use your device’s Face ID, fingerprint or screen lock. Your biometric data stays on your device.')}
        </p>
        <label>
          {t('Device name')}
          <input maxLength={60} value={label} onChange={(e) => setLabel(e.target.value)} />
        </label>
        <Button
          variant="primary"
          disabled={busy || !label.trim()}
          icon={Fingerprint}
          onClick={() => void change()}
        >
          {t('Register a passkey')}
        </Button>
        {reauth && <RecentSignIn />}
        <ErrorMessage>{error && t(error)}</ErrorMessage>
        <ul className="item-list">
          {keys?.devices
            .filter((d) => !d.revoked_at)
            .map((d) => (
              <Row
                icon={Fingerprint}
                key={d.id}
                title={d.label}
                detail={new Date(d.created_at).toLocaleDateString(document.documentElement.lang || undefined)}
              >
                <Button disabled={busy} icon={Trash2} onClick={() => void change(d.id)}>
                  {t('Revoke')}
                </Button>
              </Row>
            ))}
        </ul>
        {keys?.history.length ? (
          <details>
            <summary>{t('Authentication history')}</summary>
            {keys.history.map((h, i) => (
              <p key={i}>
                {h.event} · {new Date(h.at).toLocaleString(document.documentElement.lang || undefined)}
              </p>
            ))}
          </details>
        ) : null}
      </div>
    </Panel>
  )
}
