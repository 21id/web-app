import { useCallback, useEffect, useRef } from 'react'
import { LogIn, X } from 'lucide-react'
import { api } from '../api'
import type { Student } from '../api'
import { useT } from '../i18n'
import { clearPage, returnTo, signedInPath, startSignIn } from '../signin-return'
import { Brand, Button, Dialog, useTitle } from './ui'

/**
 * The page stays as it is, with everything typed in it: signing in happens on another tab, and
 * this one goes on as soon as it is looked at again. A Mini App can only be opened again.
 */
export function SessionEnded({ account, resumed, close }: { account: string; resumed: (student: Student) => void; close: () => void }) {
  const t = useT()
  const open = useRef(true)
  const miniApp = Boolean(window.Telegram?.WebApp?.initData)
  const check = useCallback(async () => {
    if (document.visibilityState === 'hidden') return
    // Still signed out, or offline: the dialog stays.
    const student = await api<Student>('/me').catch(() => undefined)
    if (!student || !open.current) return
    clearPage()
    // Someone else signed in: nothing on this page belongs to them.
    if (student.id === account) resumed(student)
    else location.reload()
  }, [account, resumed])
  useEffect(() => {
    open.current = true
    window.addEventListener('focus', check)
    document.addEventListener('visibilitychange', check)
    return () => {
      open.current = false
      window.removeEventListener('focus', check)
      document.removeEventListener('visibilitychange', check)
    }
  }, [check])

  return <Dialog title={t('Your session has ended')} close={close}>
    <p className="muted">{miniApp ? t('Close 21ID and open it again in Telegram.') : t('Sign in on the new tab, then come back to this one. Nothing you typed here is lost.')}</p>
    <div className="dialog-actions">
      {miniApp ? <Button variant="primary" icon={X} onClick={() => window.Telegram?.WebApp?.close?.()}>{t('Close 21ID')}</Button>
        // The opener's tab storage is copied to the new tab: it tells it to come back to a page that closes itself.
        : <a className="button primary" href={startSignIn} target="_blank" rel="opener" onClick={() => returnTo(signedInPath)}><LogIn size={17} aria-hidden />{t('Sign in again')}</a>}
    </div>
  </Dialog>
}

/** Where the sign-in tab ends up. */
export function SignedIn() {
  const t = useT()
  useTitle(t('You’re signed in'))
  useEffect(() => { window.close() }, [])
  return <main className="standalone"><div className="standalone-card"><Brand />
    <h1>{t('You’re signed in')}</h1>
    <p>{t('Close this tab and go back to the page you were on.')}</p>
    <a className="button" href="/">{t('Open 21ID')}</a>
  </div></main>
}
