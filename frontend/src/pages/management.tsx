import { useState, useEffect, useRef } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AppWindow, ArrowRight, BadgeCheck, Contact, CreditCard, History, Plus, Send, Settings, ShieldCheck, Users } from 'lucide-react'
import { api } from '../api'
import type { Application, Student } from '../api'
import type { ManagementRoute } from '../management-routes'
import { Avatar, Button, Checkbox, Dialog, Empty, ErrorMessage, Heading, Panel } from '../components/ui'
import { CampusTribes, CommunityGroupings, CommunityJoinLinks } from './management-sections'
import { IssuanceAdmin } from './issuance-admin'
import { AppNotificationReview } from './app-notification-settings'
import './management.css'

type EventRow = {
  sent_count?: number
  failed_count?: number
  error?: string
  event?: string
  action?: string
  target?: string
  status?: string
  outcome?: string
  at?: string
  created_at?: string
  method?: string
  fail_reason?: string
  delivered?: boolean
  actor?: string
}
type Action = (url: string, body?: unknown) => Promise<boolean>
function usePanel<T>(path: string, account: string) {
  const [record, setRecord] = useState<{ path: string; value: T }>()
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let active = true
    if (path)
      void api<T>(path, 'GET', undefined, account)
        .then((value) => {
          if (active) setRecord({ path, value })
        })
        .catch((e) => {
          if (active) setError(e.message)
        })
    return () => {
      active = false
    }
  }, [path, account, revision])
  const run: Action = async (url, body = {}) => {
    if (busy) return false
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await api(url, 'POST', body, account)
      setRevision((v) => v + 1)
      setMessage('Saved')
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }
  return {
    refresh: () => setRevision((v) => v + 1),
    data: record?.path === path ? record?.value : undefined,
    revision,
    run,
    busy,
    notice: (
      <>
        <ErrorMessage>{error}</ErrorMessage>
        {message && (
          <span className="chip verified" role="status">
            {message}
          </span>
        )}
      </>
    ),
  }
}

