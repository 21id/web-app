import { useState } from 'react'
import { Download, Send, Upload, UserPlus, Users } from 'lucide-react'
import { api, apiFile } from '../../api'
import { Button, Checkbox, Dialog, Empty, Panel, Switch } from '../../components/ui'
import { useConfirm } from '../../components/use-confirm'
import { useT } from '../../i18n'
import { Failure, Form, Loaded, Pager, useAction, useResource, when } from './shared'
import './bulk.css'

type Fields = { campus: string; name: string; surname: string; wave: string }
type Row = { line: number; nickname: string; email: string; status: Status; reason?: string; stored?: Fields } & Fields
type Status = 'new' | 'exists' | 'differs' | 'enable' | 'wrong'
type Checked = { counts: Record<Status, number>; rows: Row[]; campuses?: string[]; id?: string; replaced?: boolean }

const statusNames: Record<Status, string> = { new: 'New', exists: 'Already there', differs: 'Differs from the list', enable: 'No email code from now', wrong: 'Wrong row' }
const reasonNames: Record<string, string> = {
  missing_nickname: 'No nickname', bad_nickname: 'The nickname is not a School 21 login', missing_email: 'No school email',
  bad_email_domain: 'Not a school email address', email_mismatch: 'The email does not belong to this nickname',
  conflict: 'The email belongs to another nickname', missing_campus: 'No campus', unknown_campus: 'Unknown campus',
  duplicate_in_file: 'Repeated in this file', bad_text: 'Name, surname or wave is too long or has unreadable characters',
}
const fieldNames = { campus: 'Campus', name: 'Name', surname: 'Surname', wave: 'Wave' } as const
const SHOWN = 200
type Translate = (source: string, values?: Record<string, string | number>) => string

function save(blob: Blob, name: string) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = name
  link.click()
  URL.revokeObjectURL(link.href)
}

const template = '\ufeffnickname,school_email,campus,name,surname,wave\r\n'

function Rows({ result }: { result: Checked }) {
  const t = useT()
  const [only, setOnly] = useState<Status | ''>(result.counts.wrong ? 'wrong' : '')
  const rows = only ? result.rows.filter(row => row.status === only) : result.rows
  return <>
    <div className="bulk-counts" role="group" aria-label={t('Rows')}>
      <button type="button" className="chip" aria-pressed={!only} onClick={() => setOnly('')}>{t('All')} · {result.rows.length}</button>
      {(Object.keys(statusNames) as Status[]).filter(status => result.counts[status]).map(status =>
        <button type="button" key={status} className={`chip ${status}`} aria-pressed={only === status} onClick={() => setOnly(status)}>{t(statusNames[status])} · {result.counts[status]}</button>)}
    </div>
    <div className="table-wrap"><table className="data-table cards">
      <thead><tr><th>{t('Line')}</th><th>{t('Nickname')}</th><th>{t('Campus')}</th><th>{t('Result')}</th></tr></thead>
      <tbody>{rows.slice(0, SHOWN).map(row => <tr key={row.line}>
        <td data-label={t('Line')}>{row.line}</td>
        <td data-label={t('Nickname')}><span>{row.nickname || '—'}<small>{row.email}</small></span></td>
        <td data-label={t('Campus')}>{row.campus || '—'}</td>
        <td data-label={t('Result')}><span><span className={`chip ${row.status}`}>{t(statusNames[row.status])}</span>
          {row.reason && <small>{t(reasonNames[row.reason] ?? row.reason)}</small>}
          {row.stored && (['campus', 'name', 'surname', 'wave'] as const).filter(field => row.stored![field] !== row[field]).map(field =>
            <small key={field}>{t(fieldNames[field])}: <s>{row.stored![field] || '—'}</s> → {row[field] || '—'}</small>)}</span></td>
      </tr>)}</tbody>
    </table></div>
    {rows.length > SHOWN && <p className="muted">{t('Showing the first {count} rows.', { count: SHOWN })}</p>}
  </>
}

