import { useState } from 'react'
import { AppWindow, Bot, Braces, CreditCard, Download, GraduationCap, History, LayoutGrid, ListChecks, Megaphone, MessageSquare, Search, Send, ShieldCheck, Sparkles, UserCog, Users } from 'lucide-react'
import type { StudentFacets } from '../../api-admin'
import { Button, ErrorMessage, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Failure, Form, ResourceLink, useResource } from './shared'

/** The file is fetched so that a refusal is shown here instead of replacing the page. */
async function download(query: string, account: string) {
  const response = await fetch(`/api/admin/export/students.csv?${query}`, { cache: 'no-store', headers: { 'X-21ID-Account': account } })
  if (!response.ok) throw new Error((await response.json().catch(() => null))?.message ?? 'Request failed. Please try again.')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await response.blob())
  link.download = 'students.csv'
  link.click()
  URL.revokeObjectURL(link.href)
}

function Export({ account }: { account: string }) {
  const t = useT()
  const facets = useResource<StudentFacets>('/admin/students/facets', account)
  const [error, setError] = useState<unknown>()
  const select = (name: string, label: string, values: string[]) => <label>{label}<select name={name} defaultValue=""><option value="">{t('All')}</option>{values.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
  return <Panel title={t('Export students')}>
    <p className="muted">{t('A CSV with nickname, campus, wave, program and registration date. No contacts. At most 5000 rows, and the export is recorded.')}</p>
    <Form className="form manage-filters" submit={form => {
      setError(undefined)
      void download(new URLSearchParams([...form.entries()].filter(([, value]) => value) as [string, string][]).toString(), account).catch(setError)
    }}>
      {select('campus', t('Campus'), facets.data?.campuses.map(row => row.value) ?? [])}
      {select('wave', t('Wave'), [...new Set(facets.data?.waves.map(row => row.value) ?? [])])}
      {select('parallel', t('Program'), ['core', 'intensive'])}
      <Button type="submit" icon={Download}>{t('Download CSV')}</Button>
    </Form>
    {error instanceof Error && <ErrorMessage>{t(error.message)}</ErrorMessage>}
    {facets.error !== undefined && <Failure error={facets.error} retry={facets.reload} />}
  </Panel>
}

/** Every administrator function and where it lives. */
export const directory = [
  ['Students', [
    ['/admin/students', 'Find a student', 'Profile changes, platform update, sessions, passkeys, access, pauses, notes', GraduationCap],
    ['/admin/sign-ins', 'Sign-in log', 'Every sign-in, successful or not', History],
    ['/admin/settings/staff', 'Staff accounts', 'Administration and support without a School 21 login', UserCog],
  ]],
  ['Messages', [
    ['/admin/messages', 'Messages to campuses and waves', 'Replaces forwarding to everyone from the bot', Megaphone],
    ['/admin/apps/review?kind=template', 'Notification texts', 'Review app notification templates', MessageSquare],
    ['/admin/settings/reports', 'Reports', 'Reported senders and apps', ShieldCheck],
  ]],
  ['Cards', [
    ['/admin/cards', 'Card applications', 'Review and print', CreditCard],
    ['/admin/cards/registry', 'Card registry', 'Issued digital and physical cards', CreditCard],
    ['/admin/cards/series', 'Issuance series', 'Plastic card series and their announcements', Send],
    ['/admin/cards/setup', 'Campuses and waves', 'Card codes and wave numbers', CreditCard],
    ['/settings/security', 'Card hardware', 'ID cards and readers on your own account', ShieldCheck],
  ]],
  ['Apps', [
    ['/admin/apps', 'All apps', 'Find an app, its permissions, messages, reports and history', AppWindow],
    ['/admin/apps/review', 'Waiting for review', 'New apps, changes, mini-apps, widgets, actions and notification texts', ListChecks],
    ['/admin/apps/catalogue', 'Catalogue', 'The order of mini-apps students see', LayoutGrid],
    ['/admin/settings/ai', 'AI for mini-apps', 'Models, prices and limits', Sparkles],
  ]],
  ['Communities', [
    ['/admin/communities', 'Communities', 'Settings, moderation, announcements, join links and suggestions', Users],
    ['/admin/settings/tribes', 'Tribes', 'Campus tribe artwork', Users],
  ]],
  ['Records', [
    ['/admin/settings/audit', 'Audit log', 'Every change and every read of personal data', Search],
  ]],
] as const

const botOnly = [
  ['/admin', 'Add a chat with the Telegram chat picker.'],
  ['/mass_invite', 'Invite people to a chat. Owner only, inside Telegram.'],
  ['/ban · /mute · /promote', 'Group admin commands, used inside the group.'],
] as const

export function Tools({ account }: { account: string }) {
  const t = useT()
  return <>
    <Export account={account} />
    {directory.map(([title, links]) => <section key={title} className="tool-group">
      <h2>{t(title)}</h2>
      <div className="management-grid">{links.map(([href, label, description, Icon]) => <ResourceLink key={href} href={href} title={t(label)} description={t(description)} icon={Icon} />)}</div>
    </section>)}
    <Panel title={t('Only in the bot')}>
      <p className="muted">{t('These need Telegram itself. Send them to the 21ID bot.')}</p>
      <ul className="item-list">{botOnly.map(([command, text]) => <li key={command} className="list-row"><div className="tile-icon"><Bot size={19} aria-hidden /></div><div className="row-copy"><strong className="mono">{command}</strong><span>{t(text)}</span></div></li>)}</ul>
    </Panel>
    <Panel title={t('Not on the web')}>
      <ul className="item-list">{[
        'Signing keys and Vault operations: secrets stay with operators.',
        'One-off operator commands (registering the docs client, legacy card numbers).',
        'Privileged School 21 reads have no screen.',
      ].map(text => <li key={text} className="list-row"><div className="tile-icon"><Braces size={19} aria-hidden /></div><div className="row-copy"><span>{t(text)}</span></div></li>)}</ul>
    </Panel>
  </>
}
