import { describe, expect, it } from 'vitest'
import { integrationSnippet, validateApplication } from './applications'
import type { ApplicationInput } from './applications'

const valid: ApplicationInput = {
  name: 'Student project',
  description: 'A project for peers.',
  url: 'https://example.org',
  domain: 'example.org',
  redirect_uri: 'https://example.org/callback?flow=login&continue=home',
  scopes: ['openid', 'profile'],
  hosting: true,
  subdomain: 'student-project',
}

describe('student app requests', () => {
  it('accepts a same-domain HTTPS callback and single-label subdomain', () => {
    expect(validateApplication(valid)).toBe('')
  })

  it.each(['http://example.org/callback', 'https://example.org.evil.test/callback', 'https://example.org:443/callback', 'https://user@example.org/callback', 'https://example.org/callback#fragment'])('rejects an invalid callback URL (%s)', redirect_uri => {
    expect(validateApplication({ ...valid, redirect_uri })).toContain('HTTPS callback')
  })

  it('rejects a URL in the domain field and a dotted subdomain', () => {
    expect(validateApplication({ ...valid, domain: 'https://example.org' })).toContain('plain DNS domain')
    expect(validateApplication({ ...valid, subdomain: 'project.example.org' })).toContain('single subdomain label')
  })

  it('encodes attribute values and includes the approved permissions', () => {
    expect(integrationSnippet({ ...valid, client_id: 'client-id' })).toBe('<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="client-id" data-redirect-uri="https://example.org/callback?flow=login&amp;continue=home" data-scope="openid profile"></script>')
  })
})
