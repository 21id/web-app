import { useState } from 'react'
import { Headset, Plus, ShieldCheck, Users } from 'lucide-react'
import { api, RequestError } from '../../api'
import { apiPath, readQuery, writeQuery } from '../../api-admin'
import type { CursorPage } from '../../api-admin'
import { Button, Dialog, Empty, ErrorMessage, Panel, Row } from '../../components/ui'
import { formatDate } from '../../dates'
import { useLocale, useT } from '../../i18n'
import { staffLabels } from '../../locales/staff'
import { CopyButton } from '../developer-ui'
import { Failure, Form, Loaded, Pager, ReasonDialog, useAction, useResource, useSearchState } from './shared'
import './staff.css'

type AccountType = keyof typeof staffLabels
type Staff = {
  id: string
  nickname: string
  account_type: AccountType
  name: string | null
  surname: string | null
  verified: boolean
  telegram_linked: boolean
  invite_expires_at?: string | null
  created_at?: string | null
}
type Invite = { invite_url: string; expires_at: string }
/** Kept only in component state: the server shows a link once. */
type Issued = Invite & { nickname: string }

const types = Object.keys(staffLabels) as AccountType[]
const icons = { adm: ShieldCheck, sup: Headset }
const filterKeys = ['q', 'type'] as const
const staffPath = (id: string, rest = '') => `/admin/staff/${encodeURIComponent(id)}${rest}`
const text = (form: FormData, name: string) => String(form.get(name) ?? '').trim()

function useMoment() {
  const { locale } = useLocale()
  return (value: string) => formatDate(value, locale, { dateStyle: 'medium', timeStyle: 'short' })
}

function ReasonField() {
  const t = useT()
  return <label>{t('Reason')}<textarea name="reason" required minLength={4} maxLength={240} /></label>
}

function CreateStaff({ account, created, close }: { account: string; created: (issued: Issued) => void; close: () => void }) {
  const t = useT()
  const action = useAction()
  const [type, setType] = useState<AccountType>('adm')
  const [handle, setHandle] = useState('')
  const taken = action.error instanceof RequestError && action.error.code === 'handle_taken'
  return <Dialog title={t('New staff account')} close={close}>
    <Form submit={form => void action.run(async () => {
      created(await api<Issued>('/admin/staff', 'POST', {
        account_type: type, handle: `${type}_${handle}`, name: text(form, 'name'), surname: text(form, 'surname'), reason: text(form, 'reason'),
      }, account))
    })}>
      <label>{t('Type')}<select value={type} onChange={event => setType(event.target.value as AccountType)}>
        {types.map(value => <option key={value} value={value}>{t(staffLabels[value])}</option>)}
      </select></label>
      <label>{t('Nickname')}<span className="staff-handle"><span>{type}_</span>
        <input name="handle" required pattern="[a-z0-9]{2,20}" minLength={2} maxLength={20} title={t('2 to 20 lowercase letters or digits')} autoComplete="off" autoCapitalize="none" spellCheck={false}
          value={handle} onChange={event => setHandle(event.target.value.toLowerCase())} /></span></label>
      <p className="muted">{t('2 to 20 lowercase letters or digits')}. {t('The nickname cannot be changed later.')}</p>
      <div className="field-grid">
        <label>{t('Given name')}<input name="name" required maxLength={60} autoComplete="off" /></label>
        <label>{t('Surname (optional)')}<input name="surname" maxLength={60} autoComplete="off" /></label>
      </div>
      <ReasonField />
      {taken ? <ErrorMessage>{t('This nickname is taken. Choose another one.')}</ErrorMessage> : action.error !== undefined && <Failure error={action.error} />}
      <div className="dialog-actions">
        <Button onClick={close}>{t('Cancel')}</Button>
        <Button type="submit" variant="primary" disabled={action.busy}>{t('Create account')}</Button>
      </div>
    </Form>
  </Dialog>
}

