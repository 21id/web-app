import { useRef, useState } from 'react'
import { Plus, Send, Users } from 'lucide-react'
import { api } from '../../api'
import { apiPath, decision, readQuery, writeQuery } from '../../api-admin'
import type { CursorPage, EventRow } from '../../api-admin'
import { Button, Checkbox, Dialog, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { CommunityLogo } from '../communities-logo'
import { CommunityPublication, VisibilityChip } from '../communities-publication'
import type { Publication, Visibility } from '../communities-publication'
import { CommunityGroupAssignments, CommunityGroupings, CommunityJoinLinks } from '../management-sections'
import { Managers } from './managers'
import { Failure, Form, Loaded, Log, Pager, ReasonDialog, useAction, useRefreshCounts, useResource, useSearchState, when, words } from './shared'

type Group = { id: string; title: string; role: string; opt_in?: boolean }
type ListedGroup = Group & { visibility: Visibility; logo_url: string | null }
type Groups = { rows: ListedGroup[]; former: Group[]; drafts: Group[]; next: string | null }
type Policy = {
  title: string
  description: string
  core_allowed: boolean
  intensive_allowed: boolean
  is_configured: boolean
  category?: string
  id_topic_id?: number
  moderation: Record<string, boolean> & { captcha_timeout?: number; warn_limit?: number; warn_action?: string }
}
type Details = Publication & {
  role: string
  settings: Policy
  managers: string[]
  automatic: string[]
  campus: Record<string, number>
  current: number
  former: number
  history: EventRow[]
}
type Suggestion = { id: string; user_id: string; nickname: string; title: string; link: string; note: string; created_at: string }
const base = '/admin/communities'
const flags = ['is_configured', 'core_allowed', 'intensive_allowed'] as const
const rules = ['anti_spam', 'anti_bots', 'delete_service_messages']
const warnActions = [['mute', 'Mute for one day'], ['kick', 'Remove from chat'], ['ban', 'Ban']] as const

function Choices({ values, value, change }: { values: string[]; value: string; change: (v: string) => void }) {
  const t = useT()
  return <div className="manage-actions">
    {values.map(v => <button key={v} type="button" aria-pressed={v === value} onClick={() => change(v)}>{t(words(v))}</button>)}
  </div>
}

function GroupDetail({ account, id, admin }: { account: string; id: string; admin: boolean }) {
  const t = useT()
  const confirm = useConfirm()
  const path = base + '/' + id
  const resource = useResource<Details>(path + '?scope=' + (admin ? 'global' : 'assigned'), account)
  const assigned = useResource<Details>(admin ? path + '?scope=assigned' : '', account)
  const state = useAction()
  const run = (url: string, body: unknown) => state.run(async () => {
    await api(url, 'POST', body, account)
    resource.reload()
  })
  const [audience, setAudience] = useState('current')
  const [action, setAction] = useState('warn')
  const [preview, setPreview] = useState<{ audience: string; confirmed_count: number; text: string }>()
  return <>
    <a className="text-button" href={admin ? base : '/communities/manage'}>← {t('Communities')}</a>
    <Loaded resource={resource}>{data => {
      const owner = data.role !== 'manager'
      const settings = data.settings
      const count = audience === 'current' ? data.current : data.former
      return <>
        <Panel title={settings.title} action={<span className="chip cap">{t(data.role)}</span>}>
          <div className="manage-metrics">
            {Object.entries(data.campus).map(([campus, n]) => <div key={campus}><strong>{n}</strong>{campus}</div>)}
            <div><strong>{data.current}</strong>{t('Reachable members')}</div>
            <div><strong>{data.former}</strong>{t('Former subscribers')}</div>
          </div>
        </Panel>
        <CommunityPublication account={account} id={id} title={settings.title} category={settings.category} saved={data} owner={owner} reload={resource.reload} />
        {state.notice}
        <Panel title={t('Community settings')}>
          <Form submit={f => void run(path + '/settings', {
            ...(owner ? {
              title: f.get('title'),
              description: f.get('description'),
              id_topic_id: Number(f.get('topic')) || null,
              ...Object.fromEntries(flags.map(k => [k, f.has(k)])),
            } : {}),
            ...(admin ? { category: f.get('category') } : {}),
            moderation: {
              ...Object.fromEntries([...rules, 'captcha'].map(k => [k, f.has(k)])),
              captcha_timeout: Number(f.get('captcha_timeout')) || 120,
              warn_limit: Number(f.get('warn_limit')) || 3,
              warn_action: f.get('warn_action'),
            },
          })}>
            {owner && <>
              <label>{t('Title')}<input required name="title" defaultValue={settings.title} /></label>
              <label>{t('Description')}<textarea name="description" defaultValue={settings.description} /></label>
              <label>{t('ID topic number')}<input type="number" min="1" name="topic" defaultValue={settings.id_topic_id || ''} /></label>
              {flags.map(k => <Checkbox key={k} name={k} defaultChecked={settings[k]}>{t(words(k))}</Checkbox>)}
            </>}
            {admin && <label>{t('Category')}<input name="category" defaultValue={settings.category || ''} maxLength={80} /></label>}
            {rules.map(k => <Checkbox key={k} name={k} defaultChecked={settings.moderation[k]}>{t(words(k))}</Checkbox>)}
            <h3>{t('Join check')}</h3>
            <Checkbox name="captcha" defaultChecked={settings.moderation.captcha}>{t('Ask new members to press the right button')}</Checkbox>
            <label>{t('Seconds to answer')}<input name="captcha_timeout" type="number" min={30} max={600} defaultValue={settings.moderation.captcha_timeout ?? 120} /></label>
            <h3>{t('Warnings')}</h3>
            <label>{t('Warning limit')}<input name="warn_limit" type="number" min={1} max={20} defaultValue={settings.moderation.warn_limit ?? 3} /></label>
            <label>{t('At the limit')}<select name="warn_action" defaultValue={settings.moderation.warn_action ?? 'mute'}>{warnActions.map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}</select></label>
            <Button disabled={state.busy} type="submit" variant="primary">{t('Save settings')}</Button>
          </Form>
          <CommunityGroupAssignments key={account + '/' + id + '/' + admin} account={account} community={id} scope={admin ? 'global' : 'assigned'} />
          {owner && <Managers names={data.managers} busy={state.busy} run={run} path={path + '/manager'} />}
          {data.automatic.length > 0 && <p>{t('Telegram administrators')} · {data.automatic.join(', ')}</p>}
        </Panel>
        {(admin ? assigned.data?.role : data.role) === 'owner' && <CommunityJoinLinks key={account + '/' + id} account={account} community={id} />}
        <Panel title={t('Moderation')}>
          <Form submit={f => {
            const member = String(f.get('nickname'))
            const body = {
              action,
              nickname: member,
              reason: f.get('reason'),
              duration_seconds: Number(f.get('duration')) || 3600,
              permissions: f.getAll('permissions'),
            }
            const moderate = () => { void run(path + '/moderate', body) }
            if (['ban', 'demote'].includes(action)) confirm.ask(t(action === 'ban' ? 'Ban {name}?' : 'Demote {name}?', { name: member }), moderate)
            else moderate()
          }}>
            <Choices values={['warn', 'mute', 'unmute', 'ban', 'unban', ...(owner ? ['promote', 'demote'] : [])]} value={action} change={setAction} />
            <label>{t('Member')}<input required name="nickname" placeholder={t('Nickname or @username')} /></label>
            {action === 'mute' && <label>{t('Duration in seconds')}<input name="duration" type="number" defaultValue={3600} min={60} /></label>}
            {action === 'promote' && ['delete_messages', 'restrict_members', 'invite_users', 'pin_messages', 'manage_topics'].map(k => <Checkbox key={k} name="permissions" value={'can_' + k}>{t(words(k))}</Checkbox>)}
            <label>{t('Reason')}<input required minLength={2} name="reason" /></label>
            <Button type="submit" disabled={state.busy}>{t('Queue action: {action}', { action: t(action) })}</Button>
          </Form>
        </Panel>
        <Panel title={t('Announcement')}>
          <Form submit={f => setPreview({ audience, confirmed_count: count, text: String(f.get('text')) })}>
            <Choices values={['current', 'former']} value={audience} change={setAudience} />
            <p>{audience === 'former'
              ? t('{count} former members who opted in can receive this message.', { count })
              : t('{count} current members can receive this message.', { count })}</p>
            <textarea required aria-label={t('Announcement')} placeholder={t('Write your announcement')} maxLength={3000} name="text" />
            <Button disabled={!count} type="submit">{t('Review message')}</Button>
          </Form>
        </Panel>
        <Panel title={t('Membership and moderation history')}><Log rows={data.history} /></Panel>
      </>
    }}</Loaded>
    {confirm.dialog}
    {preview && <Dialog title={t('Confirm announcement')} close={() => setPreview(undefined)}>
      <p>{preview.text}</p>
      <Button icon={Send} disabled={state.busy} onClick={() => { void run(path + '/announce', preview); setPreview(undefined) }}>
        {preview.audience === 'former'
          ? t('Send to {count} former members', { count: preview.confirmed_count })
          : t('Send to {count} current members', { count: preview.confirmed_count })}
      </Button>
    </Dialog>}
  </>
}

function Suggestions({ account }: { account: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [after, setAfter] = useState<string[]>([])
  const resource = useResource<CursorPage<Suggestion>>(apiPath('/admin/community-suggestions', { status: 'pending' }, after), account)
  const state = useAction()
  const [rejecting, setRejecting] = useState('')
  const confirm = useConfirm()
  const decide = (id: string, choice: 'approve' | 'reject', reason = '') => {
    const body = decision(choice, reason)
    if (!body) return
    setRejecting('')
    void state.run(async () => {
      await api(`/admin/community-suggestions/${encodeURIComponent(id)}`, 'POST', { decision: choice, ...body }, account)
      resource.reload()
      refresh()
    })
  }
  return <Panel title={t('Suggested communities')}>
    {state.notice}
    <Loaded resource={resource}>{page => <>
      {page.items.map(row => <div className="manage-block" key={row.id}>
        <h3>{row.title}</h3>
        <p>{/^https:\/\//i.test(row.link) ? <a className="text-button" href={row.link} target="_blank" rel="noopener noreferrer">{row.link}</a> : row.link}</p>
        {row.note && <p>{row.note}</p>}
        <p className="muted"><a className="text-button" href={`/admin/students/${encodeURIComponent(row.user_id)}`}>{row.nickname}</a> · {when(row.created_at)}</p>
        <div className="manage-actions">
          <Button variant="primary" disabled={state.busy} onClick={() => confirm.ask(t('Approve the suggestion “{name}”?', { name: row.title }), () => decide(row.id, 'approve'))}><span className="cap">{t('approve')}</span></Button>
          <Button variant="danger" disabled={state.busy} onClick={() => setRejecting(row.id)}><span className="cap">{t('reject')}</span></Button>
        </div>
      </div>)}
      {!page.items.length && <p className="muted">{t('No suggestions waiting.')}</p>}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
    {rejecting && <ReasonDialog title={t('Reject suggestion')} confirm={t('reject')} close={() => setRejecting('')} submit={reason => decide(rejecting, 'reject', reason)} />}
    {confirm.dialog}
  </Panel>
}

function CommunityList({ account, admin }: { account: string; admin: boolean }) {
  const t = useT()
  const [search, setSearch] = useSearchState()
  const { filters, after } = readQuery(search, ['q'])
  const resource = useResource<Groups>(apiPath(base, { scope: admin ? 'global' : 'assigned', ...filters }, after), account)
  const [url, setUrl] = useState('')
  const creating = useRef(false)
  const [waiting, setWaiting] = useState(false)
  const [error, setError] = useState<unknown>()
  const subscription = useAction()
  async function create(path: string, body: unknown) {
    if (creating.current) return
    creating.current = true
    setWaiting(true)
    try {
      setError(undefined)
      setUrl((await api<{ url: string }>(path, 'POST', body, account)).url)
      resource.reload()
    } catch (e) {
      setError(e)
    } finally {
      creating.current = false
      setWaiting(false)
    }
  }
  return <>
    <Form key={search} className="form manage-filters" submit={f => setSearch(writeQuery({ q: String(f.get('q') || '').trim() }))}>
      <label className="manage-wide">{t('Search communities')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} /></label>
      <Button type="submit">{t('Search')}</Button>
    </Form>
    <Loaded resource={resource}>{data => <>
      {!data.rows.length && <Panel><Empty icon={Users} title={filters.q ? t('No communities match your search.') : admin ? t('No communities yet') : t('No communities to manage')} /></Panel>}
      {data.rows.length > 0 && <div className="table-wrap"><table className="data-table">
        <thead><tr><th>{t('Community')}</th><th>{t('Visibility')}</th><th>{t('Role')}</th></tr></thead>
        <tbody>{data.rows.map(r => <tr key={r.id}>
          <td><a className="row-link" href={(admin ? base : '/communities/manage') + '/' + encodeURIComponent(r.id)}><CommunityLogo title={r.title} url={r.logo_url} /><span>{r.title}</span></a></td>
          <td><VisibilityChip visibility={r.visibility} /></td>
          <td><span className="chip cap">{t(r.role)}</span></td>
        </tr>)}</tbody>
      </table></div>}
      <Pager previous={after.length ? () => setSearch(writeQuery(filters, after.slice(0, -1))) : undefined} next={data.next ? () => setSearch(writeQuery(filters, [...after, data.next!])) : undefined} />
      {!admin && <Panel title={t('Connect a Telegram group')}>
        <Form submit={f => void create(base, { title: f.get('title') })}>
          <p className="muted">{t('Create a community, then choose a group you own in Telegram. Review the bot’s permissions before adding it.')}</p>
          <p className="muted">{t('A new community is private. Once the group is connected, open it here to add a link and a logo or to make it public.')}</p>
          <label>{t('Community name')}<input required name="title" maxLength={100} /></label>
          <Button disabled={waiting} icon={Plus} type="submit" variant="primary">{t('Create community')}</Button>
          {url && <a className="button secondary" href={url} rel="noreferrer" target="_blank">{t('Choose group in Telegram')} ↗</a>}
          {error !== undefined && <Failure error={error} />}
        </Form>
        {data.drafts.map(r => <Button disabled={waiting} key={r.id} onClick={() => void create(base + '/' + r.id + '/attach', {})}>{t('Attach {title}', { title: r.title })}</Button>)}
      </Panel>}
      {!admin && subscription.notice}
      {!admin && data.former.map(r => <Panel key={r.id} title={r.title}>
        <p>{t('Announcements after leaving')}</p>
        <Button disabled={subscription.busy} onClick={() => void subscription.run(async () => {
          await api(base + '/' + r.id + '/subscription', 'POST', { enabled: !r.opt_in }, account)
          resource.reload()
        })}>{r.opt_in ? t('Unsubscribe') : t('Opt in')}</Button>
      </Panel>)}
    </>}</Loaded>
  </>
}

export function Communities({ account, admin, id }: { account: string; admin: boolean; id?: string }) {
  if (id) return <GroupDetail key={account + '/' + id + '/' + admin} account={account} id={id} admin={admin} />
  return <>
    <CommunityList account={account} admin={admin} />
    {admin && <Suggestions account={account} />}
    {admin && <CommunityGroupings account={account} />}
  </>
}