function Log({ rows }: { rows: EventRow[] }) {
  return (
    <div className="manage-log">
      {rows.length ? (
        rows.map((e, i) => (
          <div key={i}>
            <span>
              {[
                e.event || e.action || e.method,
                e.target,
                e.actor && 'by ' + e.actor,
                e.status || e.outcome,
                e.error,
                e.sent_count != null ? e.sent_count + ' sent' : '',
                e.failed_count != null ? e.failed_count + ' failed' : '',
                e.fail_reason,
                e.delivered === true ? 'Delivered' : '',
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
            <small>{new Date(e.at || e.created_at || '').toLocaleString()}</small>
          </div>
        ))
      ) : (
        <p className="muted">No activity yet.</p>
      )}
    </div>
  )
}
function Form({ children, submit }: { children: ReactNode; submit: (form: FormData) => void }) {
  return (
    <form
      className="form"
      onSubmit={(e: FormEvent<HTMLFormElement>) => {
        e.preventDefault()
        submit(new FormData(e.currentTarget))
      }}
    >
      {children}
    </form>
  )
}
function Choices({ values, value, change }: { values: string[]; value: string; change: (v: string) => void }) {
  return (
    <div className="manage-actions">
      {values.map((v) => (
        <button key={v} type="button" aria-pressed={v === value} onClick={() => change(v)}>
          {v}
        </button>
      ))}
    </div>
  )
}
function Managers({ names, run, path }: { names: string[]; run: Action; path: string }) {
  return (
    <div className="manage-block">
      <h3>Managers</h3>
      {names.map((n) => (
        <div className="manage-line" key={n}>
          {n}
          <Button onClick={() => void run(path, { nickname: n, remove: true })}>Remove</Button>
        </div>
      ))}
      <Form submit={(f) => void run(path, { nickname: f.get('nickname') })}>
        <label>
          School nickname or @Telegram username
          <input required name="nickname" maxLength={33} />
        </label>
        <Button type="submit" icon={Plus}>
          Assign manager
        </Button>
      </Form>
    </div>
  )
}
type Group = { id: string; title: string; role: string; opt_in?: boolean }
type Groups = { rows: Group[]; former: Group[]; drafts: Group[] }
type Policy = {
  title: string
  description: string
  is_public: boolean
  core_allowed: boolean
  intensive_allowed: boolean
  is_configured: boolean
  listed?: boolean
  category?: string
  public_url?: string
  id_topic_id?: number
  moderation: Record<string, boolean>
}
type Details = {
  role: string
  settings: Policy
  managers: string[]
  automatic: string[]
  campus: Record<string, number>
  current: number
  former: number
  history: EventRow[]
}
const base = '/admin/communities'
const flags = ['is_public', 'is_configured', 'core_allowed', 'intensive_allowed'] as const
const rules = ['anti_spam', 'anti_bots', 'delete_service_messages']
function GroupDetail({ account, id, admin }: { account: string; id: string; admin: boolean }) {
  const path = base + '/' + id
  const { data, run, notice, busy } = usePanel<Details>(path + '?scope=' + (admin ? 'global' : 'assigned'), account)
  const { data: assigned } = usePanel<Details>(admin ? path + '?scope=assigned' : '', account)
  const [audience, setAudience] = useState('current')
  const [action, setAction] = useState('warn')
  const [preview, setPreview] = useState<{ audience: string; confirmed_count: number; text: string }>()
  if (!data) return notice
  const owner = data.role !== 'manager'
  const settings = data.settings
  const count = audience === 'current' ? data.current : data.former
  return (
    <>
      <a className="text-button" href={admin ? base : '/communities'}>
        ← Communities
      </a>
      <Panel title={settings.title} action={<span className="chip">{data.role}</span>}>
        <div className="manage-metrics">
          {Object.entries(data.campus).map(([campus, n]) => (
            <div key={campus}>
              <strong>{n}</strong>
              {campus}
            </div>
          ))}
          <div>
            <strong>{data.current}</strong>Reachable members
          </div>
          <div>
            <strong>{data.former}</strong>Former subscribers
          </div>
        </div>
      </Panel>
      {notice}
      <Panel title="Community settings">
        <Form
          submit={(f) =>
            void run(path + '/settings', {
              ...(owner
                ? {
                    title: f.get('title'),
                    description: f.get('description'),
                    id_topic_id: Number(f.get('topic')) || null,
                    ...Object.fromEntries(flags.map((k) => [k, f.has(k)])),
                  }
                : {}),
              ...(admin ? { listed: f.has('listed'), category: f.get('category'), public_url: f.get('public_url') } : {}),
              moderation: Object.fromEntries(rules.map((k) => [k, f.has(k)])),
            })
          }
        >
          {owner && (
            <>
              <label>
                Title
                <input required name="title" defaultValue={settings.title} />
              </label>
              <label>
                Description
                <textarea name="description" defaultValue={settings.description} />
              </label>
              <label>
                ID topic number
                <input type="number" min="1" name="topic" defaultValue={settings.id_topic_id || ''} />
              </label>
              {flags.map((k) => (
                <Checkbox key={k} name={k} defaultChecked={settings[k]}>
                  {k.replaceAll('_', ' ')}
                </Checkbox>
              ))}
            </>
          )}
          {admin && <>
            <h3>Useful links publication</h3>
            <Checkbox name="listed" defaultChecked={settings.listed}>Publish in useful links</Checkbox>
            <label>Category<input name="category" defaultValue={settings.category || ''} maxLength={80} /></label>
            <label>Public Telegram URL<input name="public_url" type="url" pattern="https://t\.me/[A-Za-z][A-Za-z0-9_]{3,31}" defaultValue={settings.public_url || ''} placeholder="https://t.me/community" /></label>
            <p className="muted">Only public Telegram usernames are supported. Never publish private invitation links.</p>
          </>}
          {rules.map((k) => (
            <Checkbox key={k} name={k} defaultChecked={settings.moderation[k]}>
              {k.replaceAll('_', ' ')}
            </Checkbox>
          ))}
          <Button disabled={busy} type="submit" variant="primary">
            Save settings
          </Button>
        </Form>
        {owner && <Managers names={data.managers} run={run} path={path + '/manager'} />}
        {data.automatic.length > 0 && <p>Telegram administrators · {data.automatic.join(', ')}</p>}
      </Panel>
      {(admin ? assigned?.role : data.role) === 'owner' && <CommunityJoinLinks key={account + '/' + id} account={account} community={id} />}
      <Panel title="Moderation">
        <Form
          submit={(f) =>
            void run(path + '/moderate', {
              action,
              nickname: f.get('nickname'),
              reason: f.get('reason'),
              duration_seconds: Number(f.get('duration')) || 3600,
              permissions: f.getAll('permissions'),
            })
          }
        >
          <Choices
            values={['warn', 'mute', 'unmute', 'ban', 'unban', ...(owner ? ['promote', 'demote'] : [])]}
            value={action}
            change={setAction}
          />
          <label>
            Member
            <input required name="nickname" placeholder="Nickname or @username" />
          </label>
          {action === 'mute' && (
            <label>
              Duration in seconds
              <input name="duration" type="number" defaultValue={3600} min={60} />
            </label>
          )}
          {action === 'promote' &&
            ['delete_messages', 'restrict_members', 'invite_users', 'pin_messages', 'manage_topics'].map((k) => (
              <Checkbox key={k} name="permissions" value={'can_' + k}>
                {k.replaceAll('_', ' ')}
              </Checkbox>
            ))}
          <label>
            Reason
            <input required minLength={2} name="reason" />
          </label>
          <Button type="submit" disabled={busy}>
            Queue {action}
          </Button>
        </Form>
      </Panel>
      <Panel title="Announcement">
        <Form submit={(f) => setPreview({ audience, confirmed_count: count, text: String(f.get('text')) })}>
          <Choices values={['current', 'former']} value={audience} change={setAudience} />
          <p>
            {count} {audience === 'former' ? 'former members who opted in' : 'current members'} can receive this
            message.
          </p>
          <textarea
            required
            aria-label="Announcement"
            placeholder="Write your announcement"
            maxLength={3000}
            name="text"
          />
          <Button disabled={!count} type="submit">
            Review message
          </Button>
        </Form>
      </Panel>
      {preview && (
        <Dialog title="Confirm announcement" close={() => setPreview(undefined)}>
          <p>{preview.text}</p>
          <Button
            icon={Send}
            disabled={busy}
            onClick={() => {
              void run(path + '/announce', preview)
              setPreview(undefined)
            }}
          >
            Send to {preview.confirmed_count} {preview.audience} members
          </Button>
        </Dialog>
      )}
      <Panel title="Membership and moderation history">
        <Log rows={data.history} />
      </Panel>
    </>
  )
}

function Communities({ account, admin }: { account: string; admin: boolean }) {
  const { data, run, notice, refresh } = usePanel<Groups>(base + '?scope=' + (admin ? 'global' : 'assigned'), account)
  const [url, setUrl] = useState('')
  const creating = useRef(false)
  const [waiting, setWaiting] = useState(false)
  const [error, setError] = useState('')
  async function create(path: string, body: unknown) {
    if (creating.current) return
    creating.current = true
    setWaiting(true)
    try {
      setError('')
      setUrl((await api<{ url: string }>(path, 'POST', body, account)).url)
      refresh()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      creating.current = false
      setWaiting(false)
    }
  }
  return (
    <>
      {notice}
      {data?.rows.length === 0 && (
        <Panel><Empty icon={Users} title={admin ? 'No communities yet' : 'No communities to manage'} /></Panel>
      )}
      {data?.rows.map((r) => (
        <ResourceLink key={r.id} href={(admin ? base : '/communities') + '/' + encodeURIComponent(r.id)}
          icon={Users} title={r.title} badge={r.role} />
      ))}
      {!admin && <Panel title="Connect a Telegram group">
        <Form submit={(f) => void create(base, { title: f.get('title') })}>
          <p className="muted">
            Create a community, then choose a group you own in Telegram. Review the bot’s permissions before adding
            it.
          </p>
          <label>
            Community name
            <input required name="title" maxLength={100} />
          </label>
          <Button disabled={waiting} icon={Plus} type="submit" variant="primary">
            Create community
          </Button>
          {url && (
            <a className="button secondary" href={url} rel="noreferrer" target="_blank">
              Choose group in Telegram ↗
            </a>
          )}
          <ErrorMessage>{error}</ErrorMessage>
        </Form>
        {data?.drafts.map((r) => (
          <Button disabled={waiting} key={r.id} onClick={() => void create(base + '/' + r.id + '/attach', {})}>
            Attach {r.title}
          </Button>
        ))}
      </Panel>}
      {!admin && data?.former.map((r) => (
        <Panel key={r.id} title={r.title}>
          <p>Announcements after leaving</p>
          <Button onClick={() => void run(base + '/' + r.id + '/subscription', { enabled: !r.opt_in })}>
            {r.opt_in ? 'Unsubscribe' : 'Opt in'}
          </Button>
        </Panel>
      ))}
    </>
  )
}

type Person = {
  id: string
  nickname: string
  photo: string
  verified: boolean
  name: string
  surname: string
  campus: string
  personal_email: string
  phone_number: string
  memberships: string[]
  telegram_id: number | null
}
type Activity = {
  pending: { method: string; expires_at: string }[]
  attempts: EventRow[]
  events: EventRow[]
  migration: boolean
}
function StudentDetail({ account, student }: { account: string; student: Person }) {
  const path = '/admin/students/' + student.id
  const { data, run, notice, busy } = usePanel<Activity>(path, account)
  const [action, setAction] = useState('cancel_auth')
  return (
    <div className="manage-block">
      <p>
        {[student.personal_email, student.phone_number, student.telegram_id && 'Telegram ' + student.telegram_id]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <p>{student.memberships.join(' · ') || 'No community memberships'}</p>
      <Form
        submit={(f) => {
          if (window.confirm('Confirm ' + action.replaceAll('_', ' ') + ' for ' + student.nickname + '?'))
            void run(path, {
              action,
              reason: f.get('reason'),
              telegram_id: f.get('telegram') ? Number(f.get('telegram')) : null,
            }).then((ok) => {
              if (ok && ['telegram', 'verify', 'invalidate'].includes(action)) location.reload()
            })
        }}
      >
        <Choices
          values={['cancel_auth', 'cancel_migration', 'telegram', student.verified ? 'invalidate' : 'verify']}
          value={action}
          change={setAction}
        />
        {action === 'telegram' && (
          <label>
            Telegram ID, leave empty to unlink
            <input
              name="telegram"
              inputMode="numeric"
              pattern="[1-9][0-9]*"
              defaultValue={student.telegram_id || ''}
            />
          </label>
        )}
        <label>
          Audit reason
          <input name="reason" required minLength={4} maxLength={240} />
        </label>
        <Button type="submit" disabled={busy}>
          Review action
        </Button>
      </Form>
      {notice}
      {data && (
        <>
          {data.migration && <strong>Migration pending</strong>}
          {data.pending.map((r) => (
            <p key={r.expires_at}>
              {r.method} pending until {new Date(r.expires_at).toLocaleString()}
            </p>
          ))}
          <h3>Login attempts and activity</h3>
          <Log rows={[...data.attempts, ...data.events]} />
        </>
      )}
    </div>
  )
}
function Directory({ account }: { account: string }) {
  const [query, setQuery] = useState('')
  const [after, setAfter] = useState('')
  const [selected, setSelected] = useState('')
  const { data, notice } = usePanel<Person[]>(
    '/admin/students?q=' + encodeURIComponent(query) + '&after=' + after,
    account,
  )
  return (
    <>
      <Panel title="Find a student">
        <Form
          submit={(f) => {
            setQuery(String(f.get('q')))
            setAfter('')
          }}
        >
          <input aria-label="Search students" name="q" placeholder="Nickname, name, Telegram username or ID" />
          <Button type="submit">Search</Button>
        </Form>
      </Panel>
      {notice}
      {data?.map((s) => (
        <Panel key={s.id}>
          <button
            type="button"
            className="manage-link"
            aria-expanded={selected === s.id}
            onClick={() => setSelected(selected === s.id ? '' : s.id)}
          >
            <Avatar url={s.photo} nickname={s.nickname} />
            <strong>
              {s.nickname}
              <small>{[s.name, s.surname, s.campus].join(' ')}</small>
            </strong>
            {s.verified && <BadgeCheck size={18} />}
            <ArrowRight size={18} />
          </button>
          {selected === s.id && <StudentDetail student={s} account={account} />}
        </Panel>
      ))}
      {data?.length === 0 && <p>No matching students.</p>}
      {after && <Button onClick={() => setAfter('')}>First page</Button>}
      {data?.length === 40 && <Button onClick={() => setAfter(data[39].id)}>Next page</Button>}
    </>
  )
}

type ManagedApp = Application & { owner: boolean; managers: string[]; activity: EventRow[]; change?: Application }
function AppManagement({ student, admin, id }: { student: Student; admin: boolean; id?: string }) {
  const base = '/admin/apps'
  const home = admin ? base : '/apps/manage'
  const { data, run, notice, busy } = usePanel<ManagedApp[] | ManagedApp>(
    base + (id ? '/' + id : '') + '?scope=' + (admin ? 'global' : 'assigned'), student.id,
  )
  if (!id) return (
    <>
      {!admin && <div><a className="button primary" href="/apps/new">Create an app</a></div>}
      {notice}
      {Array.isArray(data) && (data.length ? data.map((a) => (
        <ResourceLink key={a.id} href={home + '/' + encodeURIComponent(a.id)} icon={AppWindow}
          title={a.name} description={a.domain} badge={a.status} />
      )) : <Panel><Empty icon={AppWindow} title={admin ? 'No applications yet' : 'No applications to manage'} /></Panel>)}
    </>
  )

  const a = Array.isArray(data) ? undefined : data
  if (!a) return <>{notice}<a className="text-button" href={home}>← Applications</a></>
  const path = '/admin/apps/' + a.id
  const actions =
    a.status === 'pending'
      ? ['approve', 'reject']
      : a.status === 'suspended'
        ? ['restore']
        : a.status === 'approved'
          ? ['suspend', 'reviewed', 'unreviewed', ...(a.change ? ['accept-change', 'reject-change'] : [])]
          : a.status === 'approving'
            ? ['approve']
            : []
  return (
    <>
      <a className="text-button" href={home}>← Applications</a>
      {notice}
      <Panel title={a.name} action={<span className="chip">{a.status}</span>}>
        <div className="manage-block">
          <p>{a.description}</p>
          <p>Website · {a.url}</p>
          <p>Callback · {a.redirect_uri}</p>
          <p>{a.scopes?.join(' · ')}</p>
          <p>
            {a.hosting ? 'Hosting requested. ' : ''}
            {a.subdomain && a.subdomain + '.21id.uz'}
          </p>
          <p>
            Public client ID · <code>{a.client_id || 'Pending'}</code>
          </p>
          <p className="muted">Uses authorization code with PKCE. No shared client secret is needed.</p>
          {(a.owner || student.apps.some((s) => s.id === a.id)) && (
            <a href={'/apps/' + a.id} className="button secondary">
              Developer tools
            </a>
          )}
          {a.change && (
            <section className="manage-block">
              <h3>Requested changes</h3>
              {Object.entries(a.change).map(([k, v]) => (
                <p key={k}>
                  {k} · {String(v)}
                </p>
              ))}
            </section>
          )}
          {admin && (
            <div className="manage-actions">
              {actions.map((action) => (
                <Button
                  disabled={busy}
                  key={action}
                  onClick={() => {
                    if (window.confirm(action + ' · ' + a.name + '?')) void run(path + '/' + action)
                  }}
                >
                  {action.replaceAll('-', ' ')}
                </Button>
              ))}
            </div>
          )}
          {(admin || a.owner) && <Managers names={a.managers} run={run} path={path + '/manager'} />}
          {a.status === 'approved' && (
            <details>
              <summary>Request an edit</summary>
              <Form
                submit={(f) =>
                  void run(path + '/change', {
                    ...Object.fromEntries(f),
                    scopes: String(f.get('scopes')).trim().split(/\s+/),
                    hosting: a.hosting ?? false,
                    subdomain: a.subdomain || '',
                  })
                }
              >
                {(['name', 'description', 'url', 'domain', 'redirect_uri', 'scopes'] as const).map((k) => (
                  <label key={k}>
                    {k.replaceAll('_', ' ')}
                    <input required name={k} defaultValue={k === 'scopes' ? a.scopes?.join(' ') : a[k]} />
                  </label>
                ))}
                <Button type="submit">Submit for review</Button>
              </Form>
            </details>
          )}
          <h3>Recent authentications</h3>
          <Log rows={a.activity} />
        </div>
      </Panel>
    </>
  )
}

type Printed = {
  name: string
  surname: string
  nickname: string
  student_id: string
  document: string
  campus: string
  photo_url: string
}
type Card = {
  details: Printed
  id: string
  document?: string
  technology: string
  uid?: string
  status: string
  provisioned: boolean
  history: EventRow[]
  issued_at?: string
  activated_at?: string
}
type Registry = { preview: Printed; version: string; rows: Card[] }
function PrintPreview({ details: d }: { details: Printed }) {
  return (
    <div className="print-preview">
      {d.photo_url ? <img src={d.photo_url} alt="Approved print portrait" /> : <Contact size={48} />}
      <div>
        <strong>
          {d.name} {d.surname}
        </strong>
        <p>
          {d.nickname} · {d.campus}
        </p>
        <p>
          {d.student_id}{d.document && ` · ${d.document}`}
        </p>
      </div>
    </div>
  )
}
export function PhysicalCards({ account, admin = false }: { account: string; admin?: boolean }) {
  const { data, run, notice, busy } = usePanel<Registry>('/physical?admin=' + admin, account)
  const [consent, setConsent] = useState(false)
  const [selected, setSelected] = useState('')
  const canApply = data && !data.rows.some((c) => !['revoked', 'rejected'].includes(c.status))
  return (
    <>
      {!admin && <Heading title="Physical card" subtitle="21ID Classic · MIFARE Ultralight C" />}
      {notice}
      {!admin && canApply && (
        <Panel title="Review your print details">
          <PrintPreview details={data.preview} />
          {data.preview.photo_url && data.preview.name && data.preview.surname && data.preview.student_id ? (
            <div className="manage-block">
              <Checkbox checked={consent} onChange={(e) => setConsent(e.target.checked)}>
                I approve this photograph and these personal details for printing.
              </Checkbox>
              <Button
                variant="primary"
                disabled={busy || !consent}
                onClick={() =>
                  void run('/physical', { approve: true, version: data.version, card_type: '21ID Original' })
                }
              >
                Apply for 21ID Classic
              </Button>
            </div>
          ) : (
            <p>
              Save a photo and full name in{' '}
              <a className="text-button" href="/">
                Profile
              </a>{' '}
              and issue your{' '}
              <a className="text-button" href="/card">
                digital card
              </a>{' '}
              first.
            </p>
          )}
        </Panel>
      )}
      {admin && data?.rows.length === 0 && (
        <Panel title="Card registry">
          <p>No physical card applications yet.</p>
        </Panel>
      )}
      {data?.rows.map((card) => {
        const path = '/physical/' + card.id
        const actions: Record<string, string[]> = {
          submitted: ['approve', 'reject'],
          approved: ['produce', 'revoke'],
          production: [card.provisioned ? 'issue' : 'provision', 'revoke'],
          issued: ['activate', 'revoke', 'replace'],
          active: ['revoke', 'replace'],
        }
        return (
          <Panel key={card.id}>
            <button className="manage-link" onClick={() => setSelected(selected === card.id ? '' : card.id)}>
              <CreditCard />
              <strong>
                {card.details.nickname}
                <small>{card.document ? `21ID Classic · ${card.document}` : '21ID Classic'}</small>
              </strong>
              <span className="chip">{card.status}</span>
              <ArrowRight size={17} />
            </button>
            {selected === card.id && (
              <div className="manage-block">
                <PrintPreview details={card.details} />
                <p>
                  {card.technology} · {card.uid || 'UID pending'}
                </p>
                {card.issued_at && <p>Issued {new Date(card.issued_at).toLocaleString()}</p>}
                {card.activated_at && <p>Activated {new Date(card.activated_at).toLocaleString()}</p>}
                {admin && (
                  <div className="manage-actions">
                    {actions[card.status]?.map((a) =>
                      a === 'produce' ? (
                        <Form key={a} submit={(f) => void run(path, { action: a, uid: f.get('uid') })}>
                          <label>
                            Card UID
                            <input
                              required
                              name="uid"
                              pattern="04[0-9A-Fa-f]{12}"
                              placeholder="04 + 12 hex digits"
                            />
                          </label>
                          <Button disabled={busy} type="submit">
                            Start production
                          </Button>
                        </Form>
                      ) : (
                        <Button
                          disabled={busy}
                          key={a}
                          onClick={() => {
                            if (
                              window.confirm(
                                a === 'replace'
                                  ? 'Revoke this card and allow a new application?'
                                  : a + ' card for ' + card.details.nickname + '?',
                              )
                            )
                              void run(path, { action: a })
                          }}
                        >
                          {a}
                        </Button>
                      ),
                    )}
                  </div>
                )}
                <Log rows={card.history} />
              </div>
            )}
          </Panel>
        )
      })}
    </>
  )
}

function Audit({ account }: { account: string }) {
  const { data, notice } = usePanel<EventRow[]>('/admin/audit', account)
  return (
    <Panel title="Administrative actions">
      {notice}
      <Log rows={data || []} />
    </Panel>
  )
}

type Resource = {
  href: string
  title: string
  icon: typeof Users
  description?: string
  badge?: string
}

function ResourceLink({ href, title, icon: Icon, description, badge }: Resource) {
  return (
    <a className="management-resource" href={href}>
      <span className="tile-icon"><Icon size={20} aria-hidden /></span>
      <span className="management-copy"><strong>{title}</strong>{description && <small>{description}</small>}</span>
      {badge && <span className="chip">{badge}</span>}
      <ArrowRight className="management-arrow" size={17} aria-hidden />
    </a>
  )
}

const sections = [
  { href: '/admin/communities', title: 'Communities', icon: Users, description: 'Membership, moderation and Telegram group settings' },
  { href: '/admin/apps', title: 'Applications', icon: AppWindow, description: 'OAuth registrations, changes and security reviews' },
  { href: '/admin/settings', title: 'Settings', icon: Settings, description: 'Student directory and administrative audit' },
  { href: '/admin/cards', title: 'Student ID cards', icon: CreditCard, description: 'Applications, digital cards, paid series and physical fulfillment' },
]

type CardConfiguration = {
  campuses: { name: string; number: number; code: string }[]
  waves: { campus: string; wave: string; number: number }[]
  tribes: { campus: string; name: string; members: number }[]
}

function CardSettings({ account }: { account: string }) {
  const { data, notice, run, busy } = usePanel<CardConfiguration>('/admin/card-settings', account)
  return (
    <>
      {notice}
      {data && <>
        <Panel title="Campuses and waves">
          {data.campuses.length ? data.campuses.map(({ name, code, number }) => (
            <div className="manage-block" key={name}>
              <h3>{name} · {code} · {String(number).padStart(2, '0')}</h3>
              <dl className="management-pairs">
                {data.waves.filter((wave) => wave.campus === name).map((wave) => (
                  <div key={wave.wave}><dt>{wave.wave}</dt><dd>{String(wave.number).padStart(3, '0')}</dd></div>
                ))}
              </dl>
            </div>
          )) : <p className="muted">No campuses configured.</p>}
        </Panel>
        <Panel title="Configure a wave">
          <p className="muted">Use the campus and wave recorded by School 21. Campus codes and wave numbers are fixed once assigned.</p>
          <Form submit={(form) => void run('/admin/card-settings/waves', {
            campus: form.get('campus'),
            code: form.get('code'),
            wave: form.get('wave'),
            number: Number(form.get('number')),
          })}>
            <label>Campus<input list="configured-campuses" name="campus" required maxLength={80} /></label>
            <datalist id="configured-campuses">
              {data.campuses.map(({ name }) => <option key={name} value={name} />)}
            </datalist>
            <label>Campus code<input name="code" required pattern="[A-Z]{3}" maxLength={3} placeholder="TAS" /></label>
            <label>Wave<input name="wave" required maxLength={80} /></label>
            <label>Wave number<input name="number" type="number" required min={0} max={999} /></label>
            <Button type="submit" disabled={busy} icon={Plus} variant="primary">Save wave</Button>
          </Form>
        </Panel>
        <Panel title="Tribes">
          {data.tribes.length ? <dl className="management-pairs">
            {data.tribes.map(({ campus, name, members }) => (
              <div key={campus + '/' + name}><dt>{name} · {campus}</dt><dd>{members} students</dd></div>
            ))}
          </dl> : <p className="muted">No tribes configured.</p>}
        </Panel>
      </>}
    </>
  )
}

export function Management({ student, route }: { student: Student; route: ManagementRoute }) {
  const { area, page, id } = route
  const admin = area === 'admin'
  if (admin && !student.global_admin) return (
    <div className="management-page">
      <Heading title="Administration" />
      <Panel><Empty icon={ShieldCheck} title="Administrator access required" /></Panel>
    </div>
  )

  const headings = {
    home: 'Administration',
    communities: admin ? 'Communities' : 'My communities',
    apps: admin ? 'Applications' : 'My applications',
    students: 'Student directory',
    settings: 'Settings',
    audit: 'Audit history',
    cards: 'Student ID cards',
    'card-settings': 'ID card settings',
    'legacy-cards': 'Legacy card production',
    missing: 'Page unavailable',
  }
  const activeSection = page === 'students' || page === 'audit' ? 'settings' : page === 'card-settings' || page === 'legacy-cards' ? 'cards' : page
  return (
    <div className="management-page">
      <Heading title={headings[page]} />
      {admin && page !== 'home' && (
        <nav className="manage-tabs" aria-label="Administration">
          <a href="/admin"><ShieldCheck size={16} aria-hidden />Overview</a>
          {sections.map(({ href, title, icon: Icon }) => (
            <a key={href} aria-current={'/admin/' + activeSection === href ? 'page' : undefined} href={href}>
              <Icon size={16} aria-hidden />{title}
            </a>
          ))}
        </nav>
      )}
      {page === 'home' && (
        <nav className="management-grid" aria-label="Administration">
          {sections.map((section) => <ResourceLink key={section.href} {...section} />)}
        </nav>
      )}
      {page === 'communities' && (id ? <GroupDetail key={student.id + '/' + id + '/' + admin} account={student.id} id={id} admin={admin} /> : <>
        <Communities account={student.id} admin={admin} />
        {admin && <CommunityGroupings account={student.id} />}
      </>)}
      {page === 'apps' && <AppManagement student={student} admin={admin} id={id} />}
      {page === 'students' && <Directory account={student.id} />}
      {page === 'audit' && <Audit account={student.id} />}
      {page === 'settings' && <>
        <ResourceLink href="/admin/settings/students" title="Student directory" icon={Contact} description="Student records, verification and pending sign-ins" />
        <ResourceLink href="/admin/settings/audit" title="Audit history" icon={History} description="Recent actions by administrators" />
        <Panel title="Administrator access"><p>Global administrator access is assigned by the deployment configuration.</p></Panel>
        {admin && <AppNotificationReview key={student.id} account={student.id} />}
      </>}
      {page === 'cards' && <>
        <ResourceLink href="/admin/cards/settings" title="ID card settings" icon={Settings} description="Campus codes, student waves and tribes" />
        <ResourceLink href="/admin/cards/legacy" title="Legacy card production" icon={CreditCard} description="Existing card registry and hardware provisioning" />
        <IssuanceAdmin account={student.id} />
      </>}
      {page === 'legacy-cards' && <PhysicalCards account={student.id} admin />}
      {page === 'card-settings' && <>
        <a className="text-button" href="/admin/cards">← Student ID cards</a>
        <CardSettings account={student.id} />
        <CampusTribes account={student.id} />
      </>}
      {page === 'missing' && <a className="text-button" href="/admin">← Administration</a>}
    </div>
  )
}
