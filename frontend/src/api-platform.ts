import { api, RequestError } from './api'
import type { Application } from './api'
import type { MiniConfig } from './mini/api'

export const languages = ['en', 'ru', 'uz', 'uz_new', 'tg'] as const
export type Language = typeof languages[number]
export type Translations = Record<Language, string>

export interface ScopeInfo {
  id: string
  titles: Partial<Translations>
  descriptions: Partial<Translations>
  sensitive: boolean
  locked: boolean
  /** Only an administrator can give it, so no developer can ask for it. */
  admin_granted?: boolean
  provider: { app_id: string; name: string } | null
}

/** Developer-facing app row: the shared Application plus the registration fields of the platform API. */
export type DeveloperApp = Application & {
  privacy_url?: string
  tos_url?: string
  scope_reasons?: Record<string, string>
  client_type?: 'public' | 'confidential'
  device_flow?: boolean
  review_reason?: string
  submitted_at?: string | null
  reviewed_at?: string | null
  login_url?: string | null
  /** Every address sign-in may return to, including those 21ID adds for a hosted mini-app. */
  redirect_uris?: string[]
  directory_hidden?: boolean
  /** Restoring a suspended server app gives it a new client without a secret. */
  secret_rotation_required?: boolean
  mini?: Pick<MiniConfig, 'source' | 'slug' | 'status' | 'hidden' | 'change'> | null
}

export type ActionStatus = 'draft' | 'pending' | 'approved' | 'rejected'

export interface AppAction {
  id: string
  name: string
  titles: Translations
  descriptions: Translations
  sensitive: boolean
  status: ActionStatus
  review_reason: string | null
  submitted_at?: string | null
  reviewed_at?: string | null
  /** Set when an administrator withdraws an approved action; it is final. */
  withdrawn_at?: string | null
}

export interface ActionInput {
  slug?: string
  name: string
  titles: Translations
  descriptions: Translations
  sensitive: boolean
}

export type KeyMode = 'live' | 'test'

export interface ApiKey {
  id: string
  mode: KeyMode
  prefix: string
  created_at: string
  last_used_at: string | null
  revoked_at: string | null
}

export type Environment = 'test' | 'production'

interface MessageLimits {
  limits: { per_sender: number; per_app: number; per_recipient: number }
  used_today: number
}

export interface ConnectedGrant {
  client_id: string
  name: string
  scopes: string[]
  devices?: string[]
  granted_at?: string | null
  last_used_at?: string | null
}

export interface AppBlock {
  id: string
  kind: 'user' | 'app'
  blocked_id: string
  name: string
  created_at: string
  /** Sandbox client of a blocked app; its grants carry this id instead of the app id. */
  test_client_id?: string | null
}

export function appBlock(blocks: AppBlock[], clientId: string) {
  return blocks.find(row => row.blocked_id === clientId || row.test_client_id === clientId)
}

export function localized(text: Partial<Translations>, locale: string) {
  return text[locale as Language] || text.en || ''
}

export type ScopeGroup = 'about' | 'actions' | 'through'
const actionScopes: Record<string, true> = { 'messages:send': true, offline_access: true }

export function scopeGroup(scope: ScopeInfo): ScopeGroup {
  if (scope.provider) return 'through'
  return Object.hasOwn(actionScopes, scope.id) ? 'actions' : 'about'
}

/** Scopes a student app may request: `apps:manage` is reserved for the first-party docs client, others are given by an administrator. */
export async function fetchScopes(signal?: AbortSignal): Promise<ScopeInfo[]> {
  const response = await fetch('/auth/scopes', { cache: 'no-store', signal })
  if (!response.ok) throw new Error('Cannot load the permission list.')
  const rows = await response.json() as ScopeInfo[]
  return rows.filter(row => row.id !== 'apps:manage' && !row.admin_granted)
}

const appPath = (appId: string) => `/apps/${encodeURIComponent(appId)}`

