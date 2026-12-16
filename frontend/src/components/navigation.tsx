import { useState } from 'react'
import { BookUser, Globe, ShieldCheck, Contact, AppWindow, ChevronRight, CreditCard, Ellipsis, KeyRound, Laptop, Link2, ScanLine, UserRound, Users } from 'lucide-react'
import type { Student } from '../api'
import { Avatar, Brand, Dialog } from './ui'

const mainLinks = [
  { href: '/', text: 'Profile', icon: UserRound },
  { href: '/card', text: 'Student card', icon: CreditCard },
  { href: '/peers', text: 'Peers', icon: Users },
]

const moreLinks = [
  { href: '/public-profile', text: 'Public profile', icon: Globe },
  { href: '/physical', text: 'Physical card', icon: Contact },
  { href: '/devices', text: 'Devices', icon: Laptop },
  { href: '/accounts', text: 'Accounts', icon: Link2 },
  { href: '/access', text: 'Connected apps', icon: KeyRound },
  { href: '/apps', text: 'Student apps', icon: AppWindow },
  { href: '/directory', text: 'Directory', icon: BookUser },
  { href: '/communities', text: 'My communities', icon: Users },
  { href: '/apps/manage', text: 'My applications', icon: AppWindow },
]

const adminLink = { href: '/admin', text: 'Administration', icon: ShieldCheck }

export function AccountNavigation({ path, student }: { path: string; student: Student }) {
  const [moreOpen, setMoreOpen] = useState(false)
  const accountLinks = student.global_admin ? [...moreLinks, adminLink] : moreLinks
  const active = [...accountLinks].reverse().find(({ href }) => path === href || path.startsWith(href + '/'))?.href ?? path
  const onMorePage = accountLinks.some(({ href }) => href === active)

  return <>
    <aside className="sidebar">
      <a href="/" className="home-link"><Brand /></a>
      <nav className="sidebar-nav" aria-label="Student account">
        {[...mainLinks, ...accountLinks].map(({ href, text, icon: Icon }) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}><Icon size={19} aria-hidden />{text}</a>)}
      </nav>
      <div className="sidebar-account"><Avatar url={student.photo_url} nickname={student.nickname} /><div><strong>{student.nickname}</strong><span>{student.campus}</span></div></div>
    </aside>
    <header className="mobile-header glass">
      <a href="/" className="home-link"><Brand /></a>
      <a href="/scan" className="icon-button mobile-scan" aria-label="Scan sign-in QR" aria-current={active === '/scan' ? 'page' : undefined}><ScanLine size={22} aria-hidden /></a>
    </header>
    <nav className="mobile-nav glass" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }} aria-label="Student account">
      {mainLinks.map(({ href, text, icon: Icon }) => <a key={href} className="mobile-nav-item" href={href} aria-current={href === active ? 'page' : undefined}>
        <span className="mobile-nav-icon"><Icon size={20} aria-hidden /></span>{text}
      </a>)}
      <button className="mobile-nav-item" type="button" data-active={onMorePage} aria-haspopup="dialog" aria-expanded={moreOpen} aria-controls={moreOpen ? 'mobile-more' : undefined} onClick={() => setMoreOpen(true)}>
        <span className="mobile-nav-icon"><Ellipsis size={22} aria-hidden /></span>More
      </button>
    </nav>
    {moreOpen && <Dialog id="mobile-more" title="More" className="mobile-sheet glass" close={() => setMoreOpen(false)}>
      <nav className="mobile-more-links" aria-label="More account options">
        {accountLinks.map(({ href, text, icon: Icon }) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}>
          <span className="tile-icon"><Icon size={19} aria-hidden /></span><span>{text}</span><ChevronRight size={17} aria-hidden />
        </a>)}
      </nav>
    </Dialog>}
  </>
}
