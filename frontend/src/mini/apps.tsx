import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { AppWindow, Code2, Search } from 'lucide-react'
import { Dialog, Heading, Panel } from '../components/ui'
import { Skeleton } from '../components/skeleton'
import { LoadState, useResource } from '../pages/developer-ui'
import { useLocale, useT } from '../i18n'
import { listMiniApps } from './api'
import type { MiniApp } from './api'
import { AppGlyph, useAppColour } from './glyph'
import { miniSlug } from './protocol'
import { recentApps, rememberApp } from './recent'
import { MiniWindow } from './window'
import type { ConsentAccount } from './consent'
import './mini.css'

type Filter = 'all' | 'connected' | 'test'
const filters: [Filter, string, (app: MiniApp) => boolean][] = [
  ['all', 'All', () => true],
  ['connected', 'Connected', app => app.consent === 'granted'],
  ['test', 'Test', app => app.test],
]

export function AppLink({ app, open, compact }: { app: MiniApp; open?: (app: MiniApp, from: DOMRect) => void; compact?: boolean }) {
  const t = useT()
  const colour = useAppColour(app)
  function click(event: MouseEvent<HTMLAnchorElement>) {
    if (!open || event.button || event.metaKey || event.ctrlKey || event.shiftKey) return
    event.preventDefault()
    open(app, (event.currentTarget.querySelector('.app-glyph') ?? event.currentTarget).getBoundingClientRect())
  }
  return <a className={compact ? 'app-chip' : 'app-card'} style={colour} href={`/mini/${app.slug}`} title={app.description} onClick={click}>
    <AppGlyph app={app} />
    <span className="app-text">
      <span className="app-name">{app.name}</span>
      {!compact && <span className="app-about">{app.description}</span>}
    </span>
    {!compact && app.test && <span className="chip sensitive">{t('Test')}</span>}
  </a>
}

const steps = [
  ['21id login', 'Sign in from your terminal'],
  ['21id init', 'Create a project'],
  ['21id deploy', 'Publish it'],
]

function Featured({ app, open }: { app: MiniApp; open: (app: MiniApp, from: DOMRect) => void }) {
  const t = useT()
  const colour = useAppColour(app)
  return <a className="app-featured" style={colour} href={`/mini/${app.slug}`} onClick={event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey) return
    event.preventDefault()
    open(app, event.currentTarget.querySelector('.app-glyph')!.getBoundingClientRect())
  }}>
    <AppGlyph app={app} />
    <span className="app-text"><small>{t('Featured')}</small><strong>{app.name}</strong><span>{app.description}</span></span>
    <span className="button primary">{t('Open')}</span>
  </a>
}

