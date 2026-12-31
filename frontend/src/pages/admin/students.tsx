import { useEffect, useRef, useState } from 'react'
import { BadgeCheck, RefreshCw, Users } from 'lucide-react'
import { api } from '../../api'
import { apiPath, followSync, readQuery, studentFilterKeys, writeQuery } from '../../api-admin'
import type { CursorPage, Snapshot, StudentDetails, StudentFacets, StudentRow, SyncJob } from '../../api-admin'
import { Avatar, Button, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { staffLabels } from '../../locales/staff'
import { useConfirm } from '../../components/use-confirm'
import { StudentActivity, StudentSignIns } from './sign-ins'
import { EditProfile, StudentControls } from './student-edit'
import { Access, Notes, Reports, Security, StudentCards, StudentCommunities, StudentMessages } from './student-tabs'
import { InvitationAndCodes } from './invitation'
import { Failure, Form, Loaded, Pager, useAction, useResource, useSearchState, when, words } from './shared'
import { StartDeletion } from './deletions'

type Filters = Record<typeof studentFilterKeys[number], string>

export function StudentFilters({ filters, facets, apply }: { filters: Filters; facets?: StudentFacets; apply: (filters: Filters) => void }) {
  const t = useT()
  // Keeps the chosen value selectable while facets load or when it no longer has students.
  const options = (values: string[], selected: string) => [...new Set(selected ? [selected, ...values] : values)]
  const select = (name: keyof Filters, label: string, values: string[], text: (value: string) => string = value => value) => <label key={name}>{label}
    <select name={name} defaultValue={filters[name]} key={values.length}>
      <option value="">{t('All')}</option>
      {options(values, filters[name]).map(value => <option key={value} value={value}>{text(value)}</option>)}
    </select>
  </label>
  const yesNo = (name: keyof Filters, label: string) => select(name, label, ['yes', 'no'], value => t(value === 'yes' ? 'Yes' : 'No'))
  const more = studentFilterKeys.slice(4).some(key => filters[key])
  return <Form className="form manage-filters" submit={form => apply(Object.fromEntries(studentFilterKeys.map(key => [key, String(form.get(key) || '').trim()])) as Filters)}>
    <label className="manage-wide">{t('Search students')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} placeholder={t('Nickname, name, Telegram username or ID')} /></label>
    {select('campus', t('Campus'), facets?.campuses.map(item => item.value) ?? [])}
    {select('wave', t('Wave'), facets?.waves.filter(item => !filters.campus || item.campus === filters.campus).map(item => item.value) ?? [])}
    {select('parallel', t('Program'), ['intensive', 'core'], value => t(value === 'core' ? 'Core program' : 'Intensive'))}
    <details className="manage-more" open={more}>
      <summary>{t('More filters')}</summary>
      <div className="manage-filters">
        {select('tribe', t('Tribe'), facets?.tribes ?? [])}
        {select('status', t('Status'), ['verified', 'unverified', 'bot_blocked'], value => t(value === 'verified' ? 'Verified' : value === 'unverified' ? 'Not verified' : 'Blocked the bot'))}
        {yesNo('telegram', t('Telegram linked'))}
        {yesNo('passkey', t('Has a passkey'))}
        {yesNo('face', t('Has Face ID'))}
        {yesNo('card', t('Has a student card'))}
        {yesNo('owner', t('Owns an app'))}
        {yesNo('community', t('In a community'))}
        <label>{t('Registered from')}<input name="registered_from" type="date" defaultValue={filters.registered_from} /></label>
        <label>{t('Registered to')}<input name="registered_to" type="date" defaultValue={filters.registered_to} /></label>
      </div>
    </details>
    <Button type="submit" variant="primary">{t('Search')}</Button>
  </Form>
}

export function Students({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, studentFilterKeys)
  const facets = useResource<StudentFacets>('/admin/students/facets', account)
  const list = useResource<CursorPage<StudentRow> & { total: number }>(apiPath('/admin/students', { ...filters, limit: '25' }, after), account)
  const back = writeQuery(filters, after)
  return <>
    <Panel title={t('Find a student')}>
      {facets.error !== undefined && list.error === undefined && <Failure error={facets.error} retry={facets.reload} />}
      <StudentFilters key={search} filters={filters} facets={facets.data} apply={next => setSearch(writeQuery(next))} />
    </Panel>
    <Loaded resource={list}>{page => <>
      <p className="muted" role="status">{t('{count} students', { count: page.total })}</p>
      {page.items.length > 0 && <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('Student')}</th><th>{t('Campus')}</th><th>{t('Wave')}</th><th>{t('Program')}</th></tr></thead>
        <tbody>{page.items.map(row => <tr key={row.id}>
          <td data-label={t('Student')}><a className="row-link" href={`/admin/students/${encodeURIComponent(row.id)}${back ? '?' + new URLSearchParams({ back }) : ''}`}>
            <Avatar nickname={row.nickname} />
            <span><span>{row.nickname} {row.verified && <BadgeCheck size={15} aria-label={t('Verified')} />}</span><small>{[[row.name, row.surname].filter(Boolean).join(' '), row.account_type && t(staffLabels[row.account_type])].filter(Boolean).join(' · ')}</small></span>
          </a></td>
          <td data-label={t('Campus')}>{row.campus || '—'}</td>
          <td data-label={t('Wave')}>{row.wave || '—'}</td>
          <td data-label={t('Program')}>{row.parallel ? t(row.parallel === 'core' ? 'Core program' : 'Intensive') : '—'}</td>
        </tr>)}</tbody>
      </table></div>}
      {!page.items.length && <Panel><Empty icon={Users} title={t('No matching students.')} /></Panel>}
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined}
        next={page.next ? () => setSearch(writeQuery(filters, [...after, page.next!])) : undefined} />
    </>}</Loaded>
  </>
}

