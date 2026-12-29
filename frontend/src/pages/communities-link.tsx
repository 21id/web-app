import { useState } from 'react'
import { ExternalLink, KeyRound } from 'lucide-react'
import { api, RequestError } from '../api'
import { Button, Dialog, ErrorMessage } from '../components/ui'
import { useT } from '../i18n'
import { CopyButton } from './developer-ui'

const username = /^https:\/\/t\.me\/[A-Za-z][A-Za-z0-9_]{4,31}$/
const invite = /^https:\/\/t\.me\/(?:\+|joinchat\/)[A-Za-z0-9_-]{16,64}$/

/** The same rule as the server: `username` links are public, anyone holding an `invite` can join. */
export function linkKind(value?: string | null): 'username' | 'invite' | undefined {
  if (!value) return undefined
  if (invite.test(value)) return 'invite'
  return username.test(value) && value.slice(value.lastIndexOf('/') + 1).toLowerCase() !== 'joinchat' ? 'username' : undefined
}

/** A private link is asked for only when a person presses the button, and is forgotten when the dialog closes. */
export function PrivateLink({ community, title, account, label }: { community: string; title: string; account: string; label?: string }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [error, setError] = useState('')
  async function show() {
    setOpen(true)
    setUrl('')
    setError('')
    try {
      const answer = await api<{ url: string }>(`/communities/${encodeURIComponent(community)}/link`, 'GET', undefined, account)
      if (!linkKind(answer.url)) throw new Error('This link cannot be opened.')
      setUrl(answer.url)
    } catch (reason) {
      setError(reason instanceof RequestError && reason.code === 'community_link_restricted' ? 'Only members can get this link. Ask the owner for a 21ID join link.'
        : reason instanceof Error ? reason.message : 'Request failed. Please try again.')
    }
  }
  return <>
    <Button icon={KeyRound} aria-label={label ? undefined : t('Get the link to {title}', { title })} onClick={() => { void show() }}>{label ?? t('Get link')}</Button>
    {open && <Dialog title={title} close={() => { setOpen(false); setUrl('') }}>
      <ErrorMessage>{error}</ErrorMessage>
      {url ? <>
        <p className="community-warning">{t('Anyone who gets this link can join. Do not pass it on.')}</p>
        <pre tabIndex={0}>{url}</pre>
        <div className="dialog-actions"><CopyButton value={url} /><a className="button primary" href={url} target="_blank" rel="noopener noreferrer">{t('Open in Telegram')}<ExternalLink size={15} aria-hidden /></a></div>
      </> : !error && <p className="muted" role="status">{t('Loading…')}</p>}
    </Dialog>}
  </>
}