export function ImportStudents({ account }: { account: string }) {
  const t = useT()
  const action = useAction()
  const confirm = useConfirm()
  const [file, setFile] = useState<File>()
  const [noCode, setNoCode] = useState(false)
  const [replace, setReplace] = useState(false)
  const [reason, setReason] = useState('')
  const [checked, setChecked] = useState<Checked>()
  const [done, setDone] = useState<Checked>()
  // One per checked file: repeating an import after a lost answer gives the same result.
  const [requestId, setRequestId] = useState('')

  const body = (extra: Record<string, string>) => {
    const form = new FormData()
    form.set('file', file!)
    for (const [name, value] of Object.entries(extra)) form.set(name, value)
    return form
  }
  const restart = () => { setChecked(undefined); setDone(undefined); setReplace(false) }
  const check = (mark: boolean) => void action.run(async () => {
    setDone(undefined)
    setChecked(await api<Checked>('/admin/roster/check', 'POST', body({ no_code: String(mark) }), account))
    setRequestId(crypto.randomUUID())
  })
  const run = () => void action.run(async () => {
    const result = await api<Checked>(noCode ? '/admin/roster/import-no-code' : '/admin/roster/import', 'POST', body({ request_id: requestId, ...(replace ? { replace: 'true', reason } : {}) }), account)
    setDone(result)
    setChecked(undefined)
  })
  const count = checked ? checked.counts.new + checked.counts.enable + (replace ? checked.counts.differs : 0) : 0
  
  return <>
    <Panel title={t('Add students from a CSV file')}>
      <p className="muted">{t('Columns: nickname, school_email and campus are required; name, surname and wave are optional. Separate them with commas, semicolons or tabs. Up to 5,000 rows and 2 MB, UTF-8 or Windows-1251.')}</p>
      <div className="manage-actions"><Button icon={Download} onClick={() => save(new Blob([template], { type: 'text/csv' }), '21id-students.csv')}>{t('Download the template')}</Button></div>
      <Form submit={() => check(noCode)}>
        <label>{t('CSV file')}<input type="file" accept=".csv,.tsv,.txt,text/csv" onChange={event => { setFile(event.target.files?.[0]); restart() }} /></label>
        <div className="bulk-switch">
          <Switch label={t('No email code needed')} on={noCode} disabled={action.busy} change={value => { setNoCode(value); restart() }} />
          <div><strong>{t('No email code needed')}</strong>
            <p className="muted">{t('The personal invitation link is enough to join. The School 21 platform is still checked for everyone.')}</p></div>
        </div>
        <Button type="submit" variant="primary" icon={Upload} disabled={!file || action.busy}>{t('Check the file')}</Button>
      </Form>
      {action.error !== undefined && <Failure error={action.error} />}
    </Panel>
    {checked && <Panel title={t('Check result')}>
      <p className="muted">{t('Nothing is saved yet. Existing students are never changed.')}</p>
      {checked.campuses && checked.rows.some(row => row.reason === 'unknown_campus') && <p className="muted">{t('Known campuses: {names}', { names: checked.campuses.join(', ') })}</p>}
      <Rows result={checked} />
      <div className="form">
        {checked.counts.differs > 0 && <Checkbox checked={replace} onChange={event => setReplace(event.target.checked)}>{t('Replace the data of people who have not joined ({count})', { count: checked.counts.differs })}</Checkbox>}
        {replace && <label>{t('Audit reason')}<input value={reason} maxLength={240} onChange={event => setReason(event.target.value)} /></label>}
      </div>
      <div className="manage-actions"><Button variant="primary" icon={UserPlus} disabled={!count || action.busy || (replace && reason.trim().length < 4)} onClick={() => {
        if (!noCode) return run()
        confirm.ask(t('Let {count} people join by their invitation link without an email code? This is recorded with your name.', { count }), run)
      }}>{t('Import {count} people', { count })}</Button></div>
    </Panel>}
    {done && <>
      <Panel title={t('Imported')}>
        <p role="status">{t('{count} people added. The School 21 platform is being checked; invite the confirmed ones from “Not joined yet”.', { count: done.counts.new })}</p>
        <Rows result={done} />
        <div className="manage-actions">
          <Button icon={Download} disabled={action.busy} onClick={() => { void action.run(async () => save((await apiFile(`/admin/roster/imports/${done.id}/csv`, account)).blob, 'import-result.csv')) }}>{t('Download the result')}</Button>
          <a className="button secondary" href="/admin/students/not-joined">{t('Not joined yet')}</a>
        </div>
      </Panel>
    </>}
    {confirm.dialog}
  </>
}

