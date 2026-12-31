import { useEffect, useState } from 'react'
import { ArrowUpRight, Megaphone, X } from 'lucide-react'
import { api } from '../api'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'

type Notice = { id: string; text: string; buttons: { label: string; url: string; style: 'primary' | 'success' | 'danger' | null }[][]; at: string }

/** Messages to the student's campus or wave. Without them the home page is simply shorter. */
export function Notices({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const [items, setItems] = useState<Notice[]>([])
  useEffect(() => {
    let active = true
    void api<{ items: Notice[] }>(`/me/notices?lang=${locale}`, 'GET', undefined, account)
      .then(data => { if (active) setItems(data.items) }, () => undefined)
    return () => { active = false }
  }, [locale, account])
  const dismiss = (notice: Notice) => {
    setItems(value => value.filter(item => item.id !== notice.id))
    // A notice the server did not record comes back.
    void api(`/me/notices/${encodeURIComponent(notice.id)}/dismiss`, 'POST', undefined, account)
      .catch(() => setItems(value => [notice, ...value]))
  }
  if (!items.length) return null
  return <section className="notices" aria-label={t('Notices')}>
    {items.map(notice => <article key={notice.id}>
      <span className="tile-icon"><Megaphone size={18} aria-hidden /></span>
      <p>{notice.text}</p>
      <time dateTime={notice.at}>{formatDate(notice.at, locale)}</time>
      {notice.buttons?.length > 0 && <div className="notice-actions">{notice.buttons.map((row, index) => <div key={index}>{row.map((button, column) => <a key={column} className={`button ${button.style ?? 'secondary'}`} data-style={button.style ?? undefined} href={button.url} target="_blank" rel="noreferrer">{button.label}<ArrowUpRight size={15} aria-hidden /></a>)}</div>)}</div>}
      <button type="button" className="icon-button" aria-label={t('Dismiss')} onClick={() => dismiss(notice)}><X size={18} aria-hidden /></button>
    </article>)}
  </section>
}
