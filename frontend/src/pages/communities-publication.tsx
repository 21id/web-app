import { useEffect, useState } from 'react'
import { Globe, Link2, Lock } from 'lucide-react'
import { api, RequestError } from '../api'
import type { Method } from '../api'
import { Button, Dialog, ErrorMessage, Panel, Row } from '../components/ui'
import { ImageUpload } from '../components/image-upload'
import { useT } from '../i18n'
import { linkKind, PrivateLink } from './communities-link'
import { CommunityLogo } from './communities-logo'
import './settings.css'

export type Visibility = 'public' | 'private'
/** What a community publishes; `revision` goes into the next change of its visibility or link. */
export interface Publication {
  visibility: Visibility
  link: 'open' | 'request' | 'none'
  url: string | null
  logo_url: string | null
  has_link: boolean
  revision: string
}

type Asking = 'visibility' | 'link' | 'remove-link' | 'remove-logo'

export function VisibilityChip({ visibility }: { visibility?: Visibility }) {
  const t = useT()
  const open = visibility === 'public'
  return <span className={`chip ${open ? 'verified' : ''}`}>{open ? <Globe size={13} aria-hidden /> : <Lock size={13} aria-hidden />}{t(open ? 'Public community' : 'Private community')}</span>
}

export function CommunityPublication({ account, id, title, category, saved, owner, reload }: {
  account: string; id: string; title: string; category?: string; saved: Publication
  /** Owners and administrators decide on visibility and the link; managers only on the logo. */
  owner: boolean
  reload: () => void
}) {
  const t = useT()
  const [current, setCurrent] = useState(saved)
  const [asking, setAsking] = useState<Asking>()
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<{ text: string; stale: boolean }>()
  useEffect(() => setCurrent(saved), [saved])
  const base = `/communities/${encodeURIComponent(id)}`
  const open = current.visibility === 'public'
  const next: Visibility = open ? 'private' : 'public'

  async function change(path: string, method: Method, body?: unknown) {
    if (busy) return
    setBusy(true)
    setFailure(undefined)
    try {
      setCurrent(await api<Publication>(base + path, method, body, account))
      setAsking(undefined)
    } catch (reason) {
      setFailure({
        text: reason instanceof Error ? reason.message : 'Request failed. Please try again.',
        stale: reason instanceof RequestError && reason.code === 'stale_revision',
      })
    } finally {
      setBusy(false)
    }
  }
  const ask = (what: Asking) => { setFailure(undefined); setDraft(current.url ?? ''); setAsking(what) }
  const close = () => { setAsking(undefined); setFailure(undefined) }
  const problem = failure && <>
    <ErrorMessage>{failure.text}</ErrorMessage>
    {failure.stale && <Button onClick={() => { close(); reload() }}>{t('Load the current settings')}</Button>}
  </>
  const link = draft.trim()
  const kind = linkKind(link)
  const refused = link && !kind ? 'Use a link like https://t.me/name or https://t.me/+invite.'
    : open && kind === 'invite' ? 'A public community needs a link like https://t.me/name. Make the community private to use an invite link.' : ''

  return <div className="settings-sections"><Panel title={t('Publication')}>
    {!asking && problem}
    <ul className="item-list">
      <li className="list-row">
        <CommunityLogo title={title} url={current.logo_url} category={category} />
        <div className="row-copy"><strong>{t('Logo')}</strong><span>{current.logo_url ? t('Shown in lists and search.') : t('Without a logo, the initials are shown.')}</span></div>
        <div className="row-actions">
          <ImageUpload label={current.logo_url ? t('Replace logo') : t('Upload logo')} busy={busy} upload={form => { void change('/logo', 'PUT', form) }} />
          {current.logo_url && <Button disabled={busy} onClick={() => ask('remove-logo')}>{t('Remove')}</Button>}
        </div>
      </li>
      <Row icon={open ? Globe : Lock} title={t(open ? 'Public community' : 'Private community')} detail={open
        ? t('Everyone signed in to 21ID can find it and open its Telegram link.')
        : t('Only members, the owner, managers and administrators can find it.')}>
        {owner && <Button disabled={busy} onClick={() => ask('visibility')}>{t(open ? 'Make private' : 'Make public')}</Button>}
      </Row>
      <Row icon={Link2} title={t('Telegram link')} detail={!current.has_link ? t('Not set') : current.url ?? t('Hidden. Only members and the community team can get it.')}>
        {current.has_link && !current.url && current.link === 'open' && <PrivateLink community={id} title={title} account={account} label={t('Show link')} />}
        {owner && <Button disabled={busy} onClick={() => ask('link')}>{current.has_link ? t('Change link') : t('Add link')}</Button>}
        {owner && current.has_link && <Button disabled={busy} onClick={() => ask('remove-link')}>{t('Remove')}</Button>}
      </Row>
    </ul>
    {!owner && <p className="muted">{t('Only the owner can change the visibility and the link.')}</p>}

    {asking === 'visibility' && <Dialog title={t(open ? 'Make this community private?' : 'Make this community public?')} close={close}>
      <p className="muted">{open
        ? t('It disappears from lists and search for everyone except members, the owner, managers and administrators. People who already have the Telegram link can still use it: to stop that, change it in Telegram.')
        : t('Everyone signed in to 21ID will find it in lists and search, with its description, logo and Telegram link.')}</p>
      {problem}
      <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button>
        <Button variant="primary" disabled={busy || failure?.stale} onClick={() => { void change('/visibility', 'POST', { visibility: next, revision: current.revision }) }}>{t(open ? 'Make private' : 'Make public')}</Button></div>
    </Dialog>}
    {asking === 'link' && <Dialog title={t('Telegram link')} close={close}>
      <form className="form" noValidate onSubmit={event => {
        event.preventDefault()
        if (kind && !refused) void change('/telegram-link', 'PUT', { url: link, revision: current.revision })
      }}>
        <label>{t('Telegram link')}<input type="url" required maxLength={200} autoCapitalize="none" spellCheck={false} placeholder={open ? 'https://t.me/name' : 'https://t.me/+…'} value={draft}
          onChange={event => { setDraft(event.target.value); setFailure(previous => previous?.stale ? previous : undefined) }} aria-invalid={refused ? true : undefined} aria-describedby="community-link-help" />
          <small id="community-link-help">{refused ? <span className="field-error">{t(refused)}</span> : open ? t('A public link, like https://t.me/name.') : t('A public link or an invite link, like https://t.me/+…')}</small></label>
        {!open && <p className="community-warning">{t('Anyone who gets this link can join. A 21ID join link checks each student.')}</p>}
        {problem}
        <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button><Button type="submit" variant="primary" disabled={busy || !kind || Boolean(refused) || failure?.stale}>{t('Save')}</Button></div>
      </form>
    </Dialog>}
    {asking === 'remove-link' && <Dialog title={t('Remove the Telegram link?')} close={close}>
      <p className="muted">{t('21ID stops showing it. The link itself keeps working in Telegram.')}</p>
      {problem}
      <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy || failure?.stale} onClick={() => { void change('/telegram-link', 'PUT', { url: null, revision: current.revision }) }}>{t('Remove')}</Button></div>
    </Dialog>}
    {asking === 'remove-logo' && <Dialog title={t('Remove the logo?')} close={close}>
      <p className="muted">{t('The initials of the community are shown instead.')}</p>
      {problem}
      <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy} onClick={() => { void change('/logo', 'DELETE') }}>{t('Remove')}</Button></div>
    </Dialog>}
  </Panel></div>
}