type Selection = { scope: 'all' | 'some' | 'emails'; nicknames?: string[]; emails?: string }

const skippedNames: Record<string, string> = {
  joined: 'Already joined', not_confirmed: 'Not confirmed by School 21', stopped: 'Stopped these mails', queued: 'Already queued', too_soon: 'Invited less than 3 days ago',
  reminded: 'Already reminded once', refused: 'Address refused the mail', invalid: 'Not a school email address',
}

type Preview = { recipients: number; reminders: number; skipped: Record<string, number>; subject: string; text: string; per_minute: number; per_hour: number; per_day: number; minutes: number }

function duration(minutes: number, t: Translate) {
  if (minutes < 90) return t('{count} minutes', { count: minutes })
  return minutes < 2880 ? t('{count} hours', { count: Math.round(minutes / 60) }) : t('{count} days', { count: Math.ceil(minutes / 1440) })
}

function Invite({ account, selected, sent }: { account: string; selected: string[]; sent: () => void }) {
  const t = useT()
  const action = useAction()
  const confirm = useConfirm()
  const [scope, setScope] = useState<Selection['scope']>('all')
  const [emails, setEmails] = useState('')
  const [note, setNote] = useState('')
  const [sample, setSample] = useState(false)
  const [preview, setPreview] = useState<Preview & { selection: Selection; note: string; id: string }>()
  const [message, setMessage] = useState('')
  const selection: Selection = scope === 'some' ? { scope, nicknames: selected } : scope === 'emails' ? { scope, emails } : { scope }
  // A preview counts for exactly what was previewed.
  const current = preview && preview.note === note && JSON.stringify(preview.selection) === JSON.stringify(selection) ? preview : undefined
  const show = () => void action.run(async () => {
    setMessage('')
    const result = await api<Preview>('/admin/invitations/preview', 'POST', { selection, note }, account)
    setPreview({ ...result, selection, note, id: crypto.randomUUID() })
  })
  const test = () => void action.run(async () => {
    await api('/admin/invitations/test', 'POST', { note, no_code: sample }, account)
    setMessage(t('The test mail was sent to your school email.'))
  })
  return <Panel title={t('Invite by email')}>
    <p className="muted">{t('Each person gets one invitation in Russian, Uzbek and English with a personal registration link, and at most one reminder after 3 days.')}</p>
    <div className="form">
      <fieldset className="bulk-scope"><legend>{t('Who')}</legend>
        <label className="bulk-radio"><input type="radio" name="scope" checked={scope === 'all'} onChange={() => setScope('all')} />{t('Everyone who has not joined')}</label>
        <label className="bulk-radio"><input type="radio" name="scope" checked={scope === 'some'} onChange={() => setScope('some')} />{t('Selected in the list ({count})', { count: selected.length })}</label>
        <label className="bulk-radio"><input type="radio" name="scope" checked={scope === 'emails'} onChange={() => setScope('emails')} />{t('A list of school emails')}</label>
      </fieldset>
      {scope === 'emails' && <label>{t('School emails')}<textarea rows={4} value={emails} placeholder="nickname@student.21-school.ru" onChange={event => setEmails(event.target.value)} /></label>}
      <label>{t('Your note (optional, no links)')}<textarea rows={3} maxLength={500} value={note} onChange={event => setNote(event.target.value)} /></label>
      <Checkbox checked={sample} onChange={event => setSample(event.target.checked)}>{t('Test mail: the wording without an email code')}</Checkbox>
      <div className="manage-actions">
        <Button variant={current ? 'secondary' : 'primary'} disabled={action.busy} onClick={show}>{t('Preview')}</Button>
        <Button disabled={action.busy} onClick={test}>{t('Send a test to me')}</Button>
      </div>
    </div>
    {action.error !== undefined && <Failure error={action.error} />}
    {message && <p className="chip verified" role="status">{message}</p>}
    {current && <div className="bulk-preview">
      <p role="status"><strong>{t('Recipients: {count}', { count: current.recipients })}</strong>{current.reminders > 0 && ' · ' + t('Reminders among them: {count}', { count: current.reminders })}</p>
      <ul className="muted">{Object.entries(current.skipped).filter(([, value]) => value).map(([name, value]) => <li key={name}>{t(skippedNames[name] ?? name)}: {value}</li>)}</ul>
      <p className="muted">{t('At most {minute} a minute, {hour} an hour, {day} a day, with app mails; sign-in codes go first.', { minute: current.per_minute, hour: current.per_hour, day: current.per_day })} {t('About {time}.', { time: duration(current.minutes, t) })}</p>
      <details><summary>{t('The mail')}</summary><p><strong>{current.subject}</strong></p><pre>{current.text}</pre></details>
      <div className="manage-actions"><Button variant="primary" icon={Send} disabled={!current.recipients || action.busy} onClick={() => confirm.ask(t('Send invitations to {count} people?', { count: current.recipients }), () => {
        void action.run(async () => {
          await api('/admin/invitations', 'POST', { selection, note, request_id: current.id }, account)
          setPreview(undefined)
          setMessage(t('The invitations are queued.'))
          sent()
        })
      })}>{t('Send invitations')}</Button></div>
    </div>}
    {confirm.dialog}
  </Panel>
}