const snapshotFields: [keyof Snapshot, string][] = [['campus', 'Campus'], ['wave_name', 'Wave'], ['parallel', 'Program']]

export function SyncResult({ job }: { job: SyncJob }) {
  const t = useT()
  if (job.status === 'failed') return <p className="notice" role="alert">{t('The platform update failed ({code}). Try again later.', { code: job.error_code || 'unknown' })}</p>
  if (job.status !== 'done') return <p role="status">{t(job.status === 'processing' ? 'Updating from the platform…' : 'Waiting for the bot to update…')}</p>
  const before = job.before ?? {}
  const after = job.after ?? {}
  const changed = snapshotFields.some(([key]) => (before[key] ?? '') !== (after[key] ?? ''))
  return <div className="manage-block" role="status">
    <strong>{changed ? t('Updated from the platform') : t('Already up to date')}</strong>
    <dl className="management-pairs">
      {snapshotFields.map(([key, label]) => <div key={key}>
        <dt>{t(label)}</dt>
        <dd>{(before[key] ?? '') === (after[key] ?? '') ? after[key] || '—' : <><s>{before[key] || '—'}</s> → <strong>{after[key] || '—'}</strong></>}</dd>
      </div>)}
    </dl>
  </div>
}

function PlatformSync({ account, student, done }: { account: string; student: StudentDetails; done: () => void }) {
  const t = useT()
  const action = useAction()
  const [job, setJob] = useState<SyncJob | null>(student.sync_job)
  const [jobId, setJobId] = useState(student.sync_job && ['pending', 'processing'].includes(student.sync_job.status) ? student.sync_job.id : '')
  const [problem, setProblem] = useState<unknown>()
  const [round, setRound] = useState(0)
  const finished = useRef(done)
  finished.current = done
  useEffect(() => {
    if (!jobId) return
    const controller = new AbortController()
    setProblem(undefined)
    void followSync(jobId, account, controller.signal, setJob)
      .then(last => {
        if (controller.signal.aborted || (last?.status !== 'done' && last?.status !== 'failed')) return
        setJobId('')
        finished.current()
      })
      .catch((error: unknown) => { if (!controller.signal.aborted) setProblem(error) })
    return () => controller.abort()
  }, [jobId, account, round])
  return <Panel title={t('School platform')}>
    <p className="muted">{student.school_synced_at ? t('Last updated {date}', { date: when(student.school_synced_at) }) : t('Never updated from the platform.')}</p>
    <Form submit={form => void action.run(async () => {
      const result = await api<{ job_id: string }>(`/admin/students/${encodeURIComponent(student.id)}/sync`, 'POST', { reason: String(form.get('reason')).trim() }, account)
      setJob(null)
      setJobId(result.job_id)
      setRound(value => value + 1)
    })}>
      <label>{t('Audit reason')}<input name="reason" required minLength={4} maxLength={240} /></label>
      <Button type="submit" variant="primary" icon={RefreshCw} disabled={action.busy || !!jobId}>{t('Update from platform')}</Button>
    </Form>
    {action.error !== undefined && <Failure error={action.error} />}
    {job ? <SyncResult job={job} /> : jobId && <p role="status">{t('Waiting for the bot to update…')}</p>}
    {problem !== undefined && <Failure error={problem} />}
    {jobId && <div><Button onClick={() => setRound(value => value + 1)}>{t('Check again')}</Button></div>}
  </Panel>
}

