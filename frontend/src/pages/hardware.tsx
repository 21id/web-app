import { useEffect, useState } from 'react'
import { Fingerprint, IdCard, Plus, Trash2 } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { useT } from '../i18n'
import { api } from '../api'
import { Button, Dialog, ErrorMessage, Panel, Row } from '../components/ui'

type Keys = {
  devices: { id: string; label: string; created_at: string; revoked_at?: string }[]
}
export type PasskeyOptions = {
  ceremony: string
  publicKey: PublicKeyCredentialCreationOptionsJSON & PublicKeyCredentialRequestOptionsJSON
}

export const passkeysSupported = () => 'PublicKeyCredential' in window && 'parseRequestOptionsFromJSON' in PublicKeyCredential && 'parseCreationOptionsFromJSON' in PublicKeyCredential

/** The browser's own passkey window. */
export async function askPasskey(kind: 'register' | 'login', publicKey: PasskeyOptions['publicKey']) {
  const credential = await (kind === 'register'
    ? navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(publicKey) })
    : navigator.credentials.get({ publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(publicKey) })
  ).catch((error: unknown) => {
    // Closed or timed out. Browsers word their errors differently and only in their own language.
    if (error instanceof DOMException && error.name === 'NotAllowedError') return null
    if (error instanceof DOMException && error.name === 'InvalidStateError') throw new Error('This device already has a passkey for your account.')
    throw error
  })
  if (!(credential instanceof PublicKeyCredential)) throw new Error('Verification cancelled.')
  return credential.toJSON()
}

export async function authorize(kind: 'register' | 'login', account?: string, label?: string, scan?: string) {
  if (!passkeysSupported()) throw new Error('Open 21ID in a browser that supports passkeys.')
  const options = await api<PasskeyOptions>(
    scan ? '/hardware/approve-qr/begin' : '/hardware/' + kind + '/options',
    'POST',
    { scan },
    account,
  )
  const credential = await askPasskey(kind, options.publicKey)
  await api(
    scan ? '/hardware/approve-qr/finish' : '/hardware/' + kind + '/verify',
    'POST',
    { scan, ceremony: options.ceremony, credential, label },
    account,
  )
}

export function HardwareLogin({ complete, card }: { complete: () => Promise<void>; card: boolean }) {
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
  async function start() {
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
      <Button variant="primary" icon={card ? IdCard : Fingerprint} disabled={busy} onClick={() => void start()}>
        {card ? t('Sign in with a 21ID card') : t('Sign in with a passkey')}
      </Button>
      {!card && <Button icon={Fingerprint} disabled={busy} onClick={() => void startPhone()}>
        {t('Sign in with a passkey on your phone')}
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

/** `choice` is the one-line form for the welcome steps: add a passkey, without the list. */
export function HardwareDevices({ account, choice = false }: { account: string; choice?: boolean }) {
  const t = useT()
  const [keys, setKeys] = useState<Keys>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [label, setLabel] = useState('My device')
  const [revision, setRevision] = useState(0)
  const [adding, setAdding] = useState(false)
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
    try {
      if (id) await api('/hardware/revoke', 'POST', { id }, account)
      else await authorize('register', account, label.trim())
      setRevision((n) => n + 1)
      setAdding(false)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const active = keys?.devices.filter(key => !key.revoked_at) ?? []
  const add = <Button icon={Plus} disabled={busy} onClick={() => { setError(''); setAdding(true) }}>{t('Add a passkey')}</Button>
  const addDialog = adding && <Dialog title={t('Add a passkey')} close={() => setAdding(false)}>
    <form className="form" onSubmit={event => { event.preventDefault(); void change() }}>
      <label>{t('Device name')}<input required maxLength={60} value={label} onChange={event => setLabel(event.target.value)} /></label>
      <ErrorMessage>{error}</ErrorMessage>
      <Button type="submit" variant="primary" icon={Fingerprint} disabled={busy || !label.trim()}>{t('Register a passkey')}</Button>
    </form>
  </Dialog>
  if (choice) return <>
    <ul className="item-list">
      <Row icon={Fingerprint} title={t('Passkey')} detail={active.length ? t('Added: {count}', { count: active.length }) : t('Sign in with your device’s screen lock or fingerprint.')}>{add}</Row>
    </ul>
    {!adding && <ErrorMessage>{error}</ErrorMessage>}
    {addDialog}
  </>
  return <Panel title={t('Device passkeys')} action={add}>
    <p className="muted">{t('Use your device’s Face ID, fingerprint or screen lock. Your biometric data stays on your device.')}</p>
    {!adding && <ErrorMessage>{error}</ErrorMessage>}
    {active.length > 0 && <ul className="item-list">
      {active.map(key => <Row icon={Fingerprint} key={key.id} title={key.label} detail={new Date(key.created_at).toLocaleDateString(document.documentElement.lang || undefined)}>
        <Button disabled={busy} icon={Trash2} onClick={() => void change(key.id)}>{t('Revoke')}</Button>
      </Row>)}
    </ul>}
    {keys && !active.length && <p className="muted">{t('No passkeys yet.')}</p>}
    {addDialog}
  </Panel>
}
