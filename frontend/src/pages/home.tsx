import { useCallback } from 'react'
import type { CSSProperties, PointerEvent } from 'react'
import { AppWindow, ArrowRight, ChevronRight, CircleCheck, Code2, Camera, CreditCard, Globe, KeyRound, LayoutGrid, ScanFace, ScanLine, Search, Send, UserRound } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Student } from '../api'
import { CountUp } from '../components/count'
import { Notices } from '../components/notices'
import { Skeleton } from '../components/skeleton'
import { Avatar, Heading, Panel } from '../components/ui'
import logo from '../brand/logo/21id-white.svg'
import { useLocale, useT } from '../i18n'
import { listMiniApps } from '../mini/api'
import { AppLink } from '../mini/apps'
import { recentApps } from '../mini/recent'
import { LoadState, useResource } from './developer-ui'
import '../home.css'

const quick: [string, string, LucideIcon][] = [
  ['/scan', 'Scan sign-in QR', ScanLine],
  ['/card', 'Show my card', CreditCard],
  ['/search', 'Find a student', Search],
  ['/mini', 'Open apps', LayoutGrid],
]

const account: [string, string, string, LucideIcon][] = [
  ['/profile', 'Profile', 'Photo, name and contacts', UserRound],
  ['/devices', 'Security and access', 'Devices, passkeys and sign-ins', KeyRound],
  ['/public-profile', 'Public profile', 'What others can see', Globe],
  ['/apps', 'Developer console', 'Create and manage your apps', Code2],
]

function tilt(event: PointerEvent<HTMLElement>) {
  if (event.pointerType !== 'mouse') return
  const box = event.currentTarget.getBoundingClientRect()
  event.currentTarget.style.setProperty('--tilt-y', `${((event.clientX - box.left) / box.width - .5) * 7}deg`)
  event.currentTarget.style.setProperty('--tilt-x', `${(.5 - (event.clientY - box.top) / box.height) * 7}deg`)
}
const level = (event: PointerEvent<HTMLElement>) => {
  event.currentTarget.style.removeProperty('--tilt-x')
  event.currentTarget.style.removeProperty('--tilt-y')
}

export function Home({ student, faceAvailable }: { student: Student; faceAvailable?: boolean }) {
  const t = useT()
  const { locale } = useLocale()
  const apps = useResource(useCallback(() => listMiniApps(locale, student.id), [locale, student.id]))
  const items = [...apps.data ?? []].sort((a, b) => a.position - b.position)
  const recent = recentApps(student.id).flatMap(slug => items.find(app => app.slug === slug) ?? [])
  const offered = [...recent, ...items.filter(app => !recent.includes(app))].slice(0, 5)
  // One more tile leads to the whole list and takes whatever is left of the last row.
  const columns = offered.length === 3 ? 2 : Math.min(offered.length + 1, 3)
  const name = student.name || student.nickname

  const todo: [string, string, string, LucideIcon][] = []
  if (!student.photo_url) todo.push(['/profile', t('Add a photo'), t('Your card shows your initials until you do.'), Camera])
  if (!student.name || !student.surname) todo.push(['/profile?section=details', t('Complete your name'), t('It appears on your card.'), UserRound])
  if (student.telegram_linked === false) todo.push(['/profile?section=security', t('Link Telegram'), t('Sign in and get notices there.'), Send])
  if (faceAvailable && !student.face_enrolled) todo.push(['/profile?section=security', t('Set up face sign-in'), t('Optional, you can remove it later.'), ScanFace])
  for (const app of student.apps) {
    const status = (app as { status?: string }).status
    if (status === 'rejected') todo.push([`/apps/${encodeURIComponent(app.id)}`, app.name, t('Rejected. Fix it and send a new request.'), Code2])
    else if (status === 'pending') todo.push([`/apps/${encodeURIComponent(app.id)}`, app.name, t('Pending review'), Code2])
  }

  return <>
    <Heading title={t('Hi, {name}', { name })} subtitle={[student.campus, student.wave, student.tribe_name].filter(Boolean).join(' · ')} />
    <Notices account={student.id} />
    <div className="home">
      <a href="/card" className="home-card pass" onPointerMove={tilt} onPointerLeave={level}>
        <span className="pass-top"><img src={logo} alt="21ID" /><span>{student.campus}</span></span>
        <span className="pass-person"><Avatar url={student.photo_url} nickname={student.nickname} /><span><strong>{[student.name, student.surname].filter(Boolean).join(' ') || student.nickname}</strong><span>{student.nickname}</span></span></span>
        <span className="pass-bottom"><span>{student.card?.student_id ?? t('Card not issued yet')}</span><span>{t('Student card')}<ArrowRight size={15} aria-hidden /></span></span>
      </a>
      <div className="home-side">
        <nav className="quick" aria-label={t('Quick actions')}>
          {quick.map(([href, label, Icon]) => <a key={href} href={href}><span className="tile-icon"><Icon size={20} aria-hidden /></span>{t(label)}</a>)}
        </nav>
        <div className="figures">
          <a href="/mini"><strong>{apps.data ? <CountUp value={items.length} /> : '–'}</strong><span>{t('Apps')}</span></a>
          <a href="/communities"><strong><CountUp value={student.communities.length} /></strong><span>{t('Communities')}</span></a>
          <a href="/access"><strong>{student.grants_available ? <CountUp value={student.grants.length} /> : '–'}</strong><span>{t('Connected apps')}</span></a>
        </div>
      </div>
      <Panel className="home-apps" title={recent.length ? t('Recently used') : t('Apps')} action={<a className="panel-link" href="/mini">{t('All apps')}</a>}>
        {!apps.data ? apps.error ? <LoadState error={apps.error} loading={t('Loading apps…')} retry={apps.reload} /> : <Skeleton shape="tiles" count={6} label={t('Loading apps…')} />
          : offered.length ? <ul className="mini-grid" style={{ '--columns': columns } as CSSProperties}>
            {offered.map(app => <li key={app.id}><AppLink app={app} /></li>)}
            <li style={{ gridColumn: `span ${columns - offered.length % columns}` }}><a className="home-more" href="/mini"><LayoutGrid size={22} aria-hidden />{t('Browse apps')}</a></li>
          </ul>
            : <div className="all-set"><AppWindow size={20} aria-hidden /><p>{t('Apps appear here after an administrator approves them.')}</p></div>}
      </Panel>
      <div className="home-aside">
        <Panel title={t('To do')}>
          {todo.length ? <ul className="todo">{todo.map(([href, title, detail, Icon]) => <li key={href + title}><a href={href}>
            <span className="tile-icon"><Icon size={18} aria-hidden /></span><span><strong>{title}</strong><small>{detail}</small></span><ChevronRight size={17} aria-hidden />
          </a></li>)}</ul> : <p className="all-set"><CircleCheck size={20} aria-hidden />{t('Nothing is waiting for you.')}</p>}
        </Panel>
        <Panel title={t('Communities')} action={<a className="panel-link" href="/communities">{t('Browse')}</a>}>
          {student.communities.length ? <ul className="home-communities">{student.communities.slice(0, 8).map(title => <li key={title}><a href="/communities">{title}</a></li>)}</ul>
            : <p className="muted">{t('Find a community to join.')}</p>}
        </Panel>
      </div>
      <nav className="home-account" aria-label={t('Your account')}>
        {account.map(([href, title, detail, Icon]) => <a key={href} href={href}>
          <span className="tile-icon"><Icon size={18} aria-hidden /></span><span><strong>{t(title)}</strong><small>{t(detail)}</small></span>
        </a>)}
      </nav>
    </div>
  </>
}