type Batch = { id: string; created_at: string; state: 'active' | 'paused' | 'cancelled' | 'done'; total: number; joined: number; queued: number; sent: number; failed: number; cancelled: number; skipped: number }
type Batches = { ready: boolean; held: { reason: string; seconds: number } | null; invited: number; joined: number; items: Batch[] }
type Person = { nickname: string; reminder: boolean; status: string; sent_at: string | null }

const batchStates = { active: 'Sending', paused: 'Paused', cancelled: 'Cancelled', done: 'Done' } as const
const personStates: Record<string, string> = { queued: 'Queued', sent: 'Sent', probably_sent: 'Probably sent', failed: 'Failed', joined: 'Joined', cancelled: 'Cancelled', skipped: 'Not sent' }

function People({ account, id }: { account: string; id: string }) {
  const t = useT()
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<{ items: Person[]; next: string | null }>(`/admin/invitations/${id}${after.length ? '?after=' + encodeURIComponent(after.at(-1)!) : ''}`, account)
  return <Loaded resource={resource}>{page => <>
    <ul className="bulk-people">{page.items.map(person => <li key={person.nickname + String(person.reminder)}>
      <span>{person.nickname}{person.reminder && <small> · {t('Reminder')}</small>}</span>
      <span><span className={`chip ${person.status}`}>{t(personStates[person.status] ?? person.status)}</span> <small>{when(person.sent_at)}</small></span>
    </li>)}</ul>
    <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
  </>}</Loaded>
}

