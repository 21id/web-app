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
  name: string
  surname: string
  verified: boolean
  telegram_linked: boolean
  telegram_username: string | null
  campus: string | null
  wave: string | null
  parallel: string | null
  school_status: string | null
  school_synced_at: string | null
}
export type Snapshot = Partial<Record<'campus' | 'wave_name' | 'parallel' | 'school_status', string | null>>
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
export type Count = { value: string; count: number }
export type StudentFacets = { campuses: Count[]; waves: (Count & { campus: string })[]; parallels: Count[]; school_statuses: Count[] }

export const studentFilterKeys = ['q', 'campus', 'wave', 'parallel', 'school_status'] as const
export const registryFilterKeys = ['kind', 'q', 'status', 'campus', 'wave', 'offset'] as const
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
