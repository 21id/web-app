import { useState } from 'react'
import { Globe, ShieldCheck, AppWindow, LayoutGrid, Code2, ChevronRight, CreditCard, Ellipsis, KeyRound, Laptop, Link2, ScanLine, Search, UserRound, Users } from 'lucide-react'
import type { Student } from '../api'
import { useT } from '../i18n'
import { Avatar, Brand, Dialog } from './ui'

interface NavLink { href: string; text: string; icon: typeof UserRound; short?: string }

const mainLinks: NavLink[] = [
  { href: '/', text: 'Profile', icon: UserRound },
  { href: '/card', text: 'Student card', short: 'Card', icon: CreditCard },
  { href: '/mini', text: 'Apps', icon: LayoutGrid },
  { href: '/search', text: 'Search', icon: Search },
]

// Grouped so the menu stays scannable.
const moreGroups: { title: string; links: NavLink[] }[] = [
  { title: 'Account', links: [
    { href: '/public-profile', text: 'Public profile', icon: Globe },
    { href: '/devices', text: 'Devices', icon: Laptop },
    { href: '/accounts', text: 'Accounts', icon: Link2 },
    { href: '/access', text: 'Connected apps', icon: KeyRound },
  ] },
  { title: 'Build and manage', links: [
    { href: '/apps', text: 'Developer console', icon: Code2 },
    { href: '/apps/manage', text: 'App team and changes', icon: AppWindow },
    { href: '/communities/manage', text: 'My communities', icon: Users },
  ] },
]

const labelStyle = { whiteSpace: 'normal', overflowWrap: 'anywhere', textAlign: 'center', lineHeight: 1.1 } as const

const adminLink = { href: '/admin', text: 'Administration', icon: ShieldCheck }

export function AccountNavigation({ path, student }: { path: string; student: Student }) {
  const t = useT()
  const [moreOpen, setMoreOpen] = useState(false)
  const groups = student.global_admin ? [...moreGroups, { title: 'Administration', links: [adminLink] }] : moreGroups
  const accountLinks = groups.flatMap(group => group.links)
  const navPath = path === '/physical' || path.startsWith('/physical/') ? '/card'
    : path === '/security' ? '/devices'
    : path === '/communities' || path.startsWith('/students/') ? '/search' : path
  const active = [...mainLinks, ...accountLinks].sort((a, b) => b.href.length - a.href.length).find(({ href }) => navPath === href || href !== '/' && navPath.startsWith(href + '/'))?.href ?? navPath
  const onMorePage = accountLinks.some(({ href }) => href === active)
  const link = ({ href, text, icon: Icon }: NavLink) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}><Icon size={19} aria-hidden />{t(text)}</a>

  return <>
    <aside className="sidebar">
      <a href="/" className="home-link"><Brand /></a>
      <nav className="sidebar-nav" aria-label={t('Student account')}>
        {mainLinks.map(link)}
        {groups.map(group => <div className="nav-group" role="group" aria-label={t(group.title)} key={group.title}>
          <p className="nav-group-title" aria-hidden>{t(group.title)}</p>
          {group.links.map(link)}
        </div>)}
      </nav>
      <div className="sidebar-account"><Avatar url={student.photo_url} nickname={student.nickname} /><div><strong>{student.nickname}</strong><span>{student.campus}</span></div></div>
    </aside>
    <header className="mobile-header glass">
      <a href="/" className="home-link"><Brand /></a>
      <a href="/scan" className="icon-button mobile-scan" aria-label={t('Scan sign-in QR')} aria-current={active === '/scan' ? 'page' : undefined}><ScanLine size={22} aria-hidden /></a>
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
    </Dialog>}
  </>
}
