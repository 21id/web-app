import { useState } from 'react'
import { LayoutDashboard, Megaphone, House, Monitor, Moon, Sun, Globe, ShieldCheck, AppWindow, LayoutGrid, Code2, ChevronRight, CreditCard, Ellipsis, KeyRound, Laptop, Link2, ScanLine, Search, UserRound, Users } from 'lucide-react'
import type { Student } from '../api'
import { useT } from '../i18n'
import { applyTheme, savedTheme, themes } from '../theme'
import type { Theme } from '../theme'
import { SearchButton } from './admin-search'
import { Avatar, Brand, Dialog } from './ui'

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
    { href: '/profile', text: 'Profile', icon: UserRound },
    { href: '/devices', text: 'Security and access', icon: KeyRound },
  ] },
  { title: 'Build and manage', links: [
    { href: '/apps', text: 'Developer console', icon: Code2 },
    { href: '/apps/manage', text: 'App team and changes', icon: AppWindow },
    { href: '/communities/manage', text: 'My communities', icon: Users },
  ] },
]

const labelStyle = { whiteSpace: 'normal', overflowWrap: 'anywhere', textAlign: 'center', lineHeight: 1.1 } as const

/** Pages that share one menu entry and switch by tabs; their addresses are unchanged. */
const sectionGroups: NavLink[][] = [
  [{ href: '/profile', text: 'Profile', icon: UserRound }, { href: '/public-profile', text: 'Public profile', icon: Globe }],
  [{ href: '/devices', text: 'Devices', icon: Laptop }, { href: '/accounts', text: 'Accounts', icon: Link2 }, { href: '/access', text: 'Connected apps', icon: KeyRound }],
]
const groupOf = (path: string) => sectionGroups.find(group => group.some(item => item.href === path))

export function SectionTabs({ path }: { path: string }) {
  const t = useT()
  const current = path === '/security' ? '/devices' : path
  const group = groupOf(current)
  if (!group) return null
  return <nav className="section-nav" aria-label={t('Account')}>
    {group.map(({ href, text }) => <a key={href} href={href} aria-current={href === current ? 'page' : undefined}>{t(text)}</a>)}
  </nav>
}

const adminLinks: NavLink[] = [
  { href: '/admin', text: 'Overview', icon: LayoutDashboard },
  { href: '/admin/students', text: 'Students', icon: Users },
  { href: '/admin/messages', text: 'Messages', icon: Megaphone },
  { href: '/admin/cards', text: 'Cards', icon: CreditCard },
  { href: '/admin/apps', text: 'Applications', icon: AppWindow },
  { href: '/admin/communities', text: 'Communities', icon: Users },
  { href: '/admin/settings', text: 'Settings', icon: ShieldCheck },
]

const adminSection = (path: string) => path === '/admin' ? '/admin' : path === '/admin/sign-ins' ? '/admin/students' : adminLinks.find(item => item.href !== '/admin' && path.startsWith(item.href))?.href

const adminLink = { href: '/admin', text: 'Administration', icon: ShieldCheck }

const themeLabels: Record<Theme, [string, typeof Sun]> = { system: ['System', Monitor], light: ['Light', Sun], dark: ['Dark', Moon] }

function ThemeSwitch() {
  const t = useT()
  const [theme, setTheme] = useState(savedTheme)
  return <div className="theme-switch" role="group" aria-label={t('Theme')}>
    {themes.map(value => {
      const [label, Icon] = themeLabels[value]
      return <button type="button" key={value} aria-pressed={theme === value} aria-label={t(label)} title={t(label)} onClick={() => { applyTheme(value); setTheme(value) }}><Icon size={16} aria-hidden /></button>
    })}
  </div>
}

