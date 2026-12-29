import { useEffect, useState } from 'react'
import { BadgeCheck, ScanLine, Timer } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { api } from '../api'
import { Brand, Button, ErrorMessage, useTitle } from '../components/ui'
import { useT } from '../i18n'

type Verification = { url: string; expires_at: string }
type VerifiedStudent = { nickname: string; campus: string; name: string; surname: string; student_id: string }

export function VerificationCode({ account }: { account: string }) {
  const t = useT()
  const [issued, setIssued] = useState<Verification>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [now, setNow] = useState(Date.now)
  const remaining = issued ? Math.max(0, Math.ceil((Date.parse(issued.expires_at) - now) / 1000)) : 0
  const active = remaining > 0
  useEffect(() => {
    if (!active) return
    const interval = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(interval)
  }, [active])
  async function generate() {
    setBusy(true)
    setError('')
    try {
      const code = await api<Verification>('/verification', 'POST', {}, account)
      setNow(Date.now())
      setIssued(code)
    } catch (error) {
      setError(error instanceof Error ? error.message : t('Unable to create a verification code.'))
    } finally {
      setBusy(false)
    }
  }
  return <div className="verification-layout">
    <div className={`verification-code${active ? ' is-active' : ''}`}>
      <QRCodeSVG value={active && issued ? issued.url : '21ID student verification'} size={216} marginSize={4} level="H" title={active ? t('Single-use student verification QR') : undefined} aria-hidden={!active} />
      {active ? <span className="verification-timer" aria-label={t('Expires in {count} seconds', { count: remaining })}><Timer size={14} aria-hidden />{t('{count}s', { count: remaining })}</span>
        : <button type="button" className="verification-activate" disabled={busy} onClick={() => { void generate() }}><ScanLine size={20} aria-hidden />{busy ? t('Creating…') : t('Reveal QR')}</button>}
    </div>
    {(error || (issued && !active)) && <div className="verification-copy">
      {issued && !active && <p className="muted" role="status">{t('This code has expired. Reveal a new one.')}</p>}
      <ErrorMessage>{error}</ErrorMessage>
    </div>}
  </div>
}

export function VerifyStudent() {
  const t = useT()
  useTitle(t('Verify a student card'))
  const [token] = useState(() => location.hash.slice(1))
  const [profile, setProfile] = useState<VerifiedStudent>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(token ? '' : t('This verification code is missing or invalid.'))

  async function verify() {
    setBusy(true)
    setError('')
    try {
      setProfile(await api<VerifiedStudent>('/verify', 'POST', { token }))
      history.replaceState(null, '', '/verify')
    } catch (error) {
      setError(error instanceof Error ? error.message : t('This student card could not be verified.'))
    } finally {
      setBusy(false)
    }
  }

  const name = [profile?.name, profile?.surname].filter(Boolean).join(' ')
  return <main className="standalone"><div className="standalone-card"><Brand />
    {profile ? <><span className="chip verified"><BadgeCheck size={16} aria-hidden />{t('Verified School 21 student')}</span><h1>{name || profile.nickname}</h1>
      <dl className="facts verified-card"><div><dt>{t('Nickname')}</dt><dd>{profile.nickname}</dd></div><div><dt>{t('Campus')}</dt><dd>{profile.campus || '—'}</dd></div><div><dt>{t('Student number')}</dt><dd>{profile.student_id || '—'}</dd></div></dl>
    </> : <><h1>{t('Verify a student card')}</h1><p>{t('Use this single-use code to check the student’s identity.')}</p><ErrorMessage>{error}</ErrorMessage>
      {token && <Button icon={BadgeCheck} variant="primary" disabled={busy} onClick={() => { void verify() }}>{busy ? t('Verifying…') : t('Verify student card')}</Button>}
    </>}
  </div></main>
}
