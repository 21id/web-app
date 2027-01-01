import { useEffect, useState } from 'react'
import { api, RequestError } from '../api'
import { Button, ErrorMessage, Heading, Panel } from '../components/ui'
import { Skeleton } from '../components/skeleton'
import { useT } from '../i18n'

/** The phone side of a screen's QR code. The code stays in the fragment and in this tab. */
const key = '21id:terminal-login'
/** Set while Face ID is being set up for this code: setup brings the phone back here. */
export const faceReturn = '21id:terminal-return'
type Preview = { terminal: { name: string; campus: string; location: string }; intent: 'signin' | 'register'; face_enrolled: boolean }

export function TerminalLogin({ account }: { account: string }) {
  const t = useT()
  const [code] = useState(() => {
    const fragment = location.hash.slice(1)
    if (fragment) sessionStorage.setItem(key, fragment)
    return fragment || sessionStorage.getItem(key) || ''
  })
  const [preview, setPreview] = useState<Preview>()
  const [error, setError] = useState(code ? '' : 'This sign-in code has expired.')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const failed = (reason: unknown) => setError(reason instanceof RequestError ? reason.message : 'Something went wrong. Try again.')
  useEffect(() => {
    if (code) void api<Preview>('/terminal-login/preview', 'POST', { code }, account).then(found => {
      setPreview(found)
      // Back from setting up Face ID while registering: the screen signs in without another tap.
      if (found.face_enrolled && sessionStorage.getItem(faceReturn) === code) {
        sessionStorage.removeItem(faceReturn)
        if (found.intent === 'register') void approve()
      }
    }).catch(failed)
  }, [code, account]) // eslint-disable-line react-hooks/exhaustive-deps
  const approve = async () => {
    setBusy(true)
    try {
      await api('/terminal-login/approve', 'POST', { code }, account)
      sessionStorage.removeItem(key)
      setDone(true)
    } catch (reason) {
      failed(reason)
    } finally {
      setBusy(false)
    }
  }
  const setUpFace = preview?.intent === 'register' && !preview.face_enrolled
  return <>
    <Heading title={t('Sign in on a screen')} />
    <ErrorMessage>{t(error)}</ErrorMessage>
    {!preview && error && <p className="muted">{t('Scan the code on the screen again.')}</p>}
    {!preview && !error && <Skeleton label={t('Loading…')} />}
    {preview && <Panel title={preview.terminal.name}>
      <p className="muted">{[preview.terminal.campus, preview.terminal.location].filter(Boolean).join(' · ')}</p>
      {done ? <p role="status">{t('Done. The screen is signing you in.')}</p> : <>
        <p>{t('Approve only if you are standing at this screen. It signs out after a minute without a touch.')}</p>
        {setUpFace && <p>{t('Set up Face ID first, then come back to this page.')}</p>}
        <div className="actions" style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
          {setUpFace && <a className="button primary" href="/settings/security" onClick={() => sessionStorage.setItem(faceReturn, code)}>{t('Set up Face ID')}</a>}
          <Button variant={setUpFace ? 'secondary' : 'primary'} disabled={busy} onClick={() => { void approve() }}>{t('Sign me in on this screen')}</Button>
        </div>
      </>}
    </Panel>}
  </>
}
