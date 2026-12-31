import { useState } from 'react'
import { api } from '../api'
import type { Deletion } from '../api-deletion'
import { SignInPage } from '../auth'
import { ExportData } from '../components/data-export'
import { Button, ErrorMessage, useTitle } from '../components/ui'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { settingsHref } from '../settings-routes'
import './account-data.css'

/** What a student with a requested deletion sees first. */
export function DeletionScreen({ account, deletion, cancelled, keepGoing, signOut }: {
  account: string; deletion: Deletion; cancelled: () => void
  /** Look around without cancelling; absent where nothing would work. */
  keepGoing?: () => void
  signOut?: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const running = deletion.state === 'running'
  const title = t(running ? 'Your account is being deleted.' : done ? 'Deletion cancelled' : 'Your account is scheduled for deletion')
  useTitle(title)

  async function keep() {
    setBusy(true)
    setError('')
    try {
      await api('/me/deletion', 'DELETE', undefined, account)
      setDone(true)
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <SignInPage>
    <h1>{title}</h1>
    {done ? <>
      <p role="status">{t('Deletion cancelled. Set up Face ID and connect your apps again if you need them.')}</p>
      <div className="signin-methods"><Button variant="primary" onClick={cancelled}>{t('Continue')}</Button></div>
    </> : <>
      {!running && <>
        <p className="deletion-date">{t('Deletion scheduled for {date}.', { date: formatDate(deletion.scheduled_for ?? '', locale, { dateStyle: 'long', timeStyle: 'short' }) })}</p>
        <p>{t('Face ID is erased and apps and terminals are locked at once. Everything else is erased after 7 days; until then you can sign in and cancel.')}</p>
        <p>{t('Apps you signed in to keep the data given to them; ask each app to delete it.')} <a href={settingsHref('apps')}>{t('Connected apps')}</a></p>
      </>}
      {running && <>
        <p role="status">{t('Deletion is not finished yet.')}</p>
        <p>{t('You can close this page: the deletion continues by itself. We email your school address when it is complete.')}</p>
      </>}
      <ErrorMessage>{error}</ErrorMessage>
      <div className="signin-methods">
        {!running && <>
          <Button variant="primary" disabled={busy} onClick={() => { void keep() }}>{t('Keep my account')}</Button>
          <ExportData account={account} />
          {keepGoing && <button type="button" className="text-button" onClick={keepGoing}>{t('Continue without cancelling')}</button>}
        </>}
        {signOut && <Button onClick={signOut}>{t('Sign out')}</Button>}
      </div>
    </>}
  </SignInPage>
}
