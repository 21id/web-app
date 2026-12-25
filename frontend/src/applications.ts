import type { DeveloperApp, ScopeInfo } from './api-platform'

export type ApplicationInput = Required<Pick<DeveloperApp,
  'name' | 'description' | 'url' | 'domain' | 'redirect_uri' | 'scopes' | 'hosting' | 'subdomain' |
  'privacy_url' | 'tos_url' | 'scope_reasons' | 'client_type' | 'device_flow'>>

export const steps = ['basics', 'addresses', 'permissions', 'review'] as const
export type Step = typeof steps[number]

export const maxScopes = 32
export const maxReason = 300

const dnsLabel = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
const domainPattern = new RegExp(`^(?:${dnsLabel}\\.)+[a-z]{2,63}$`)
const labelPattern = new RegExp(`^${dnsLabel}$`)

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

export function validateBasics(input: ApplicationInput) {
  return input.name && input.description ? '' : 'Enter a name and description.'
}

export function validateAddresses(input: ApplicationInput) {
  if (!domainPattern.test(input.domain)) return 'Use a plain DNS domain such as example.org.'
  if (!httpsUrl(input.url)) return 'Enter a valid HTTPS website URL.'
  if (!httpsUrl(input.redirect_uri) || !input.redirect_uri.startsWith(`https://${input.domain}/`)) {
    return 'Use an HTTPS callback on your registered domain, such as https://example.org/callback.'
  }
  if (!httpsUrl(input.privacy_url) || !httpsUrl(input.tos_url)) return 'Enter HTTPS links to your privacy policy and terms of use.'
  if (input.subdomain && !labelPattern.test(input.subdomain)) return 'Use a single subdomain label with lowercase letters, digits or hyphens.'
  return ''
}

export function validatePermissions(input: ApplicationInput, catalog: ScopeInfo[]) {
  if (catalog.some(scope => scope.locked && !input.scopes.includes(scope.id))) return 'Required permissions cannot be removed.'
  if (input.scopes.some(id => !catalog.some(scope => scope.id === id))) return 'Some selected permissions are no longer available. Remove them and try again.'
  if (input.scopes.length > maxScopes) return 'Choose fewer permissions.'
  if (input.scopes.some(id => needsReason(id) && !input.scope_reasons[id]?.trim())) return 'Explain why you need each permission.'
  if (Object.values(input.scope_reasons).some(reason => reason.length > maxReason)) return 'Keep each reason under 300 characters.'
  return ''
}

export function validateStep(step: Step, input: ApplicationInput, catalog: ScopeInfo[]) {
  if (step === 'basics') return validateBasics(input)
  if (step === 'addresses') return validateAddresses(input)
  if (step === 'permissions') return validatePermissions(input, catalog)
  return validateBasics(input) || validateAddresses(input) || validatePermissions(input, catalog)
}

/** The request body: trimmed text, reasons only for requested permissions that need one. */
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
    scope_reasons: Object.fromEntries(input.scopes.filter(needsReason).map(id => [id, (input.scope_reasons[id] ?? '').trim()])),
  }
}

export function integrationSnippet(app: Pick<DeveloperApp, 'client_id' | 'redirect_uri' | 'scopes'>) {
  function attribute(value: string) {
    return value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  }
  return `<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="${attribute(app.client_id)}" data-redirect-uri="${attribute(app.redirect_uri)}" data-scope="${attribute((app.scopes ?? ['openid']).join(' '))}"></script>`
}
