import type { DeveloperApp, ScopeInfo } from './api-platform'

export type ApplicationInput = Required<Pick<DeveloperApp,
  'name' | 'description' | 'url' | 'domain' | 'redirect_uri' | 'scopes' | 'hosting' | 'subdomain' |
  'privacy_url' | 'tos_url' | 'scope_reasons' | 'client_type' | 'device_flow'>> & {
    login_url: string
    /** The mini-app created together with the app; only a new request has one. */
    mini: { source: 'hosted' | 'external'; slug: string; url: string; submit: boolean } | null
  }

const steps = ['basics', 'mini', 'addresses', 'permissions', 'review'] as const
export type Step = typeof steps[number]

export function wizardSteps(input: Pick<ApplicationInput, 'mini'>): Step[] {
  return steps.filter(step => step !== 'mini' || input.mini)
}

const hostingDomain = '21app.uz'
/** Where 21ID will serve a hosted mini-app; undefined when the app has its own addresses. */
export function hostedDomain({ mini }: Pick<ApplicationInput, 'mini'>) {
  return mini?.source === 'hosted' ? `${mini.slug.trim() || 'name'}.${hostingDomain}` : undefined
}

const maxScopes = 32
export const maxReason = 300

const dnsLabel = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
const domainPattern = new RegExp(`^(?:${dnsLabel}\\.)+[a-z]{2,63}$`)
const labelPattern = new RegExp(`^${dnsLabel}$`)
const slugPattern = /^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$/

