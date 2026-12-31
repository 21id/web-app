import { useEffect, useState } from 'react'
import { LayoutDashboard, Megaphone, House, Monitor, Moon, Sun, ShieldCheck, AppWindow, LayoutGrid, Code2, ChevronRight, CreditCard, Ellipsis, KeyRound, LogOut, ScanLine, Search, Settings, UserRound, Users } from 'lucide-react'
import { api } from '../api'
import type { Student } from '../api'
import type { AppOffer } from '../api-deletion'
import { useT } from '../i18n'
import { applyTheme, savedTheme, themes } from '../theme'
import type { Theme } from '../theme'
import { SearchButton } from './admin-search'
import { settingsHref } from '../settings-routes'
import { Avatar, Brand, Button, Dialog } from './ui'

interface NavLink { href: string; text: string; icon: typeof UserRound; short?: string }

const mainLinks: NavLink[] = [
  { href: '/', text: 'Home', icon: House },
  { href: '/card', text: 'Student card', short: 'Card', icon: CreditCard },
  { href: '/mini', text: 'Apps', icon: LayoutGrid },
  { href: '/search', text: 'Search', icon: Search },
]

// Grouped so the menu stays scannable.
const moreGroups: { title: string; links: NavLink[] }[] = [
  { title: 'Account', links: [
    { href: settingsHref('profile'), text: 'Profile', icon: UserRound },
    { href: settingsHref('security'), text: 'Security', icon: KeyRound },
    { href: settingsHref('preferences'), text: 'Settings', icon: Settings },
  ] },
  { title: 'Build and manage', links: [
    { href: '/apps', text: 'Developer console', icon: Code2 },
    { href: '/apps/manage', text: 'App team and changes', icon: AppWindow },
    { href: '/communities/manage', text: 'My communities', icon: Users },
  ] },
]

const labelStyle = { whiteSpace: 'normal', textAlign: 'center', lineHeight: 1.1, letterSpacing: '-.02em' } as const

const adminLinks: NavLink[] = [
  { href: '/admin', text: 'Overview', icon: LayoutDashboard },
  { href: '/admin/students', text: 'Students', icon: Users },
  { href: '/admin/messages', text: 'Messages', icon: Megaphone },
  { href: '/admin/cards', text: 'Cards', icon: CreditCard },
  { href: '/admin/apps', text: 'Applications', icon: AppWindow },
  { href: '/admin/communities', text: 'Communities', icon: Users },
  { href: '/admin/settings/reports', text: 'Settings', icon: ShieldCheck },
]

const adminSection = (path: string) => path === '/admin' ? '/admin' : path === '/admin/sign-ins' ? '/admin/students' : path.startsWith('/admin/settings/') ? '/admin/settings/reports' : path === '/admin/settings' ? '/admin/apps' : adminLinks.find(item => item.href !== '/admin' && path.startsWith(item.href))?.href

const adminLink = { href: '/admin', text: 'Administration', icon: ShieldCheck }

const themeLabels: Record<Theme, [string, typeof Sun]> = { system: ['System', Monitor], light: ['Light', Sun], dark: ['Dark', Moon] }

export function ThemeSwitch() {
  const t = useT()
  const [theme, setTheme] = useState(savedTheme)
  return <div className="theme-switch" role="group" aria-label={t('Theme')}>
    {themes.map(value => {
      const [label, Icon] = themeLabels[value]
      return <button type="button" key={value} aria-pressed={theme === value} aria-label={t(label)} title={t(label)} onClick={() => { applyTheme(value); setTheme(value) }}><Icon size={16} aria-hidden /></button>
    })}
  </div>
}