function History({ account, resource }: { account: string; resource: { data?: Batches; error?: unknown; reload: () => void } }) {
  const t = useT()
  const action = useAction()
  const confirm = useConfirm()
  const [open, setOpen] = useState('')
  const change = (id: string, what: 'pause' | 'resume' | 'cancel') => void action.run(async () => {
    await api(`/admin/invitations/${id}/${what}`, 'POST', undefined, account)
    resource.reload()
  })
  return <Panel title={t('Sent invitations')} action={<Button onClick={resource.reload}>{t('Refresh')}</Button>}>
    <Loaded resource={resource}>{data => <>
      {!data.ready && <p className="notice">{t('Mail is not set up on this server.')}</p>}
      {data.held && <p className="notice" role="alert">{t('The mail server refuses us ({reason}). The whole queue waits about {time}.', { reason: data.held.reason, time: duration(Math.ceil(data.held.seconds / 60), t) })}</p>}
      <p role="status"><strong>{t('Invited: {invited} · joined: {joined}', { invited: data.invited, joined: data.joined })}</strong></p>
      {!data.items.length && <p className="muted">{t('No invitations yet.')}</p>}
      <ul className="bulk-batches">{data.items.map(batch => <li key={batch.id}>
        <div className="bulk-batch-head"><strong>{when(batch.created_at)}</strong><span className="chip">{t(batchStates[batch.state])}</span></div>
        <p className="muted">{[
          t('Queued: {count}', { count: batch.queued }), t('Sent: {count}', { count: batch.sent }), t('Failed: {count}', { count: batch.failed }),
          t('Joined: {count}', { count: batch.joined }), batch.cancelled ? t('Cancelled: {count}', { count: batch.cancelled }) : '',
        ].filter(Boolean).join(' · ')}</p>
        <div className="manage-actions">
          {batch.state === 'active' && <Button disabled={action.busy} onClick={() => change(batch.id, 'pause')}>{t('Pause')}</Button>}
          {batch.state === 'paused' && <Button disabled={action.busy} onClick={() => change(batch.id, 'resume')}>{t('Resume')}</Button>}
          {(batch.state === 'active' || batch.state === 'paused') && <Button variant="danger" disabled={action.busy} onClick={() => confirm.ask(t('Cancel the mails that were not sent yet?'), () => change(batch.id, 'cancel'))}>{t('Cancel batch')}</Button>}
          <Button aria-expanded={open === batch.id} onClick={() => setOpen(open === batch.id ? '' : batch.id)}>{t('People')}</Button>
        </div>
        {open === batch.id && <People account={account} id={batch.id} />}
      </li>)}</ul>
    </>}</Loaded>
    {action.error !== undefined && <Failure error={action.error} />}
    {confirm.dialog}
  </Panel>
}

type Check = 'waiting' | 'confirmed' | 'not_found' | 'blocked' | 'campus_differs'
type Waiting = { nickname: string; email: string; no_code: boolean; check: Check; added_at: string; invite: string | null } & Fields

const checkNames: Record<Check, string> = { waiting: 'Waiting for School 21', confirmed: 'Confirmed', not_found: 'Not found', blocked: 'Blocked or not active', campus_differs: 'Campus differs' }
type Change = 'remove' | 'require-code' | 'recheck'
const changeNames: Record<Change, string> = { remove: 'Remove from the list', 'require-code': 'Ask for the email code', recheck: 'Check again' }

/** What the administrator does to people who have not joined, always with a reason. */
function Corrections({ account, selected, rows, done }: { account: string; selected: string[]; rows: Waiting[]; done: () => void }) {
  const t = useT()
  const action = useAction()
  const [asked, setAsked] = useState<Change | 'correct'>()
  const one = selected.length === 1 ? rows.find(row => row.nickname === selected[0]) : undefined
  const apply = (form: FormData) => void action.run(async () => {
    const reason = String(form.get('reason'))
    if (asked === 'correct') {
      const values = Object.fromEntries(Object.keys(fieldNames).map(field => [field, String(form.get(field))]))
      await api(`/admin/roster/${one!.nickname}`, 'PATCH', { ...values, reason }, account)
    } else await api(`/admin/roster/${asked}`, 'POST', { nicknames: selected, reason }, account)
    setAsked(undefined)
    done()
  })
  return <>
    <div className="manage-actions">
      {(Object.keys(changeNames) as Change[]).map(change => <Button key={change} variant={change === 'remove' ? 'danger' : 'secondary'} disabled={!selected.length || selected.length > 500} onClick={() => setAsked(change)}>{t(changeNames[change])}</Button>)}
      <Button disabled={!one} onClick={() => setAsked('correct')}>{t('Correct')}</Button>
    </div>
    {asked && <Dialog title={t(asked === 'correct' ? 'Correct' : changeNames[asked])} close={() => setAsked(undefined)}>
      <Form submit={apply}>
        <p>{t('Selected: {count}', { count: selected.length })}</p>
        {asked === 'correct' && one && (Object.keys(fieldNames) as (keyof Fields)[]).map(field => <label key={field}>{t(fieldNames[field])}<input name={field} defaultValue={one[field]} required={field === 'campus'} maxLength={field === 'wave' ? 40 : 60} /></label>)}
        <label>{t('Audit reason')}<input name="reason" required minLength={4} maxLength={240} /></label>
        <Button type="submit" variant="primary" disabled={action.busy}>{t('Confirm')}</Button>
        {action.error !== undefined && <Failure error={action.error} />}
      </Form>
    </Dialog>}
  </>
}