const actionNames: Record<string, string> = {
  telegram: 'Change the Telegram account', verify: 'Verify the student', invalidate: 'Withdraw verification',
  cancel_auth: 'Cancel sign-in requests', cancel_migration: 'Cancel the account move',
}
const actionName = (action: string) => actionNames[action] ?? words(action)

export function StudentActions({ account, student, done }: { account: string; student: StudentDetails; done: () => void }) {
  const t = useT()
  const state = useAction()
  const [action, setAction] = useState('cancel_auth')
  const confirm = useConfirm()
  const { actions } = student
  const selected = actions.includes(action) ? action : actions[0]
  if (!selected) return null
  return <Panel title={t('Account actions')}>
    <Form submit={form => {
      const body = { action: selected, reason: form.get('reason'), telegram_id: form.get('telegram') ? Number(form.get('telegram')) : null }
      confirm.ask(t('{action} for {name}?', { action: t(actionName(selected)), name: student.nickname }), () => {
        void state.run(async () => {
          await api(`/admin/students/${encodeURIComponent(student.id)}`, 'POST', body, account)
          done()
        })
      })
    }}>
      <label>{t('Action')}<select value={selected} onChange={event => setAction(event.target.value)}>{actions.map(value => <option key={value} value={value}>{t(actionName(value))}</option>)}</select></label>
      {selected === 'telegram' && <label>{t('Telegram ID, leave empty to unlink')}<input name="telegram" inputMode="numeric" pattern="[1-9][0-9]*" defaultValue={student.telegram_id || ''} /></label>}
      <label>{t('Audit reason')}<input name="reason" required minLength={4} maxLength={240} /></label>
      <Button type="submit" disabled={state.busy}>{t('Review action')}</Button>
    </Form>
    {state.notice}
    {confirm.dialog}
  </Panel>
}

const studentTabs = [
  ['overview', 'Overview'], ['sign-ins', 'Sign-ins'], ['activity', 'Activity'], ['security', 'Security'], ['access', 'Apps and access'],
  ['communities', 'Communities'], ['messages', 'Messages'], ['invitation', 'Invitation and codes'], ['cards', 'Cards'], ['notes', 'Notes'],
] as const
type StudentTab = typeof studentTabs[number][0]

