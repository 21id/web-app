import { useEffect } from 'react'
import { AppWindow, CreditCard, GraduationCap, Settings, ShieldCheck, Users } from 'lucide-react'
import type { Student } from '../api'
import type { Counts } from '../api-admin'
import type { ManagementRoute } from '../management-routes'
import { Empty, Heading, Panel } from '../components/ui'
import { useT } from '../i18n'
import { AppNotificationReview } from './admin/templates'
import { CampusTribes } from './management-sections'
import { AppManagement } from './admin/apps'
import { MiniAdmin } from '../mini/admin'
import { CardRegistry, CardReview, CardSetup } from './admin/cards'
import { Communities } from './admin/communities'
import { CardSeries } from './admin/series'
import { Audit, Reports, TribeMembers } from './admin/settings'
import { CountsContext, Tabs, useResource } from './admin/shared'
import { StudentPage, Students } from './admin/students'
import './management.css'

const sections = [
  { key: 'students', href: '/admin/students', title: 'Students', icon: GraduationCap },
  { key: 'cards', href: '/admin/cards', title: 'Cards', icon: CreditCard },
  { key: 'apps', href: '/admin/apps', title: 'Applications', icon: AppWindow },
  { key: 'communities', href: '/admin/communities', title: 'Communities', icon: Users },
  { key: 'settings', href: '/admin/settings', title: 'Settings', icon: Settings },
] as const

const subsections: Record<'apps' | 'cards' | 'settings', [ManagementRoute['page'], string, string][]> = {
  apps: [['apps', '/admin/apps', 'Applications'], ['mini-apps', '/admin/apps/mini', 'Mini-apps']],
  cards: [['cards', '/admin/cards', 'Review'], ['card-registry', '/admin/cards/registry', 'Registry'], ['card-series', '/admin/cards/series', 'Series'], ['card-setup', '/admin/cards/setup', 'Setup']],
  settings: [['settings', '/admin/settings', 'Notification review'], ['reports', '/admin/settings/reports', 'Reports'], ['audit', '/admin/settings/audit', 'Audit'], ['tribes', '/admin/settings/tribes', 'Tribes']],
}

function sectionOf(page: ManagementRoute['page']) {
  if (page === 'student') return 'students'
  if (page === 'mini-apps') return 'apps'
  if (page.startsWith('card-')) return 'cards'
  if (page === 'reports' || page === 'audit' || page === 'tribes') return 'settings'
  return page
}

export function Management({ student, route }: { student: Student; route: ManagementRoute }) {
  const t = useT()
  const { area, page, id, redirect } = route
  const admin = area === 'admin'
  const allowed = !admin || !!student.global_admin
  const counts = useResource<Counts>(admin && allowed ? '/admin/counts' : '', student.id)

  // Old addresses keep working; the bar is rewritten without loading the page again.
  useEffect(() => { if (redirect) history.replaceState(history.state, '', redirect) }, [redirect])

  if (!allowed) return <div className="management-page">
    <Heading title={t('Administration')} />
    <Panel><Empty icon={ShieldCheck} title={t('Administrator access required')} /></Panel>
  </div>

  const headings: Record<ManagementRoute['page'], string> = {
    communities: admin ? t('Communities') : t('My communities'),
    apps: admin ? t('Applications') : t('My applications'),
    'mini-apps': t('Applications'),
    students: t('Students'),
    student: t('Student'),
    cards: t('Cards'),
    'card-registry': t('Cards'),
    'card-series': t('Cards'),
    'card-setup': t('Cards'),
    settings: t('Settings'),
    reports: t('Settings'),
    audit: t('Settings'),
    tribes: t('Settings'),
    missing: t('Page unavailable'),
  }
  const active = sectionOf(page)
  const pending = counts.data ?? {}
  const badges = {
    students: 0,
    cards: pending.card_applications,
    apps: (pending.apps ?? 0) + (pending.app_changes ?? 0) + (pending.app_actions ?? 0),
    communities: pending.community_suggestions,
    settings: (pending.notification_templates ?? 0) + (pending.reports ?? 0),
  }
  const subcounts: Partial<Record<ManagementRoute['page'], number>> = { cards: pending.card_applications, settings: pending.notification_templates, reports: pending.reports }
  const account = student.id

  return <CountsContext.Provider value={counts.reload}>
    <div className="management-page">
      <Heading title={headings[page]} />
      {admin && <Tabs label={t('Administration')} items={sections.map(({ key, href, title, icon }) => ({ href, icon, title: t(title), current: active === key, count: badges[key] }))} />}
      {admin && (active === 'apps' || active === 'cards' || active === 'settings') && <Tabs label={t(active === 'apps' ? 'Applications' : active === 'cards' ? 'Cards' : 'Settings')}
        items={subsections[active].map(([key, href, title]) => ({ href, title: t(title), current: page === key, count: subcounts[key] }))} />}
      {page === 'mini-apps' && <MiniAdmin account={account} />}
      {page === 'students' && <Students account={account} />}
      {page === 'student' && id && <StudentPage key={id} account={account} id={id} />}
      {page === 'cards' && <CardReview account={account} />}
      {page === 'card-registry' && <CardRegistry account={account} />}
      {page === 'card-series' && <CardSeries account={account} />}
      {page === 'card-setup' && <CardSetup account={account} />}
      {page === 'apps' && <AppManagement student={student} admin={admin} id={id} counts={pending} />}
      {page === 'communities' && <Communities account={account} admin={admin} id={id} />}
      {page === 'settings' && <AppNotificationReview key={account} account={account} />}
      {page === 'reports' && <Reports account={account} />}
      {page === 'audit' && <Audit account={account} />}
      {page === 'tribes' && <><CampusTribes account={account} /><TribeMembers account={account} /></>}
      {page === 'missing' && <a className="text-button" href="/admin">← {t('Administration')}</a>}
    </div>
  </CountsContext.Provider>
}