export function NotJoined({ account }: { account: string }) {
  const t = useT()
  const [q, setQ] = useState('')
  const [after, setAfter] = useState<string[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const list = useResource<{ items: Waiting[]; next: string | null; total: number }>(
    '/admin/roster?' + new URLSearchParams({ q, ...(after.length ? { after: after.at(-1)! } : {}) }), account)
  const batches = useResource<Batches>('/admin/invitations', account)
  const toggle = (nickname: string, on: boolean) => setSelected(value => on ? [...value, nickname] : value.filter(item => item !== nickname))
  const reload = () => { batches.reload(); list.reload() }
  return <>
    <Panel title={t('Not joined yet')} action={<a className="button secondary" href="/admin/students/import">{t('Add from CSV')}</a>}>
      <p className="muted">{t('Added by an administrator, never signed in. Nobody can see or message them. School 21 checks each; only confirmed people can be invited.')}</p>
      <Form className="bulk-search" submit={form => { setQ(String(form.get('q') || '').trim()); setAfter([]) }}>
        <input name="q" type="search" maxLength={64} aria-label={t('Search')} placeholder={t('Nickname, name or campus')} />
        <Button type="submit">{t('Search')}</Button>
      </Form>
      <Loaded resource={list}>{page => <>
        <p className="muted" role="status">{t('{count} people', { count: page.total })}{selected.length > 0 && ' · ' + t('Selected: {count}', { count: selected.length })}</p>
        {page.items.length > 0 ? <>
          <Checkbox checked={page.items.every(row => selected.includes(row.nickname))} onChange={event => {
            const here = page.items.map(row => row.nickname)
            setSelected(value => event.target.checked ? [...new Set([...value, ...here])] : value.filter(item => !here.includes(item)))
          }}>{t('Select everyone on this page')}</Checkbox>
          <div className="table-wrap"><table className="data-table cards">
            <thead><tr><th>{t('Student')}</th><th>{t('Campus')}</th><th>{t('School 21')}</th><th>{t('Invitation')}</th></tr></thead>
            <tbody>{page.items.map(row => <tr key={row.nickname}>
              <td data-label={t('Student')}><Checkbox checked={selected.includes(row.nickname)} onChange={event => toggle(row.nickname, event.target.checked)}><span>{row.nickname}<small>{[row.name, row.surname].filter(Boolean).join(' ') || row.email}</small></span></Checkbox></td>
              <td data-label={t('Campus')}>{row.campus}</td>
              <td data-label={t('School 21')}><span><span className={`chip ${row.check}`}>{t(checkNames[row.check])}</span>{row.no_code && <small>{t('No email code needed')}</small>}</span></td>
              <td data-label={t('Invitation')}>{row.invite ? t(personStates[row.invite === 'sending' ? 'queued' : row.invite] ?? row.invite) : '—'}</td>
            </tr>)}</tbody>
          </table></div>
          <Corrections account={account} selected={selected} rows={page.items} done={() => { setSelected([]); reload() }} />
        </> : <Empty icon={Users} title={t('Nobody is waiting to join.')} />}
        <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
      </>}</Loaded>
    </Panel>
    <Invite account={account} selected={selected} sent={reload} />
    <History account={account} resource={batches} />
  </>
}
