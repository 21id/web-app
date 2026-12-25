import { useState } from 'react'
import { api } from '../api'
import type { Student } from '../api'
import { useT } from '../i18n'
import { Button, ErrorMessage } from './ui'

/** Shown when the server answers 428 recent_sign_in_required. */
export function RecentSignIn() {
  const t = useT()
  const [failed, setFailed] = useState('')
  const [busy, setBusy] = useState(false)
  async function signInAgain() {
    setBusy(true)
    setFailed('')
    try {
      const me = await api<Student>('/me')
      const device = me.devices.find(item => item.current)
      if (device) await api(`/devices/${encodeURIComponent(device.id)}`, 'DELETE', undefined, me.id)
      // Reloading the same address shows sign-in and returns here afterwards.
      location.reload()
    } catch (error) {
      setFailed((error as Error).message)
      setBusy(false)
    }
  }
  return <div className="notice manage-signin" role="alert">
    <p>{t('For your security, sign in again to do this. Use school email or Telegram.')}</p>
    <Button variant="primary" disabled={busy} onClick={() => { void signInAgain() }}>{t('Sign in again')}</Button>
    <ErrorMessage>{t(failed)}</ErrorMessage>
  </div>
}
