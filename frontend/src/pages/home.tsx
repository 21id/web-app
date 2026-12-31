import { useCallback, useState } from 'react'
import type { PointerEvent } from 'react'
import { AppWindow, ArrowRight, ChevronRight, CircleCheck, Code2, Camera, CreditCard, Globe, KeyRound, LayoutGrid, ListTodo, ScanFace, ScanLine, Search, Send, UserRound, Users, Zap } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { Student } from '../api'
import { Notices } from '../components/notices'
import { Skeleton } from '../components/skeleton'
import { Avatar, Panel } from '../components/ui'
import logo from '../brand/logo/21id-white.svg'
import { useLocale, useT } from '../i18n'
import { staffLabels } from '../locales/staff'
import { listMiniApps } from '../mini/api'
import { AppLink } from '../mini/apps'
import { recentApps } from '../mini/recent'
import { Dashboard } from '../widgets/dashboard'
import type { Block } from '../widgets/dashboard'
import type { Size } from '../widgets/layout'
import { LoadState, useResource } from './developer-ui'
import '../home.css'

const quick: [string, string, LucideIcon][] = [
  ['/scan', 'Scan sign-in QR', ScanLine],
  ['/search', 'Find a student', Search],
  ['/communities', 'Communities', Users],
  ['/widgets', 'Widgets', LayoutGrid],
]

