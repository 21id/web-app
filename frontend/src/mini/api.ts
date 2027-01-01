import { api, RequestError } from '../api'

export interface MiniScope { id: string; title: string; description: string; sensitive: boolean; reason?: string; locked?: boolean }
export interface MiniApp {
  id: string; slug: string; name: string; icon_url?: string | null; description: string; url: string
  position: number; test: boolean; consent: 'none' | 'granted' | 'required'
}
export interface MiniConsent { id: string; name: string; icon_url?: string | null; granted_at: string; scopes: MiniScope[] }
export interface MiniDraft {
  source: 'external' | 'hosted'; url?: string; slug: string; scopes: string[]; scope_reasons: Record<string, string>; optional_scopes?: string[]
  revision?: string | number
}
export interface MiniConfig extends MiniDraft {
  /** An edit of an approved app: students keep the live version until it is reviewed. */
  change?: MiniDraft | null
  status: 'draft' | 'pending' | 'approved' | 'rejected'; review_reason?: string | null
  submitted_at?: string | null; reviewed_at?: string | null
  hidden?: boolean; hidden_reason?: string | null; position?: number
}
export interface MiniSettings { mini: MiniConfig | null; available_scopes: MiniScope[]; special_scopes: string[]; hosting_domain: string; hosts_on: string }
export interface MiniDomain {
  domain: string; status: 'pending' | 'verified' | 'failing'; txt_name: string; txt_value: string; cname_target: string; a_records: string[]
  error: null | 'txt_missing' | 'dns_mismatch' | 'domain_taken'; checked_at?: string | null; verified_at?: string | null
}
export interface AdminMiniApp {
  id: string; name: string; icon_url?: string | null; owner: string; app_status: string; mini: MiniConfig
  special_scopes: string[]; actions: string[]; reports_open?: number
}

const appPath = (id: string) => `/mini-apps/${encodeURIComponent(id)}`

export const listMiniApps = (lang: string, account: string) =>
  api<{ items: MiniApp[] }>(`/mini-apps?lang=${lang}`, 'GET', undefined, account).then(result => result.items)
/** An app that opens without sign-in, for a visitor of the portal who is not signed in. */
export const visitorApp = (slug: string) =>
  api<Pick<MiniApp, 'id' | 'slug' | 'name' | 'icon_url' | 'description' | 'url'>>(`/public/mini-apps/${encodeURIComponent(slug)}`)
    .then((app): MiniApp => ({ ...app, position: 0, test: false, consent: 'required' }))

/** `data` signs the student in. An app of protocol 2 opens without it and asks later. */
export type MiniLaunch = { url: string; data: string; protocol?: undefined } | { url: string; protocol: 2; consent: 'granted' | 'required'; scopes: MiniScope[]; data?: undefined }
/** `path`: a page of the app instead of its start page; the server builds the address. */
export const launchMiniApp = (id: string, lang: string, account: string, path?: string) =>
  api<MiniLaunch>(`${appPath(id)}/launch`, 'POST', { lang, ...(path && { path }) }, account)
/** Launch data for an open app that asked for the student; 409 consent_required until they agree. */
export const signInMiniApp = (id: string, lang: string, account: string) =>
  api<{ url: string; data: string }>(`${appPath(id)}/launch`, 'POST', { lang, sign_in: true }, account)
export const grantConsent = (id: string, scopes: string[], asked: string[], account: string) =>
  api(`${appPath(id)}/consent`, 'POST', { scopes, asked }, account)
export const revokeConsent = (id: string, account: string) => api(`${appPath(id)}/consent`, 'DELETE', undefined, account)
export const reportMiniApp = (id: string, reason: string, account: string) =>
  api(`${appPath(id)}/report`, 'POST', { reason }, account)

/** The permissions a 409 consent_required answer asks for; undefined for any other failure. */
export function consentScopes(error: unknown): MiniScope[] | undefined {
  if (!(error instanceof RequestError) || error.code !== 'consent_required') return undefined
  const body = error.body as { scopes?: MiniScope[]; detail?: { scopes?: MiniScope[] } } | undefined
  return body?.scopes ?? body?.detail?.scopes
}
