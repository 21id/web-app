import { useLayoutEffect, useState } from 'react'
import { AppWindow, CreditCard, GraduationCap, LayoutDashboard, Megaphone, Settings, ShieldCheck, Users } from 'lucide-react'
import type { Student } from '../api'
import { appTabs, waitingForReview } from '../api-admin-apps'
import type { AppCounts } from '../api-admin-apps'
import type { ManagementRoute } from '../management-routes'
import { Empty, Heading, Panel } from '../components/ui'
import { useT } from '../i18n'
import { CampusTribes } from './management-sections'
import { AppManagement } from './admin/apps'
import { AppPage } from './admin/app-page'
import { ReviewQueue } from './admin/review-queue'
import { StaffAccounts } from './admin/staff'
import { MiniCatalogue } from '../mini/admin'
import { CardRegistry, CardReview, CardSetup } from './admin/cards'
import { Communities } from './admin/communities'
import { CardSeries } from './admin/series'
import { Audit, Reports, TribeMembers } from './admin/settings'
import { AiSettings } from './admin/ai'
import { FilesTotal } from './admin/app-files'
import { Terminals } from './admin/terminals'
import { Deletions } from './admin/deletions'
import { CountsContext, Tabs, useResource } from './admin/shared'
import { StudentPage, Students } from './admin/students'
import { ImportStudents, NotJoined } from './admin/bulk'
import { SearchButton } from '../components/admin-search'
import { MessageEditor } from './admin/message-editor'
import { Messages } from './admin/messages'
import { AdminOverview } from './admin/overview'
import { SignInLog } from './admin/sign-ins'
import { Tools } from './admin/tools'
import './management.css'
import './admin/console.css'

const sections = [
  { key: 'overview', href: '/admin', title: 'Overview', icon: LayoutDashboard },
  { key: 'students', href: '/admin/students', title: 'Students', icon: GraduationCap },
  { key: 'messages', href: '/admin/messages', title: 'Messages', icon: Megaphone },
  { key: 'cards', href: '/admin/cards', title: 'Cards', icon: CreditCard },
  { key: 'apps', href: '/admin/apps', title: 'Applications', icon: AppWindow },
  { key: 'communities', href: '/admin/communities', title: 'Communities', icon: Users },
  { key: 'settings', href: '/admin/settings/reports', title: 'Settings', icon: Settings },
] as const

const subsections: Record<'students' | 'apps' | 'cards' | 'settings', [ManagementRoute['page'], string, string][]> = {
  students: [['students', '/admin/students', 'Students'], ['not-joined', '/admin/students/not-joined', 'Not joined yet'], ['student-import', '/admin/students/import', 'Add from CSV'], ['sign-ins', '/admin/sign-ins', 'Sign-in log']],
  apps: [['apps', '/admin/apps', 'All apps'], ['app-review', '/admin/apps/review', 'Waiting for review'], ['catalogue', '/admin/apps/catalogue', 'Catalogue']],
  cards: [['cards', '/admin/cards', 'Review'], ['card-registry', '/admin/cards/registry', 'Registry'], ['card-series', '/admin/cards/series', 'Series'], ['card-setup', '/admin/cards/setup', 'Setup']],
  settings: [['reports', '/admin/settings/reports', 'Reports'], ['audit', '/admin/settings/audit', 'Audit'], ['staff', '/admin/settings/staff', 'Staff accounts'], ['tribes', '/admin/settings/tribes', 'Tribes'], ['deletions', '/admin/settings/deletions', 'Deletion requests'], ['ai', '/admin/settings/ai', 'AI'], ['files', '/admin/settings/files', 'Files'], ['terminals', '/admin/settings/terminals', 'Screens'], ['tools', '/admin/settings/tools', 'All tools']],
}

function sectionOf(page: ManagementRoute['page']) {
  if (page === 'student' || page === 'sign-ins' || page === 'student-import' || page === 'not-joined') return 'students'
  if (page === 'message') return 'messages'
  if (page === 'app-review' || page === 'catalogue') return 'apps'
  if (page.startsWith('card-')) return 'cards'
  if (page === 'reports' || page === 'staff' || page === 'audit' || page === 'tribes' || page === 'tools' || page === 'deletions' || page === 'ai' || page === 'files' || page === 'terminals') return 'settings'
  return page
}