function EditStaff({ account, staff, saved, close }: { account: string; staff: Staff; saved: () => void; close: () => void }) {
  const t = useT()
  const action = useAction()
  return <Dialog title={`${t('Edit name')} · ${staff.nickname}`} close={close}>
    <Form submit={form => void action.run(async () => {
      await api(staffPath(staff.id), 'PATCH', { name: text(form, 'name'), surname: text(form, 'surname'), reason: text(form, 'reason') }, account)
      saved()
    })}>
      <div className="field-grid">
        <label>{t('Given name')}<input name="name" required maxLength={60} autoComplete="off" defaultValue={staff.name ?? ''} /></label>
        <label>{t('Surname (optional)')}<input name="surname" maxLength={60} autoComplete="off" defaultValue={staff.surname ?? ''} /></label>
      </div>
      <ReasonField />
      {action.error !== undefined && <Failure error={action.error} />}
      <div className="dialog-actions">
        <Button onClick={close}>{t('Cancel')}</Button>
        <Button type="submit" variant="primary" disabled={action.busy}>{t('Save changes')}</Button>
      </div>
    </Form>
  </Dialog>
}

function InviteResult({ issued, close }: { issued: Issued; close: () => void }) {
  const t = useT()
  const moment = useMoment()
  const { nickname, invite_url, expires_at } = issued
  return <Dialog title={t('Invitation link for {nickname}', { nickname })} close={close}>
    <p><strong>{t('Copy the link now. It is shown only once.')}</strong></p>
    <p className="staff-link">{invite_url}</p>
    <CopyButton value={invite_url} label={t('Copy link')} />
    <ol className="staff-steps">
      <li>{t('Send it privately to this person only.')}</li>
      <li>{t('They open it in their own Telegram and press Start.')}</li>
      <li>{t('After that they sign in to 21ID with Telegram or with the nickname {nickname}. No email is needed.', { nickname })}</li>
    </ol>
    <p className="muted">{t('The link works once, until {date}. If it is lost, create a new one.', { date: moment(expires_at) })}</p>
    <div className="dialog-actions"><Button variant="primary" onClick={close}>{t('Done')}</Button></div>
  </Dialog>
}

type Task = 'invite' | 'unlink' | 'edit' | 'delete'

function StaffRow({ staff, busy, ask }: { staff: Staff; busy: boolean; ask: (task: Task) => void }) {
  const t = useT()
  const moment = useMoment()
  const { nickname, account_type: type, telegram_linked: linked, invite_expires_at: expires } = staff
  // An account somebody has used is only handed over again by unlinking it.
  const used = linked || staff.verified
  const state = linked ? t('Telegram is linked')
    : expires && new Date(expires) > new Date() ? t('Waiting for the first sign-in. The link works until {date}.', { date: moment(expires) })
      : used ? t('Telegram is not linked. To give this person a new link, press “Telegram lost”.')
        : t('Telegram is not linked and there is no working link. Create a new one.')
  const button = (task: Task, label: string) => <Button variant={task === 'delete' || task === 'unlink' ? 'danger' : 'secondary'} disabled={busy}
    aria-label={`${label}: ${nickname}`} onClick={() => ask(task)}>{label}</Button>
  return <Row icon={icons[type]} title={nickname} detail={<>{[t(staffLabels[type]), [staff.name, staff.surname].filter(Boolean).join(' ')].filter(Boolean).join(' · ')}<br />{state}</>}>
    {/* A linked account needs no link; replacing its Telegram is the separate, louder action. */}
    {used ? button('unlink', t('Telegram lost')) : button('invite', t('New link'))}
    {button('edit', t('Edit name'))}
    {button('delete', t('Delete the account'))}
  </Row>
}