/** Without `signOut` the button is left out: Telegram would sign the student straight back in. */
export function AccountNavigation({ path, student, signOut }: { path: string; student: Student; signOut?: () => void }) {
  const t = useT()
  const [moreOpen, setMoreOpen] = useState(false)
  // Staff accounts have no student card.
  const links = student.account_type ? mainLinks.filter(({ href }) => href !== '/card') : mainLinks
  // An app offered to this student waits under Settings; without an answer there is simply no badge.
  const [offers, setOffers] = useState(0)
  useEffect(() => {
    void api<{ items: AppOffer[] }>('/me/app-handovers', 'GET', undefined, student.id).then(({ items }) => setOffers(items.length), () => setOffers(0))
  }, [student.id])
  const badge = (href: string) => offers > 0 && href === settingsHref('preferences') && <span className="nav-badge" aria-label={t('{count} pending', { count: offers })}>{offers}</span>
  const target = (href: string) => offers > 0 && href === settingsHref('preferences') ? settingsHref('apps') : href
  const groups = student.global_admin ? [...moreGroups, { title: 'Administration', links: [adminLink] }] : moreGroups
  const accountLinks = groups.flatMap(group => group.links)
  const admin = Boolean(student.global_admin) && (path === '/admin' || path.startsWith('/admin/'))
  const navPath = path.startsWith('/settings/') && path !== settingsHref('security') ? settingsHref('preferences')
    : path === '/physical' || path.startsWith('/physical/') ? '/card'
    : path === '/widgets' ? '/'
    : path === '/communities' || path.startsWith('/students/') ? '/search' : path
  const active = [...links, ...accountLinks].sort((a, b) => b.href.length - a.href.length).find(({ href }) => navPath === href || href !== '/' && navPath.startsWith(href + '/'))?.href ?? navPath
  const onMorePage = accountLinks.some(({ href }) => href === active)
  const link = ({ href, text, icon: Icon }: NavLink) => <a key={href} href={target(href)} aria-current={href === active ? 'page' : undefined}><Icon size={19} aria-hidden />{t(text)}{badge(href)}</a>

  return <>
    <aside className="sidebar">
      <a href="/" className="home-link"><Brand /></a>
      <nav className="sidebar-nav" aria-label={t('Student account')}>
        {admin ? <>
          <a href="/"><House size={19} aria-hidden />{t('Back to 21ID')}</a>
          <p className="nav-group-title">{t('Administration')}</p>
          <SearchButton />
          {adminLinks.map(item => <a key={item.href} href={item.href} aria-current={adminSection(path) === item.href ? 'page' : undefined}><item.icon size={19} aria-hidden />{t(item.text)}</a>)}
        </> : links.map(link)}
        {!admin && groups.map(group => <div className="nav-group" role="group" aria-label={t(group.title)} key={group.title}>
          <p className="nav-group-title" aria-hidden>{t(group.title)}</p>
          {group.links.map(link)}
        </div>)}
      </nav>
      <div className="sidebar-foot">
        <ThemeSwitch />
        <a className="sidebar-account" href={settingsHref('profile')}><Avatar url={student.photo_url} nickname={student.nickname} /><div><strong>{student.nickname}</strong><span>{student.campus}</span></div></a>
        {signOut && <Button icon={LogOut} className="sign-out" onClick={signOut}>{t('Sign out')}</Button>}
      </div>
    </aside>
    <header className="mobile-header glass">
      <a href="/" className="home-link"><Brand /></a>
      <span className="mobile-header-actions">
        <a href="/scan" className="button primary mobile-scan" aria-label={t('Scan sign-in QR')} aria-current={active === '/scan' ? 'page' : undefined}><ScanLine size={20} aria-hidden />{t('Scan')}</a>
        <a href={settingsHref('profile')} className="mobile-avatar" aria-label={t('Profile')} aria-current={active === settingsHref('profile') ? 'page' : undefined}><Avatar url={student.photo_url} nickname={student.nickname} /></a>
      </span>
    </header>
    <nav className="mobile-nav glass" aria-label={t('Student account')}>
      {links.map(({ href, text, short, icon: Icon }) => <a key={href} className="mobile-nav-item" style={{ minWidth: 0 }} href={href} aria-label={short ? t(text) : undefined} aria-current={href === active ? 'page' : undefined}>
        <span className="mobile-nav-icon"><Icon size={20} aria-hidden /></span><span style={labelStyle}>{t(short ?? text)}</span>
      </a>)}
      <button className="mobile-nav-item" type="button" data-active={onMorePage} style={{ minWidth: 0 }} aria-haspopup="dialog" aria-expanded={moreOpen} aria-controls={moreOpen ? 'mobile-more' : undefined} onClick={() => setMoreOpen(true)}>
        <span className="mobile-nav-icon"><Ellipsis size={22} aria-hidden />{offers > 0 && <span className="nav-badge dot" aria-hidden />}</span><span style={labelStyle}>{t('More')}</span>
      </button>
    </nav>
    {moreOpen && <Dialog id="mobile-more" title={t('More')} className="mobile-sheet glass" close={() => setMoreOpen(false)}>
      <nav className="mobile-more-links" aria-label={t('More account options')}>
        {groups.map(group => <div className="nav-group" role="group" aria-label={t(group.title)} key={group.title}>
          <p className="nav-group-title" aria-hidden>{t(group.title)}</p>
          {group.links.map(({ href, text, icon: Icon }) => <a key={href} href={target(href)} aria-current={href === active ? 'page' : undefined}>
            <span className="tile-icon"><Icon size={19} aria-hidden /></span><span>{t(text)}{badge(href)}</span><ChevronRight size={17} aria-hidden />
          </a>)}
        </div>)}
      </nav>
      <div className="mobile-sheet-foot">
        <ThemeSwitch />
        {signOut && <Button icon={LogOut} onClick={signOut}>{t('Sign out')}</Button>}
      </div>
    </Dialog>}
  </>
}