export function StudentPage({ account, id }: { account: string; id: string }) {
  const t = useT()
  const resource = useResource<StudentDetails>(`/admin/students/${encodeURIComponent(id)}`, account)
  const [search, setSearch] = useSearchState()
  const params = new URLSearchParams(search)
  const back = params.get('back')
  const tab: StudentTab = studentTabs.find(([value]) => value === params.get('tab'))?.[0] ?? 'overview'
  const keep: Record<string, string> = { tab, ...(back ? { back } : {}) }
  const open = (value: StudentTab) => setSearch(writeQuery({ tab: value, ...(back ? { back } : {}) }))
  const nav = useRef<HTMLElement>(null)
  useEffect(() => { nav.current?.querySelector('[aria-current]')?.scrollIntoView?.({ block: 'nearest', inline: 'center' }) }, [tab, resource.data])
  return <>
    <a className="text-button" href={'/admin/students' + (back ? '?' + back : '')}>← {t('Students')}</a>
    <Loaded resource={resource}>{student => <>
      <header className="student-head">
        {student.photo ? <Avatar url={student.photo} nickname={student.nickname} /> : <Avatar nickname={student.nickname} />}
        <div><h2>{student.nickname}</h2><p>{[[student.name, student.surname].filter(Boolean).join(' '), student.account_type && t(staffLabels[student.account_type]), student.campus, student.wave].filter(Boolean).join(' · ')}</p></div>
        <span className={student.verified ? 'chip verified' : 'chip'}>{student.verified ? t('Verified') : t('Not verified')}</span>
      </header>
      <nav ref={nav} className="section-nav" aria-label={t('Student')}>
        {studentTabs.map(([value, label]) => <a key={value} href={'?' + writeQuery({ tab: value, ...(back ? { back } : {}) })} aria-current={tab === value ? 'page' : undefined} onClick={event => {
          if (event.metaKey || event.ctrlKey) return
          event.preventDefault()
          open(value)
        }}>{t(label)}</a>)}
      </nav>
      {tab === 'overview' && <div className="student-overview">
        <Panel title={t('Identity')}>
          <dl className="management-pairs">
            {([
              ['Student name', [student.name, student.surname].filter(Boolean).join(' ')],
              ['Campus', student.campus],
              ['Wave', student.wave],
              ['Program', student.parallel && t(student.parallel === 'core' ? 'Core program' : 'Intensive')],
              ['Telegram', [student.telegram_username && '@' + student.telegram_username, student.telegram_id].filter(Boolean).join(' · ')],
              ['Phone', student.phone_number],
              ['Email', student.personal_email],
              ['Communities', student.memberships.join(' · ')],
            ] as const).map(([label, value]) => <div key={label}><dt>{t(label)}</dt><dd>{value || '—'}</dd></div>)}
          </dl>
          {student.migration && <p><strong>{t('Migration pending')}</strong></p>}
          {student.pending.map(row => <p key={row.expires_at}>{t('{method} pending until {time}', { method: row.method, time: when(row.expires_at) })}</p>)}
        </Panel>
        {!student.account_type && <PlatformSync key={student.id} account={account} student={student} done={resource.reload} />}
        <EditProfile account={account} student={student} done={resource.reload} />
        <StudentControls account={account} student={student} done={resource.reload} />
        <StudentActions account={account} student={student} done={resource.reload} />
        <StartDeletion account={account} id={student.id} nickname={student.nickname} />
        <Reports account={account} id={student.id} />
      </div>}
      {tab === 'sign-ins' && <StudentSignIns account={account} id={student.id} keep={keep} />}
      {tab === 'activity' && <StudentActivity account={account} id={student.id} keep={keep} />}
      {tab === 'security' && <Security account={account} id={student.id} />}
      {tab === 'access' && <Access account={account} id={student.id} />}
      {tab === 'communities' && <StudentCommunities account={account} id={student.id} />}
      {tab === 'messages' && <StudentMessages account={account} id={student.id} />}
      {tab === 'invitation' && <InvitationAndCodes key={student.id} account={account} student={student} />}
      {tab === 'cards' && <StudentCards account={account} id={student.id} nickname={student.nickname} />}
      {tab === 'notes' && <Notes account={account} id={student.id} />}
    </>}</Loaded>
  </>
}