export function MiniApps({ account, student, path }: { account: string; student: ConsentAccount; path: string }) {
  const t = useT()
  const { locale } = useLocale()
  const apps = useResource(useCallback(() => listMiniApps(locale, account), [locale, account]))
  const [open, setOpen] = useState(() => miniSlug(path))
  const [closing, setClosing] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [recent, setRecent] = useState(() => recentApps(account))
  const viewer = useMemo(() => ({ account, student }), [account, student])
  const from = useRef<DOMRect>(undefined)
  const current = open ? apps.data?.find(app => app.slug === open) : undefined
  const shown = useRef(false)
  shown.current = Boolean(current)

  useEffect(() => {
    // An open window stays mounted until it has shrunk back into its icon.
    const moved = () => {
      const slug = miniSlug(location.pathname)
      if (slug) { setOpen(slug); setClosing(false) }
      else if (shown.current) setClosing(true)
      else setOpen(undefined)
    }
    window.addEventListener('popstate', moved)
    return () => window.removeEventListener('popstate', moved)
  }, [])

  useEffect(() => {
    if (!current) return
    rememberApp(account, current.slug)
    setRecent(recentApps(account))
  }, [account, current?.slug]) // eslint-disable-line react-hooks/exhaustive-deps

  function show(app: MiniApp, rect: DOMRect) {
    from.current = rect
    history.pushState({ mini: true }, '', `/mini/${app.slug}${location.hash}`)
    setClosing(false)
    setOpen(app.slug)
  }
  const close = useCallback(() => {
    // Opened from the grid: go back, so the browser's back button does not reopen the app.
    if (history.state?.mini) history.back()
    else {
      history.replaceState(null, '', '/mini' + location.hash)
      setClosing(true)
    }
  }, [])
  const closed = useCallback(() => { setOpen(undefined); setClosing(false); from.current = undefined }, [])

  const items = [...apps.data ?? []].sort((a, b) => a.position - b.position)
  const wanted = query.trim().toLowerCase()
  const matches = filters.find(([key]) => key === filter)![2]
  const found = items.filter(app => matches(app) && `${app.name} ${app.description}`.toLowerCase().includes(wanted))
  const used = !wanted && filter === 'all' ? recent.flatMap(slug => items.find(app => app.slug === slug) ?? []) : []
  // The unfiltered view leads with one app, which the grid below then leaves out.
  const featured = !wanted && filter === 'all' ? items[0] : undefined
  const listed = featured ? found.slice(1) : found
  const offered = filters.filter(([key, , test]) => key === 'all' || items.some(test))

  return <>
    <Heading title={t('Apps')} subtitle={t('Mini-apps made by students. They open right here.')}
      action={<a className="button secondary" href="/apps"><Code2 size={17} aria-hidden />{t('Build an app')}</a>} />
    {!apps.data ? apps.error ? <Panel><LoadState error={apps.error} loading={t('Loading apps…')} retry={apps.reload} /></Panel>
      : <Skeleton shape="tiles" count={8} label={t('Loading apps…')} /> : <>
      {items.length > 0 && <div className="launcher-tools">
        <label className="mini-search"><Search size={18} aria-hidden />
          <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={t('Search apps')} aria-label={t('Search apps')} /></label>
        {offered.length > 1 && <div className="section-tabs" role="group" aria-label={t('Filter apps')}>
          {offered.map(([key, title]) => <button type="button" key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{t(title)}</button>)}
        </div>}
      </div>}
      {featured && <Featured app={featured} open={show} />}
      {used.length > 0 && <section className="launcher-section">
        <h2>{t('Recently used')}</h2>
        <ul className="app-row">{used.map(app => <li key={app.id}><AppLink app={app} open={show} compact /></li>)}</ul>
      </section>}
      {found.length ? listed.length > 0 && <section className="launcher-section">
        {used.length > 0 && <h2>{t('All apps')}</h2>}
        <ul className="mini-grid" data-few={listed.length <= 4 || undefined} key={filter}>{listed.map(app => <li key={app.id}><AppLink app={app} open={show} /></li>)}</ul>
      </section> : <div className="launcher-empty">
        <div className="launcher-ghosts" aria-hidden><i /><i /><i><AppWindow size={30} /></i><i /><i /></div>
        <strong>{items.length ? t('No apps match your search') : t('No apps yet')}</strong>
        {!items.length && <><p>{t('Apps appear here after an administrator approves them.')}</p>
          <a className="button primary" href="/apps/new"><Code2 size={17} aria-hidden />{t('Build an app')}</a></>}
      </div>}
      {items.length > 0 && <aside className="build-banner">
        <span className="tile-icon"><Code2 size={22} aria-hidden /></span>
        <span><strong>{t('Build your own')}</strong><small>{t('It opens inside 21ID, with sign-in already done.')}</small></span>
        <a className="button secondary" href="https://docs.21id.uz" target="_blank" rel="noopener noreferrer">{t('Read the docs')}</a>
        <a className="button primary" href="/apps/new">{t('New app request')}</a>
        <ol>{steps.map(([command, label]) => <li key={command}><code>{command}</code><span>{t(label)}</span></li>)}</ol>
      </aside>}
    </>}
    {current && <MiniWindow key={current.id} app={current} viewer={viewer} close={close} from={from.current} closing={closing} closed={closed} />}
    {open && apps.data && !current && <Dialog title={t('App unavailable')} close={() => { close(); closed() }}><p className="muted">{t('This app does not exist, is hidden, or is not approved yet.')}</p></Dialog>}
  </>
}
