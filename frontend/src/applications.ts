import type { Application } from './api'

export const scopes = [
  ['openid', 'Sign in with 21ID'],
  ['profile', 'Name and profile'],
  ['s21:campus', 'School 21 campus'],
  ['email', 'Email address'],
  ['phone', 'Phone number'],
  ['telegram', 'Linked Telegram account'],
  ['offline_access', 'Access while signed out'],
] as const

export type ApplicationInput = Omit<Application, 'id' | 'status' | 'client_id' | 'test_client_id' | 'icon_url' | 'testers'>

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

export function validateApplication(input: ApplicationInput) {
  if (!input.name || !input.description) return 'Enter a name and description.'
  if (!domainPattern.test(input.domain)) return 'Use a plain DNS domain such as example.org.'
  if (!httpsUrl(input.url)) return 'Enter a valid HTTPS website URL.'
  if (!httpsUrl(input.redirect_uri) || !input.redirect_uri.startsWith(`https://${input.domain}/`)) {
    return 'Use an HTTPS callback on your registered domain, such as https://example.org/callback.'
  }
  if (input.subdomain && !labelPattern.test(input.subdomain)) return 'Use a single subdomain label with lowercase letters, digits or hyphens.'
  return ''
}

export function integrationSnippet(app: Pick<Application, 'client_id' | 'redirect_uri' | 'scopes'>) {
  function attribute(value: string) {
    return value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  }
  return `<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="${attribute(app.client_id)}" data-redirect-uri="${attribute(app.redirect_uri)}" data-scope="${attribute((app.scopes ?? ['openid']).join(' '))}"></script>`
}
