import { useCallback, useEffect, useState } from 'react'
import { AppWindow, Code2, Search } from 'lucide-react'
import { Dialog, Empty, Heading, Panel } from '../components/ui'
import { LoadState, useResource } from '../pages/developer-ui'
import { useLocale, useT } from '../i18n'
import { listMiniApps } from './api'
import { miniSlug } from './protocol'
import { MiniWindow } from './window'
import './mini.css'

export function MiniApps({ account, path }: { account: string; path: string }) {
  const t = useT()
  const { locale } = useLocale()
  const apps = useResource(useCallback(() => listMiniApps(locale, account), [locale, account]))
  const [open, setOpen] = useState(() => miniSlug(path))
  const [query, setQuery] = useState('')

  useEffect(() => {
    const moved = () => setOpen(miniSlug(location.pathname))
    window.addEventListener('popstate', moved)
    return () => window.removeEventListener('popstate', moved)
  }, [])

  function show(slug: string) {
    history.pushState({ mini: true }, '', `/mini/${slug}${location.hash}`)
    setOpen(slug)
  }
  const close = useCallback(() => {
    // Opened from the grid: go back, so the browser's back button does not reopen the app.
    if (history.state?.mini) history.back()
    else history.replaceState(null, '', '/mini' + location.hash)
    setOpen(undefined)
  }, [])

  const items = [...apps.data ?? []].sort((a, b) => a.position - b.position)
  const wanted = query.trim().toLowerCase()
  const found = wanted ? items.filter(app => `${app.name} ${app.description}`.toLowerCase().includes(wanted)) : items
  const current = open ? items.find(app => app.slug === open) : undefined

  return <>
    <Heading title={t('Apps')} subtitle={t('Mini-apps made by students. They open right here.')}
      action={<a className="button secondary" href="/apps"><Code2 size={17} aria-hidden />{t('Build an app')}</a>} />
    {!apps.data ? <Panel><LoadState error={apps.error} loading={t('Loading apps…')} retry={apps.reload} /></Panel> : <>
      {items.length > 0 && <label className="mini-search"><Search size={18} aria-hidden />
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={t('Search apps')} aria-label={t('Search apps')} /></label>}
      {found.length ? <ul className="mini-grid">{found.map(app => <li key={app.id}>
        <a href={`/mini/${app.slug}`} title={app.description} onClick={event => {
          if (event.button || event.metaKey || event.ctrlKey || event.shiftKey) return
          event.preventDefault()
          show(app.slug)
        }}>
          <span className="mini-icon">{app.icon_url ? <img src={app.icon_url} alt="" /> : <AppWindow size={28} aria-hidden />}</span>
          <span className="mini-name">{app.name}</span>
          {app.test && <span className="chip sensitive">{t('Test')}</span>}
        </a>
      </li>)}</ul>
        : <Panel><Empty icon={AppWindow} title={items.length ? t('No apps match your search') : t('No apps yet')}>{items.length ? undefined : t('Apps appear here after an administrator approves them.')}</Empty></Panel>}
    </>}
    {current && <MiniWindow key={current.id} app={current} account={account} close={close} />}
    {open && apps.data && !current && <Dialog title={t('App unavailable')} close={close}><p className="muted">{t('This app does not exist, is hidden, or is not approved yet.')}</p></Dialog>}
  </>
}
