import { useEffect, useState } from 'react'
import { api } from '../api'
import type { WebConfig } from '../api'
import { useT } from '../i18n'

/** The number the student taps in the bot, with what to do while the page waits. */
export function ApproveNumber({ number }: { number: number }) {
  const t = useT()
  const [bot, setBot] = useState('')
  useEffect(() => {
    let active = true
    void api<WebConfig>('/config').then(config => { if (active) setBot(config.bot_username) }).catch(() => undefined)
    return () => { active = false }
  }, [])
  return <div>
    <div role="status">
      <p>{t('Open Telegram and tap this number in the 21ID bot.')}</p>
      <p style={{ color: 'var(--id21-text)', fontSize: '2.5rem', fontWeight: 700, textAlign: 'center', margin: '0.5rem 0' }}>{number}</p>
      <p className="muted">{t('Waiting for your approval…')}</p>
    </div>
    {bot && <a className="button" style={{ marginTop: 12 }} href={`https://t.me/${bot}`} target="_blank" rel="noreferrer">{t('Open Telegram')}</a>}
  </div>
}
