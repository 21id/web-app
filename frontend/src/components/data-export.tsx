import { useEffect, useState } from 'react'
import { Download } from 'lucide-react'
import { api } from '../api'
import type { DataExport } from '../api-deletion'
import { useT } from '../i18n'
import { Button, ErrorMessage } from './ui'

/** Builds the ZIP and offers its short-lived link. */
export function ExportData({ account }: { account: string }) {
  const t = useT()
  const [file, setFile] = useState<DataExport>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!file) return
    const timer = window.setTimeout(() => setFile(undefined), Math.max(0, Date.parse(file.expires_at) - Date.now()))
    return () => window.clearTimeout(timer)
  }, [file])

  async function prepare() {
    setBusy(true)
    setError('')
    try {
      setFile(await api<DataExport>('/me/export', 'POST', undefined, account))
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <div className="data-export">
    {file ? <>
      <a className="button primary" href={file.url} download={file.filename} target="_blank" rel="noreferrer" onClick={event => {
        const telegram = window.Telegram?.WebApp
        // Telegram's window does not save files; the browser does.
        if (!telegram?.initData || !telegram.openLink) return
        event.preventDefault()
        telegram.openLink(file.url)
      }}><Download size={17} aria-hidden />{t('Download ZIP')}</a>
      <small role="status">{t('The link works for 10 minutes.')}</small>
    </> : <Button icon={Download} disabled={busy} onClick={() => { void prepare() }}>{busy ? t('Preparing your file…') : t('Download my data')}</Button>}
    <ErrorMessage>{error}</ErrorMessage>
  </div>
}
