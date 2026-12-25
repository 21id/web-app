import { describe, expect, it } from 'vitest'
import type { ScopeInfo } from './api-platform'
import { applicationBody, integrationSnippet, validatePermissions, validateStep } from './applications'
import type { ApplicationInput } from './applications'

const valid: ApplicationInput = {
  name: 'Student project',
  description: 'A project for peers.',
  url: 'https://example.org',
  domain: 'example.org',
  redirect_uri: 'https://example.org/callback?flow=login&continue=home',
  privacy_url: 'https://example.org/privacy',
  tos_url: 'https://example.org/terms',
  scopes: ['openid', 'profile'],
  scope_reasons: {},
  client_type: 'public',
  device_flow: false,
  hosting: true,
  subdomain: 'student-project',
}

const scope = (id: string, locked = false): ScopeInfo => ({ id, titles: {}, descriptions: {}, sensitive: false, locked, provider: null })
const catalog = [scope('openid', true), scope('profile', true), scope('email'), scope('offline_access')]

describe('registration steps', () => {
  it('accepts a complete request on the review step', () => {
    expect(validateStep('review', valid, catalog)).toBe('')
  })

  it.each(['http://example.org/callback', 'https://example.org.evil.test/callback', 'https://example.org:443/callback', 'https://user@example.org/callback', 'https://example.org/callback#fragment'])('rejects an invalid callback URL (%s)', redirect_uri => {
    expect(validateStep('addresses', { ...valid, redirect_uri }, catalog)).toContain('HTTPS callback')
  })

  it('requires policy links, a plain domain and a single subdomain label', () => {
    expect(validateStep('addresses', { ...valid, privacy_url: '' }, catalog)).toContain('privacy policy')
    expect(validateStep('addresses', { ...valid, domain: 'https://example.org' }, catalog)).toContain('plain DNS domain')
    expect(validateStep('addresses', { ...valid, subdomain: 'project.example.org' }, catalog)).toContain('single subdomain label')
  })
})

describe('permission picker validation', () => {
  const withEmail = { ...valid, scopes: ['openid', 'profile', 'email'] }

  it('requires a non-blank reason for every optional permission except offline access', () => {
    expect(validatePermissions(withEmail, catalog)).toContain('Explain why')
    expect(validatePermissions({ ...withEmail, scope_reasons: { email: '  ' } }, catalog)).toContain('Explain why')
    expect(validatePermissions({ ...withEmail, scope_reasons: { email: 'Receipts' } }, catalog)).toBe('')
    expect(validatePermissions({ ...valid, scopes: [...valid.scopes, 'offline_access'] }, catalog)).toBe('')
  })

  it('limits the reason length', () => {
    expect(validatePermissions({ ...withEmail, scope_reasons: { email: 'x'.repeat(301) } }, catalog)).toContain('300')
  })

  it('rejects removed locked permissions and permissions that left the catalog', () => {
    expect(validatePermissions({ ...valid, scopes: ['openid'] }, catalog)).toContain('cannot be removed')
    expect(validatePermissions({ ...valid, scopes: [...valid.scopes, 'app.rooms.book'] }, catalog)).toContain('no longer available')
  })

  it('sends reasons only for requested permissions that need one', () => {
    const body = applicationBody({ ...withEmail, scope_reasons: { email: ' Receipts ', phone: 'stale', profile: 'x' } })
    expect(body.scope_reasons).toEqual({ email: 'Receipts' })
  })
})

describe('sign-in snippet', () => {
  it('encodes attribute values and includes the approved permissions', () => {
    expect(integrationSnippet({ ...valid, client_id: 'client-id' })).toBe('<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="client-id" data-redirect-uri="https://example.org/callback?flow=login&amp;continue=home" data-scope="openid profile"></script>')
  })
})