export function Management({ student, route }: { student: Student; route: ManagementRoute }) {
  const t = useT()
  const { area, page, id, redirect } = route
  const admin = area === 'admin'
  const allowed = !admin || !!student.global_admin
  const counts = useResource<AppCounts>(admin && allowed ? '/admin/counts' : '', student.id)

  // Old addresses keep working; the bar is rewritten without loading the page again.
  // The page itself waits for that, because it reads its filters from the address.
  const [rewritten, setRewritten] = useState<string>()
  const moving = redirect !== undefined && rewritten !== redirect
  useLayoutEffect(() => {
    if (!redirect) return
    history.replaceState(history.state, '', redirect)
    setRewritten(redirect)
  }, [redirect])

  if (!allowed) return <div className="management-page">
    <Heading title={t('Administration')} />
    <Panel><Empty icon={ShieldCheck} title={t('Administrator access required')} /></Panel>
  </div>

  const headings: Record<ManagementRoute['page'], string> = {
    overview: t('Overview'),
    messages: t('Messages'),
    message: t('Message'),
    'sign-ins': t('Students'),
    tools: t('Settings'),
    communities: admin ? t('Communities') : t('My communities'),
    apps: admin ? t('Applications') : t('My applications'),
    'app-review': t('Applications'),
    catalogue: t('Applications'),
    students: t('Students'),
    'student-import': t('Add from CSV'),
    'not-joined': t('Not joined yet'),
    student: t('Student'),
    cards: t('Cards'),
    'card-registry': t('Cards'),
    'card-series': t('Cards'),
    'card-setup': t('Cards'),
    staff: t('Settings'),
    reports: t('Settings'),
    audit: t('Settings'),
    tribes: t('Settings'),
    deletions: t('Settings'),
    ai: t('Settings'),
    files: t('Settings'),
    terminals: t('Settings'),
    missing: t('Page unavailable'),
  }
  const active = sectionOf(page)
  const pending = counts.data ?? {}
  const badges = {
    overview: 0,
    messages: 0,
    students: 0,
    cards: pending.card_applications,
    apps: waitingForReview(pending),
    communities: pending.community_suggestions,
    settings: pending.reports,
  }
  const subcounts: Partial<Record<ManagementRoute['page'], number>> = { cards: pending.card_applications, 'app-review': waitingForReview(pending), reports: pending.reports }
  const account = student.id
  const asked = new URLSearchParams(location.search).get('tab')
  const tab = appTabs.find(value => value === asked) ?? 'overview'

  return <CountsContext.Provider value={counts.reload}>
    <div className={admin ? "management-page console" : "management-page"}>
      <Heading title={headings[page]} action={admin && <SearchButton />} />
      {admin && <Tabs label={t('Administration')} items={sections.map(({ key, href, title, icon }) => ({ href, icon, title: t(title), current: active === key, count: badges[key] }))} />}
      {admin && page !== 'student' && !(page === 'apps' && id) && (active === 'students' || active === 'apps' || active === 'cards' || active === 'settings') && <Tabs label={t(active === 'students' ? 'Students' : active === 'apps' ? 'Applications' : active === 'cards' ? 'Cards' : 'Settings')}
        items={subsections[active].map(([key, href, title]) => ({ href, title: t(title), current: page === key, count: subcounts[key] }))} />}
      {!moving && <>
        {page === 'overview' && <AdminOverview account={account} counts={pending} />}
        {page === 'messages' && <Messages account={account} />}
        {page === 'message' && id && <MessageEditor key={id} account={account} id={id} />}
        {page === 'sign-ins' && <SignInLog account={account} />}
        {page === 'terminals' && <Terminals account={account} />}
        {page === 'tools' && <Tools account={account} />}
        {page === 'app-review' && <ReviewQueue account={account} counts={pending} />}
        {page === 'catalogue' && <MiniCatalogue account={account} />}
        {page === 'students' && <Students account={account} />}
        {page === 'student-import' && <ImportStudents account={account} />}
        {page === 'not-joined' && <NotJoined account={account} />}
        {page === 'student' && id && <StudentPage key={id} account={account} id={id} />}
        {page === 'cards' && <CardReview account={account} />}
        {page === 'card-registry' && <CardRegistry account={account} />}
        {page === 'card-series' && <CardSeries account={account} />}
        {page === 'card-setup' && <CardSetup account={account} />}
        {page === 'apps' && (id ? <AppPage key={id} id={id} tab={tab} student={student} admin={admin} /> : <AppManagement student={student} admin={admin} />)}
        {page === 'communities' && <Communities account={account} admin={admin} id={id} />}
        {page === 'staff' && <StaffAccounts account={account} />}
        {page === 'reports' && <Reports account={account} />}
        {page === 'audit' && <Audit account={account} />}
        {page === 'tribes' && <><CampusTribes account={account} /><TribeMembers account={account} /></>}
        {page === 'deletions' && <Deletions account={account} />}
        {page === 'ai' && <AiSettings account={account} />}
        {page === 'files' && <FilesTotal account={account} />}
        {page === 'missing' && <a className="text-button" href="/admin">← {t('Administration')}</a>}
      </>}
    </div>
  </CountsContext.Provider>
}