function httpsUrl(value: string) {
  if (/[\s\\<>"#]/.test(value) || !value.startsWith('https://')) return false
  try {
    const url = new URL(value)
    return Boolean(url.hostname && !url.username && !url.password)
  } catch {
    return false
  }
}

/** openid, profile and offline_access explain themselves; every other permission needs the developer's reason. */
export function needsReason(scope: string) {
  return scope !== 'openid' && scope !== 'profile' && scope !== 'offline_access'
}

/** `field` is the input's name; `reason:<scope>` is the reason of one permission, '' the step as a whole. */
export interface Problem { field: string; message: string }

const check = (rows: [string, boolean, string][]): Problem[] => rows.flatMap(([field, wrong, message]) => wrong ? [{ field, message }] : [])

function basicsProblems(input: ApplicationInput) {
  return check([
    ['name', !input.name, 'Enter a name.'],
    ['description', !input.description, 'Enter a description.'],
    ['subdomain', Boolean(input.subdomain) && !labelPattern.test(input.subdomain), 'Use a single subdomain label with lowercase letters, digits or hyphens.'],
  ])
}

function miniProblems({ mini }: ApplicationInput) {
  return mini ? check([
    ['slug', !slugPattern.test(mini.slug), 'Use 3–40 lowercase letters, digits or hyphens.'],
    ['mini_url', mini.source === 'external' && !httpsUrl(mini.url), 'Enter an HTTPS address.'],
  ]) : []
}

function addressProblems(input: ApplicationInput) {
  return check([
    ...(hostedDomain(input) ? [] : ownAddresses(input)),
    ['privacy_url', !httpsUrl(input.privacy_url), 'Enter an HTTPS link to your privacy policy.'],
    ['tos_url', !httpsUrl(input.tos_url), 'Enter an HTTPS link to your terms of use.'],
  ])
}

function ownAddresses(input: ApplicationInput): [string, boolean, string][] {
  const onDomain = (value: string) => httpsUrl(value) && value.startsWith(`https://${input.domain}/`)
  return [
    ['url', !httpsUrl(input.url), 'Enter a valid HTTPS website URL.'],
    ['domain', !domainPattern.test(input.domain), 'Use a plain DNS domain such as example.org.'],
    ['redirect_uri', !onDomain(input.redirect_uri), 'Use an HTTPS callback on your registered domain, such as https://example.org/callback.'],
    ['login_url', Boolean(input.login_url) && (!onDomain(input.login_url) || input.login_url.length > 500), 'Use an HTTPS page on your registered domain, or leave it empty.'],
  ]
}

function permissionProblems(input: ApplicationInput, catalog: ScopeInfo[]) {
  return check([
    ['', catalog.some(scope => scope.locked && !input.scopes.includes(scope.id)), 'Required permissions cannot be removed.'],
    ['', input.scopes.some(id => !catalog.some(scope => scope.id === id)), 'Some selected permissions are no longer available. Remove them and try again.'],
    ['', input.scopes.length > maxScopes, 'Choose fewer permissions.'],
    ...input.scopes.filter(needsReason).flatMap((id): [string, boolean, string][] => [
      ['reason:' + id, !input.scope_reasons[id]?.trim(), 'Explain why you need each permission.'],
      ['reason:' + id, (input.scope_reasons[id] ?? '').length > maxReason, 'Keep each reason under 300 characters.'],
    ]),
  ])
}

export function stepProblems(step: Step, input: ApplicationInput, catalog: ScopeInfo[]): Problem[] {
  if (step === 'basics') return basicsProblems(input)
  if (step === 'mini') return miniProblems(input)
  if (step === 'addresses') return addressProblems(input)
  if (step === 'permissions') return permissionProblems(input, catalog)
  return [...basicsProblems(input), ...miniProblems(input), ...addressProblems(input), ...permissionProblems(input, catalog)]
}

/** The input as it is checked and sent: trimmed text, reasons only for requested permissions that need one. */
export function applicationBody(input: ApplicationInput): ApplicationInput {
  return {
    ...input,
    domain: input.domain.trim().toLowerCase(),
    subdomain: input.hosting ? input.subdomain.trim().toLowerCase() : '',
    name: input.name.trim(),
    description: input.description.trim(),
    url: input.url.trim(),
    redirect_uri: input.redirect_uri.trim(),
    privacy_url: input.privacy_url.trim(),
    tos_url: input.tos_url.trim(),
    login_url: input.login_url.trim(),
    mini: input.mini && { ...input.mini, slug: input.mini.slug.trim().toLowerCase(), url: input.mini.url.trim() },
    scope_reasons: Object.fromEntries(input.scopes.filter(needsReason).map(id => [id, (input.scope_reasons[id] ?? '').trim()])),
  }
}

/** The JSON of POST and PUT. A hosted mini-app gets its addresses from the server. */
export function applicationRequest(input: ApplicationInput): Record<string, unknown> {
  const { mini, ...app } = applicationBody(input)
  if (!mini) return app
  const scopes = app.scopes.filter(scope => scope !== 'offline_access')
  const { url, submit, ...place } = mini
  const request = { ...place, ...(mini.source === 'external' ? { url } : {}), submit, scopes, scope_reasons: app.scope_reasons }
  if (mini.source === 'external') return { ...app, mini: request }
  const served = ['url', 'domain', 'redirect_uri', 'login_url']
  return { ...Object.fromEntries(Object.entries(app).filter(([key]) => !served.includes(key))), hosting: false, subdomain: '', mini: request }
}

const refused: Record<string, { step: Step; field: string }> = {
  slug_taken: { step: 'mini', field: 'slug' },
  slug_reserved: { step: 'mini', field: 'slug' },
  invalid_slug: { step: 'mini', field: 'slug' },
  invalid_url: { step: 'mini', field: 'mini_url' },
  app_address_required: { step: 'addresses', field: 'url' },
}

/** The field to correct after the server refused the request. */
export function refusedField(code = '') {
  return Object.hasOwn(refused, code) ? refused[code] : undefined
}

export function integrationSnippet(app: Pick<DeveloperApp, 'client_id' | 'redirect_uri' | 'scopes'>) {
  function attribute(value: string) {
    return value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  }
  return `<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="${attribute(app.client_id)}" data-redirect-uri="${attribute(app.redirect_uri)}" data-scope="${attribute((app.scopes ?? ['openid']).join(' '))}"></script>`
}
