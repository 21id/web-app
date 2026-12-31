import { api } from './api'

export type EventRow = {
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

export type CursorPage<T> = { items: T[]; next: string | null }

export type Counts = Partial<Record<'card_applications' | 'apps' | 'app_changes' | 'app_actions' | 'notification_templates' | 'community_suggestions' | 'reports', number>>

export type StudentRow = {
  id: string
  nickname: string
  account_type?: 'adm' | 'sup' | null
  name: string
  surname: string
  verified: boolean
  telegram_linked: boolean
  telegram_username: string | null
  campus: string | null
  wave: string | null
  parallel: string | null
  school_synced_at: string | null
}
export type Snapshot = Partial<Record<'campus' | 'wave_name' | 'parallel', string | null>>
export type SyncJob = {
  id: string
  status: 'pending' | 'processing' | 'done' | 'failed'
  reason?: string
  created_at: string
  finished_at?: string | null
  error_code?: string | null
  before?: Snapshot | null
  after?: Snapshot | null
}
export type StudentDetails = StudentRow & {
  telegram_id: number | null
  phone_number: string | null
  personal_email: string | null
  photo: string | null
  memberships: string[]
  events: EventRow[]
  pending: { method: string; expires_at: string }[]
  attempts: EventRow[]
  migration: boolean
  sync_job: SyncJob | null
  /** What this account allows; administrator identities are managed in deployment settings. */
  actions: string[]
}
type Count = { value: string; count: number }
export type StudentFacets = { campuses: Count[]; waves: (Count & { campus: string })[]; parallels: Count[]; tribes?: string[] }

export const studentFilterKeys = ['q', 'campus', 'wave', 'parallel', 'tribe', 'status', 'telegram', 'passkey', 'face', 'card', 'owner', 'community', 'registered_from', 'registered_to'] as const
export const registryFilterKeys = ['kind', 'q', 'status', 'campus', 'wave', 'parallel', 'tribe', 'created_from', 'created_to', 'offset'] as const
export const auditFilterKeys = ['actor', 'subject', 'action', 'service', 'from', 'to'] as const

/** Filters and the cursor trail live in the address bar, so a reload or a shared link shows the same page. */
export function readQuery<K extends string>(search: string, keys: readonly K[]) {
  const params = new URLSearchParams(search)
  return {
    filters: Object.fromEntries(keys.map(key => [key, params.get(key)?.trim() ?? ''])) as Record<K, string>,
    after: params.getAll('after'),
  }
}

export function writeQuery(filters: Record<string, string>, after: string[] = []) {
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value))
  for (const cursor of after) params.append('after', cursor)
  return params.toString()
}

/** The API takes only the current cursor, not the whole trail. */
export function apiPath(base: string, filters: Record<string, string>, after: string[] = []) {
  const query = writeQuery(filters, after.slice(-1))
  return query ? `${base}?${query}` : base
}

export function auditPath(filters: Record<typeof auditFilterKeys[number], string>, after: string[]) {
  return apiPath('/admin/audit', {
    ...filters,
    // The rows show local time, so a chosen day is the reader's own day.
    from: filters.from && new Date(`${filters.from}T00:00:00`).toISOString(),
    to: filters.to && new Date(`${filters.to}T23:59:59.999`).toISOString(),
  }, after)
}

/** A rejection without a written reason is never sent. */
export function decision(action: string, reason: string) {
  const text = reason.trim()
  if (needsReason(action) && text.length < 4) return undefined
  return text ? { reason: text } : {}
}

export function needsReason(action: string) {
  return ['reject', 'reject-change', 'suspend', 'revoke', 'replace'].includes(action)
}

/** Follows a sync job until the bot finishes it. Returns the last state seen if it takes too long. */
export async function followSync(id: string, account: string, signal: AbortSignal, update: (job: SyncJob) => void, delay = 2000, attempts = 45) {
  let job: SyncJob | undefined
  for (let attempt = 0; attempt < attempts && !signal.aborted; attempt += 1) {
    if (attempt) await new Promise(resolve => setTimeout(resolve, delay))
    if (signal.aborted) break
    job = await api<SyncJob>(`/admin/sync-jobs/${encodeURIComponent(id)}`, 'GET', undefined, account)
    if (signal.aborted) break
    update(job)
    if (job.status === 'done' || job.status === 'failed') break
  }
  return job
}