export function AccountNavigation({ path, student }: { path: string; student: Student }) {
  const t = useT()
  const [moreOpen, setMoreOpen] = useState(false)
  const groups = student.global_admin ? [...moreGroups, { title: 'Administration', links: [adminLink] }] : moreGroups
  const accountLinks = groups.flatMap(group => group.links)
  const admin = Boolean(student.global_admin) && (path === '/admin' || path.startsWith('/admin/'))
  const navPath = path === '/public-profile' ? '/profile'
    : path === '/accounts' || path === '/access' ? '/devices'
    : path === '/physical' || path.startsWith('/physical/') ? '/card'
    : path === '/security' ? '/devices'
    : path === '/communities' || path.startsWith('/students/') ? '/search' : path
  const active = [...mainLinks, ...accountLinks].sort((a, b) => b.href.length - a.href.length).find(({ href }) => navPath === href || href !== '/' && navPath.startsWith(href + '/'))?.href ?? navPath
  const onMorePage = accountLinks.some(({ href }) => href === active)
  const link = ({ href, text, icon: Icon }: NavLink) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}><Icon size={19} aria-hidden />{t(text)}</a>

  return <>
    <aside className="sidebar">
      <a href="/" className="home-link"><Brand /></a>
      <nav className="sidebar-nav" aria-label={t('Student account')}>
        {admin ? <>
          <a href="/"><House size={19} aria-hidden />{t('Back to 21ID')}</a>
          <p className="nav-group-title">{t('Administration')}</p>
          <SearchButton />
          {adminLinks.map(item => <a key={item.href} href={item.href} aria-current={adminSection(path) === item.href ? 'page' : undefined}><item.icon size={19} aria-hidden />{t(item.text)}</a>)}
        </> : mainLinks.map(link)}
        {!admin && groups.map(group => <div className="nav-group" role="group" aria-label={t(group.title)} key={group.title}>
          <p className="nav-group-title" aria-hidden>{t(group.title)}</p>
          {group.links.map(link)}
        </div>)}
      </nav>
      <div className="sidebar-foot">
        <ThemeSwitch />
        <a className="sidebar-account" href="/profile"><Avatar url={student.photo_url} nickname={student.nickname} /><div><strong>{student.nickname}</strong><span>{student.campus}</span></div></a>
      </div>
    </aside>
    <header className="mobile-header glass">
      <a href="/" className="home-link"><Brand /></a>
      <span className="mobile-header-actions">
        <a href="/scan" className="button primary mobile-scan" aria-label={t('Scan sign-in QR')} aria-current={active === '/scan' ? 'page' : undefined}><ScanLine size={20} aria-hidden />{t('Scan')}</a>
        <a href="/profile" className="mobile-avatar" aria-label={t('Profile')} aria-current={active === '/profile' ? 'page' : undefined}><Avatar url={student.photo_url} nickname={student.nickname} /></a>
      </span>
    </header>
    <nav className="mobile-nav glass" aria-label={t('Student account')}>
      {mainLinks.map(({ href, text, short, icon: Icon }) => <a key={href} className="mobile-nav-item" style={{ minWidth: 0 }} href={href} aria-label={short ? t(text) : undefined} aria-current={href === active ? 'page' : undefined}>
        <span className="mobile-nav-icon"><Icon size={20} aria-hidden /></span><span style={labelStyle}>{t(short ?? text)}</span>
      </a>)}
      <button className="mobile-nav-item" type="button" data-active={onMorePage} style={{ minWidth: 0 }} aria-haspopup="dialog" aria-expanded={moreOpen} aria-controls={moreOpen ? 'mobile-more' : undefined} onClick={() => setMoreOpen(true)}>
        <span className="mobile-nav-icon"><Ellipsis size={22} aria-hidden /></span><span style={labelStyle}>{t('More')}</span>
      </button>
    </nav>
    {moreOpen && <Dialog id="mobile-more" title={t('More')} className="mobile-sheet glass" close={() => setMoreOpen(false)}>
      <nav className="mobile-more-links" aria-label={t('More account options')}>
        {groups.map(group => <div className="nav-group" role="group" aria-label={t(group.title)} key={group.title}>
          <p className="nav-group-title" aria-hidden>{t(group.title)}</p>
          {group.links.map(({ href, text, icon: Icon }) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}>
            <span className="tile-icon"><Icon size={19} aria-hidden /></span><span>{t(text)}</span><ChevronRight size={17} aria-hidden />
          </a>)}
        </div>)}
      </nav>
      <ThemeSwitch />
    </Dialog>}
  </>
}
