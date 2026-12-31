import { useState } from 'react'
import type { FormEvent } from 'react'
import { Plus } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import { Button, Dialog, ErrorMessage } from '../components/ui'

export function SuggestCommunity({ account }: { account: string }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const text = (name: string) => String(form.get(name) ?? '').trim()
    setBusy(true)
    setError('')
    try {
      await api('/communities/suggestions', 'POST', { title: text('title'), link: text('link'), note: text('note') }, account)
      setSent(true)
      setOpen(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Request failed. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return <>
    <Button icon={Plus} onClick={() => { setError(''); setSent(false); setOpen(true) }}>{t('Suggest a community')}</Button>
    {sent && <p role="status" className="muted">{t('Thanks! An admin will review your suggestion.')}</p>}
    {open && <Dialog title={t('Suggest a community')} close={() => setOpen(false)}>
      <form className="form" onSubmit={submit}>
        <label>{t('Community name')}<input name="title" required maxLength={100} /></label>
        <label>{t('Telegram link')}<input name="link" type="url" required maxLength={200} pattern="https://t\.me/.+" placeholder="https://t.me/…" /></label>
        <label>{t('Why is it useful?')}<textarea name="note" rows={3} maxLength={1000} /></label>
        <ErrorMessage>{t(error)}</ErrorMessage>
        <Button variant="primary" type="submit" disabled={busy}>{busy ? t('Sending…') : t('Send')}</Button>
      </form>
    </Dialog>}
  </>
}