export const messageLangs = ['en', 'ru', 'uz', 'uz_new', 'tg'] as const
export type MessageLang = typeof messageLangs[number]
export type Texts = Partial<Record<MessageLang, string>>
export type Parallel = 'core' | 'intensive'
export type Audience = { campuses: string[]; waves: string[]; parallels: Parallel[] }
export const buttonStyles = ['primary', 'success', 'danger'] as const
export type ButtonType = 'url' | 'web_app'
export type MessageButton = { type: ButtonType; labels: Texts; url: string; style?: typeof buttonStyles[number]; icon_custom_emoji_id?: string }
/** The page of 21ID that opens a listed mini-app; the server accepts no other host for it. */
export const miniAppUrl = (slug: string) => `https://app.21id.uz/mini/${slug}`
export const isMiniAppHost = (host: string) => host === 'app.21id.uz' || host.endsWith('.21app.uz')
export type InvitationMail = { id: string; subject: string; status: 'queued' | 'sent' | 'failed'; error_code?: string | null; created_at: string; sent_at?: string | null; has_letter: boolean }
export type Invitation = { status: 'none' | 'active' | 'expired' | 'accepted'; expires_at?: string; inviter?: string; messages: InvitationMail[] }
export type SignInCode = { purpose: 'migration' | 'registration' | 'mass_invite' | 'website_sign_in' | 'sso_sign_in'; code?: string; hashed?: boolean; expires_at: string }
export type BroadcastStatus = 'draft' | 'sending' | 'sent' | 'canceled' | 'archived'
export type DeliveryClass = 'optional' | 'essential'
export type Broadcast = {
  delivery_class?: DeliveryClass
  id: string
  title: string
  texts: Texts
  buttons: MessageButton[][]
  image?: { sha256: string; width: number; height: number } | null
  audience: Audience
  is_default: boolean
  position: number | null
  status: BroadcastStatus
  created_by: string
  created_at: string
  started_at: string | null
  finished_at: string | null
  revision: number
  counts: { total: number; delivered: number; failed: number; blocked: number; emailed?: number }
}
/** Who a message reaches: by Telegram, by email (essential only), or only as a portal notice. */
export type AudienceCount = { total: number; telegram: number; email: number; portal_only: number }

/** Same fallback as the server: the other Uzbek alphabet, ru for tg, then English, then any. */
export function pickText(values: Texts, lang: MessageLang) {
  const chain: (MessageLang | undefined)[] = [lang, lang === 'uz' ? 'uz_new' : lang === 'uz_new' ? 'uz' : lang === 'tg' ? 'ru' : undefined, 'en']
  for (const key of chain) if (key && values[key]) return values[key]!
  return Object.values(values).find(Boolean) ?? ''
}

export function toggle<T>(list: readonly T[], value: T) {
  return list.includes(value) ? list.filter(item => item !== value) : [...list, value]
}

/** A wave that no chosen campus has would silently reach nobody, so it is dropped with its campus. */
export function chooseCampus(audience: Audience, campus: string, waves: StudentFacets['waves']): Audience {
  const campuses = toggle(audience.campuses, campus)
  const offered = new Set(waves.filter(row => !campuses.length || campuses.includes(row.campus)).map(row => row.value))
  return { ...audience, campuses, waves: audience.waves.filter(wave => offered.has(wave)) }
}

export type SignInEvent = {
  id: string
  at: string
  action: string
  outcome: 'ok' | 'failed' | 'denied' | 'expired'
  service: string | null
  method: string | null
  reason: string | null
  app: string | null
  ip: string | null
  device: string | null
  user_agent: string | null
  place: string | null
  actor: { id: string; nickname: string; admin: boolean } | null
  meta: Record<string, unknown>
  student?: { id: string; nickname: string; campus: string } | null
}
export const signInFilterKeys = ['outcome', 'method', 'campus', 'from', 'to'] as const
export const activityFilterKeys = ['action', 'outcome', 'side', 'from', 'to'] as const

/** A chosen day is the reader's own day; a full timestamp from a link is passed through. */
export function withDays<K extends string>(filters: Record<K, string>): Record<string, string> {
  const result: Record<string, string> = { ...filters }
  if (result.from && !result.from.includes('T')) result.from = new Date(`${result.from}T00:00:00`).toISOString()
  if (result.to && !result.to.includes('T')) result.to = new Date(`${result.to}T23:59:59.999`).toISOString()
  return result
}

export type Overview = {
  students: { total: number; by_campus: { campus: string; total: number; waves: { wave: string; count: number }[] }[] }
  registrations: { day: string; count: number }[]
  sign_ins: { day: string; ok: number; failed: number }[]
  bot_blocked: number
  queues: { notifications: number; peer_actions: number; sync_jobs: number; broadcast_deliveries: number }
  school21: { configured: boolean; signed_in: boolean; login_failing: boolean; privileged_reads: boolean }
  hosting: { configured: boolean; hosted_apps: number }
}

/** The last `count` UTC days, oldest first, the way the overview buckets them. */
export function lastDays(count: number, today = new Date()) {
  return Array.from({ length: count }, (_, index) => new Date(today.getTime() - (count - 1 - index) * 86_400_000).toISOString().slice(0, 10))
}