export const listActions = (appId: string, account: string) =>
  api<{ slug: string | null; items: AppAction[] }>(`${appPath(appId)}/actions`, 'GET', undefined, account)

export const createAction = (appId: string, input: ActionInput, account: string) =>
  api<AppAction>(`${appPath(appId)}/actions`, 'POST', input, account)

export const updateAction = (appId: string, actionId: string, patch: Partial<Omit<ActionInput, 'slug' | 'name'>> & { submit?: true }, account: string) =>
  api<AppAction>(`${appPath(appId)}/actions/${encodeURIComponent(actionId)}`, 'PATCH', patch, account)

export const submitAction = (appId: string, actionId: string, account: string) => updateAction(appId, actionId, { submit: true }, account)

export const listKeys = (appId: string, account: string) => api<{ items: ApiKey[] }>(`${appPath(appId)}/keys`, 'GET', undefined, account)

export const createKey = (appId: string, mode: KeyMode, account: string) => api<ApiKey & { key: string }>(`${appPath(appId)}/keys`, 'POST', { mode }, account)

export const revokeKey = (appId: string, keyId: string, account: string) =>
  api(`${appPath(appId)}/keys/${encodeURIComponent(keyId)}`, 'DELETE', undefined, account)

export const rotateClientSecret = (appId: string, environment: Environment, account: string) =>
  api<{ client_id: string; client_secret: string }>(`${appPath(appId)}/secret`, 'POST', { environment }, account)

export const messageLimits = (appId: string, account: string) => api<MessageLimits>(`${appPath(appId)}/message-limits`, 'GET', undefined, account)

export const disconnectApp = (clientId: string, account: string) => api(`/grants/${encodeURIComponent(clientId)}`, 'DELETE', undefined, account)
/** Beside the permissions themselves: why each is asked for and what the app may send. */
export interface ConnectedInfo {
  id: string; test_client_id?: string | null; name: string; icon_url: string; reasons: Record<string, string>
  notices: boolean; moderated: boolean; reported: boolean
}
export const connectedInfo = (account: string) => api<{ items: ConnectedInfo[] }>('/connected-apps', 'GET', undefined, account).then(result => result.items)
export const reportApp = (appId: string, reason: string, account: string) => api(`/apps/${encodeURIComponent(appId)}/report`, 'POST', { reason }, account)
export const listBlocks = (account: string) => api<{ items: AppBlock[] }>('/me/blocks', 'GET', undefined, account)
export const blockApp = (appId: string, account: string) => api<AppBlock>('/me/blocks', 'POST', { app_id: appId }, account)
export const unblockApp = (blockId: string, account: string) => api(`/me/blocks/${encodeURIComponent(blockId)}`, 'DELETE', undefined, account)

const problemTexts: Record<string, string> = {
  too_many_templates: 'Five templates are already waiting for review. Wait for a decision, then send the next one.',
  action_exists: 'This action code is already used. Codes of withdrawn actions cannot be reused.',
  action_withdrawn: 'This action was withdrawn for good. Create a new one with another code.',
}

/** English source text of a failed request, ready for translation. */
export function errorText(error: unknown) {
  if (error instanceof RequestError && error.code && Object.hasOwn(problemTexts, error.code)) return problemTexts[error.code]!
  return error instanceof Error ? error.message : 'Request failed. Please try again.'
}

const slugPattern = /^[a-z0-9_-]{2,32}$/

export function validateAction(input: ActionInput) {
  if (input.slug !== undefined && !slugPattern.test(input.slug)) return 'Use 2–32 lowercase letters, digits, hyphens or underscores for the app short name.'
  if (!slugPattern.test(input.name)) return 'Use 2–32 lowercase letters, digits, hyphens or underscores for the action code.'
  if (languages.some(language => !input.titles[language]?.trim() || !input.descriptions[language]?.trim())) return 'Fill in the name and description in all five languages.'
  return ''
}