/** Accounts for people without a School 21 login. */
export function StaffAccounts({ account }: { account: string }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, filterKeys)
  const list = useResource<CursorPage<Staff>>(apiPath('/admin/staff', filters, after), account)
  const action = useAction()
  const [creating, setCreating] = useState(false)
  const [asked, setAsked] = useState<{ staff: Staff; task: Task }>()
  const [issued, setIssued] = useState<Issued>()
  const [deleted, setDeleted] = useState('')
  const close = () => setAsked(undefined)

  function invite(staff: Staff, reason: string, unlink: boolean) {
    close()
    setDeleted('')
    void action.run(async () => {
      const result = await api<Invite>(staffPath(staff.id, '/invite'), 'POST', { reason, unlink }, account)
      setIssued({ ...result, nickname: staff.nickname })
      list.reload()
    })
  }
  function remove(staff: Staff, reason: string) {
    close()
    setDeleted('')
    void action.run(async () => {
      await api(`/admin/students/${encodeURIComponent(staff.id)}/deletion`, 'POST', { reason, confirm: staff.nickname }, account)
      setDeleted(staff.nickname)
      list.reload()
    })
  }

  return <>
    <Panel className="staff-head" title={t('Staff accounts')} action={<Button variant="primary" icon={Plus} onClick={() => setCreating(true)}>{t('New staff account')}</Button>}>
      <p className="muted">{t('For people without a School 21 login. These accounts have no School 21 data and no admin rights.')}</p>
      <Form key={search} className="form manage-filters" submit={form => setSearch(writeQuery({ q: text(form, 'q'), type: text(form, 'type') }))}>
        <label className="manage-wide">{t('Search staff accounts')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} placeholder={t('Nickname or name')} /></label>
        <label>{t('Type')}<select name="type" defaultValue={filters.type}>
          <option value="">{t('All')}</option>
          {types.map(value => <option key={value} value={value}>{t(staffLabels[value])}</option>)}
        </select></label>
        <Button type="submit" variant="primary">{t('Search')}</Button>
      </Form>
    </Panel>
    {action.notice}
    {deleted && <p role="status">{t('Deletion of {nickname} is scheduled.', { nickname: deleted })} <a href="/admin/settings/deletions">{t('Deletion requests')}</a></p>}
    <Loaded resource={list}>{page => <>
      <Panel>{page.items.length
        ? <ul className="item-list staff-list">{page.items.map(staff => <StaffRow key={staff.id} staff={staff} busy={action.busy} ask={task => setAsked({ staff, task })} />)}</ul>
        : <Empty icon={Users} title={filters.q || filters.type ? t('No matching staff accounts') : t('No staff accounts yet')} />}</Panel>
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined}
        next={page.next ? () => setSearch(writeQuery(filters, [...after, page.next!])) : undefined} />
    </>}</Loaded>
    {creating && <CreateStaff account={account} close={() => setCreating(false)} created={result => { setCreating(false); setIssued(result); list.reload() }} />}
    {asked?.task === 'edit' && <EditStaff account={account} staff={asked.staff} close={close} saved={() => { close(); list.reload() }} />}
    {asked?.task === 'invite' && <ReasonDialog title={t('New link')} confirm={t('Create link')} close={close} submit={reason => invite(asked.staff, reason, false)}
      note={t('Create a new link for {nickname}? The previous link stops working.', { nickname: asked.staff.nickname })} />}
    {asked?.task === 'unlink' && <ReasonDialog title={t('Telegram lost')} confirm={t('Unlink Telegram and create a link')} close={close} submit={reason => invite(asked.staff, reason, true)}
      note={t('Only when {nickname} can no longer use the linked Telegram account. That Telegram is unlinked at once, passkeys are removed and every session of the account ends. Nobody can sign in until the new link is opened.', { nickname: asked.staff.nickname })}>
      <p className="notice">{t('Make sure the request really comes from this person: whoever opens the new link gets the account.')}</p>
    </ReasonDialog>}
    {asked?.task === 'delete' && <ReasonDialog title={t('Delete the account')} confirm={t('Delete in 7 days')} close={close} submit={reason => remove(asked.staff, reason)}
      note={t('The account is erased after 7 days. Its owner can sign in and cancel until then; no email is sent.')}>
      <label>{t('Type the nickname {nickname} to confirm', { nickname: asked.staff.nickname })}<input name="confirm" required pattern={asked.staff.nickname} title={asked.staff.nickname} autoComplete="off" autoCapitalize="none" spellCheck={false} /></label>
    </ReasonDialog>}
    {issued && <InviteResult issued={issued} close={() => setIssued(undefined)} />}
  </>
}
