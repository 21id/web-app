/** Account deletion, data export and leaving apps before it. */
export interface BlockerItem { id: string; name: string; hosted?: boolean; managers?: string[]; offered_to?: string | null }
export interface Blocker { code: 'card_order_open' | 'card_order_late_payment' | 'community_owner' | 'app_published' | 'global_admin'; names: string[]; items?: BlockerItem[]; until?: string | null }
export interface Deletion {
  state: 'none' | 'scheduled' | 'running'
  requested_at?: string | null
  scheduled_for?: string | null
  nickname: string
  blockers?: Blocker[]
}
export interface DataExport { url: string; filename: string; size: number; expires_at: string }
export interface AppOffer { id: string; name: string; owner: string }
export interface DeletionJob {
  id: string
  student_id?: string | null
  nickname?: string | null
  state: 'scheduled' | 'running' | 'done'
  source: 'student' | 'admin' | 'restore'
  requested_at: string
  scheduled_for?: string | null
  completed_at?: string | null
  attempts?: number
  error_code?: string | null
  waiting_for_bot?: boolean
  stuck?: boolean
}