const account: [string, string, string, LucideIcon][] = [
  ['/profile', 'Profile', 'Photo, name and contacts', UserRound],
  ['/settings/security', 'Security', 'Devices, passkeys and sign-ins', KeyRound],
  ['/profile/public', 'Public profile', 'What others can see', Globe],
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

function CardBlock({ student }: { student: Student }) {
  const t = useT()
  return <a href="/card" className="home-card pass" onPointerMove={tilt} onPointerLeave={level}>
    <span className="pass-top"><img src={logo} alt="21ID" /><span>{student.campus}</span></span>
    <span className="pass-person"><Avatar url={student.photo_url} nickname={student.nickname} /><span><strong>{[student.name, student.surname].filter(Boolean).join(' ') || student.nickname}</strong><span>{student.nickname}</span></span></span>
    <span className="pass-bottom"><span>{student.card?.student_id ?? t('Card not issued yet')}</span><span>{t('Student card')}<ArrowRight size={15} aria-hidden /></span></span>
  </a>
}

/** Staff have no student card; the same place on the screen leads to their profile. */
function StaffBlock({ student, label }: { student: Student; label: string }) {
  const t = useT()
  return <a href="/profile" className="home-card pass" onPointerMove={tilt} onPointerLeave={level}>
    <span className="pass-top"><img src={logo} alt="21ID" /><span>{label}</span></span>
    <span className="pass-person"><Avatar url={student.photo_url} nickname={student.nickname} /><span><strong>{[student.name, student.surname].filter(Boolean).join(' ') || student.nickname}</strong><span>{student.nickname}</span></span></span>
    <span className="pass-bottom"><span /><span>{t('Profile')}<ArrowRight size={15} aria-hidden /></span></span>
  </a>
}

function QuickBlock() {
  const t = useT()
  return <nav className="quick" aria-label={t('Quick actions')}>
    {quick.map(([href, label, Icon]) => <a key={href} href={href}><span className="tile-icon"><Icon size={20} aria-hidden /></span><span>{t(label)}</span></a>)}
  </nav>
}

type Todo = [href: string, title: string, detail: string, icon: LucideIcon]

function useTodo(student: Student, faceAvailable?: boolean) {
  const t = useT()
  const todo: Todo[] = []
  for (const app of student.apps) {
    if (app.status === 'rejected') todo.push([`/apps/${encodeURIComponent(app.id)}`, app.name, t('Rejected. Fix it and send a new request.'), Code2])
  }
  const staff = Boolean(student.account_type)
  if (!staff && (!student.name || !student.surname)) todo.push(['/profile', t('Complete your name'), t('It appears on your card.'), UserRound])
  if (!student.photo_url) todo.push(['/profile', t('Add a photo'), staff ? t('It helps people recognise you.') : t('Your card shows your initials until you do.'), Camera])
  if (student.telegram_linked === false) todo.push(['/settings/security', t('Link Telegram'), t('Sign in and get notices there.'), Send])
  if (!staff && faceAvailable && !student.face_enrolled) todo.push(['/settings/security', t('Set up face sign-in'), t('Optional, you can remove it later.'), ScanFace])
  for (const app of student.apps) {
    if (app.status === 'pending') todo.push([`/apps/${encodeURIComponent(app.id)}`, app.name, t('Pending review'), Code2])
  }
  return todo
}

function TodoBlock({ todo, size }: { todo: Todo[]; size: Size }) {
  const t = useT()
  const [all, setAll] = useState(false)
  const room = size === 'large' ? 5 : 2
  const shown = all ? todo : todo.slice(0, room)
  return <Panel title={t('To do')} action={shown.length < todo.length && <button type="button" className="panel-link" onClick={() => setAll(true)}>{t('Show all: {count}', { count: todo.length })}</button>}>
    {todo.length ? <ul className="todo">{shown.map(([href, title, detail, Icon]) => <li key={href + title}><a href={href}>
      <span className="tile-icon"><Icon size={18} aria-hidden /></span><span><strong>{title}</strong><small>{detail}</small></span><ChevronRight size={17} aria-hidden />
    </a></li>)}</ul> : <p className="all-set"><CircleCheck size={20} aria-hidden />{t('Nothing is waiting for you.')}</p>}
  </Panel>
}

function AppsBlock({ student, size }: { student: Student; size: Size }) {
  const t = useT()
  const { locale } = useLocale()
  const apps = useResource(useCallback(() => listMiniApps(locale, student.id), [locale, student.id]))
  const items = [...apps.data ?? []].sort((a, b) => a.position - b.position)
  const recent = recentApps(student.id).flatMap(slug => items.find(app => app.slug === slug) ?? [])
  const offered = [...recent, ...items.filter(app => !recent.includes(app))].slice(0, size === 'large' ? 12 : 4)
  return <Panel title={recent.length ? t('Recently used') : t('Apps')} action={<a className="panel-link" href="/mini">{t('All apps')}</a>}>
    {!apps.data ? apps.error ? <LoadState error={apps.error} loading={t('Loading apps…')} retry={apps.reload} /> : <Skeleton shape="tiles" count={4} label={t('Loading apps…')} />
      : offered.length ? <ul className="home-apps">{offered.map(app => <li key={app.id}><AppLink app={app} /></li>)}</ul>
        : <div className="all-set"><AppWindow size={20} aria-hidden /><p>{t('Apps appear here after an administrator approves them.')}</p></div>}
  </Panel>
}

function AccountBlock({ staff }: { staff: boolean }) {
  const t = useT()
  return <nav className="home-account" aria-label={t('Your account')}>
    {account.filter(([href]) => !staff || href !== '/profile/public').map(([href, title, detail, Icon]) => <a key={href} href={href}>
      <span className="tile-icon"><Icon size={18} aria-hidden /></span><span><strong>{t(title)}</strong><small>{t(detail)}</small></span>
    </a>)}
  </nav>
}

export function Home({ student, faceAvailable }: { student: Student; faceAvailable?: boolean }) {
  const t = useT()
  const todo = useTodo(student, faceAvailable)
  const both: Size[] = ['wide', 'large']
  const staff = student.account_type && t(staffLabels[student.account_type])
  const blocks: Block[] = [
    staff ? { ref: 'card', title: t('Profile'), detail: t('Photo, name and contacts'), icon: UserRound, sizes: both, view: () => <StaffBlock student={student} label={staff} /> }
      : { ref: 'card', title: t('Student card'), detail: t('Your number and photo'), icon: CreditCard, sizes: both, view: () => <CardBlock student={student} /> },
    { ref: 'quick', title: t('Quick actions'), detail: t('Scan, search and communities'), icon: Zap, sizes: ['wide'], view: () => <QuickBlock /> },
    { ref: 'todo', title: t('To do'), detail: t('What waits for you'), icon: ListTodo, sizes: both, view: size => <TodoBlock todo={todo} size={size} /> },
    { ref: 'apps', title: t('Apps'), detail: t('Recently used come first'), icon: AppWindow, sizes: both, view: size => <AppsBlock student={student} size={size} /> },
    { ref: 'account', title: t('Your account'), detail: t('Links to your settings'), icon: UserRound, sizes: both, view: () => <AccountBlock staff={Boolean(staff)} /> },
  ]
  return <Dashboard title={t('Hi, {name}', { name: student.name || student.nickname })} subtitle={staff || [student.campus, student.wave, student.tribe_name].filter(Boolean).join(' · ')}
    account={student.id} student={student} blocks={blocks}><Notices account={student.id} /></Dashboard>
}
