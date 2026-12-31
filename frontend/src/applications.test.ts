import { describe, expect, it } from 'vitest'
import type { ScopeInfo } from './api-platform'
import { applicationBody, applicationRequest, integrationSnippet, refusedField, stepProblems, wizardSteps } from './applications'
import type { ApplicationInput, Step } from './applications'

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
  login_url: '',
  mini: null,
}

const scope = (id: string, locked = false): ScopeInfo => ({ id, titles: {}, descriptions: {}, sensitive: false, locked, provider: null })
const catalog = [scope('openid', true), scope('profile', true), scope('email'), scope('offline_access')]

const messages = (step: Step, input: ApplicationInput) => stepProblems(step, input, catalog).map(problem => problem.message).join(' ')

describe('registration steps', () => {
  it('accepts a complete request on the review step', () => {
    expect(messages('review', valid)).toBe('')
  })

  it.each(['http://example.org/callback', 'https://example.org.evil.test/callback', 'https://example.org:443/callback', 'https://user@example.org/callback', 'https://example.org/callback#fragment'])('rejects an invalid callback URL (%s)', redirect_uri => {
    expect(messages('addresses', { ...valid, redirect_uri })).toContain('HTTPS callback')
  })

  it('requires policy links, a plain domain and a single subdomain label', () => {
    expect(messages('addresses', { ...valid, privacy_url: '' })).toContain('privacy policy')
    expect(messages('addresses', { ...valid, domain: 'https://example.org' })).toContain('plain DNS domain')
    expect(messages('basics', { ...valid, subdomain: 'project.example.org' })).toContain('single subdomain label')
  })
})

describe('field errors', () => {
  it('names every wrong field of the step, in the order they are shown', () => {
    expect(stepProblems('basics', { ...valid, name: '', description: '' }, catalog).map(problem => problem.field)).toEqual(['name', 'description'])
    expect(stepProblems('addresses', { ...valid, url: '', domain: '', redirect_uri: '', privacy_url: 'x', tos_url: '' }, catalog).map(problem => problem.field))
      .toEqual(['url', 'domain', 'redirect_uri', 'privacy_url', 'tos_url'])
    expect(stepProblems('addresses', valid, catalog)).toEqual([])
  })

  it('points at the permission that has no reason', () => {
    expect(stepProblems('permissions', { ...valid, scopes: ['openid', 'profile', 'email'] }, catalog)).toEqual([{ field: 'reason:email', message: 'Explain why you need each permission.' }])
  })
})

describe('permission picker validation', () => {
  const withEmail = { ...valid, scopes: ['openid', 'profile', 'email'] }

  it('requires a non-blank reason for every optional permission except offline access', () => {
    expect(messages('permissions', withEmail)).toContain('Explain why')
    expect(messages('permissions', { ...withEmail, scope_reasons: { email: '  ' } })).toContain('Explain why')
    expect(messages('permissions', { ...withEmail, scope_reasons: { email: 'Receipts' } })).toBe('')
    expect(messages('permissions', { ...valid, scopes: [...valid.scopes, 'offline_access'] })).toBe('')
  })

  it('limits the reason length', () => {
    expect(messages('permissions', { ...withEmail, scope_reasons: { email: 'x'.repeat(301) } })).toContain('300')
  })

  it('rejects removed locked permissions and permissions that left the catalog', () => {
    expect(messages('permissions', { ...valid, scopes: ['openid'] })).toContain('cannot be removed')
    expect(messages('permissions', { ...valid, scopes: [...valid.scopes, 'app.rooms.book'] })).toContain('no longer available')
  })

  it('sends reasons only for requested permissions that need one', () => {
    const body = applicationBody({ ...withEmail, scope_reasons: { email: ' Receipts ', phone: 'stale', profile: 'x' } })
    expect(body.scope_reasons).toEqual({ email: 'Receipts' })
  })
})

describe('an app together with its mini-app', () => {
  const none = { url: '', domain: '', redirect_uri: '' }
  const hosted: ApplicationInput = { ...valid, ...none, mini: { source: 'hosted', slug: 'rooms', url: '', submit: true } }

  it('adds the mini-app step only when it is wanted', () => {
    expect(wizardSteps(valid)).toEqual(['basics', 'addresses', 'permissions', 'review'])
    expect(wizardSteps(hosted)).toEqual(['basics', 'mini', 'addresses', 'permissions', 'review'])
  })

  it('needs no addresses when 21ID hosts it, and sends none', () => {
    expect(messages('review', hosted)).toBe('')
    const request = applicationRequest({ ...hosted, url: 'https://typed-earlier.example/', scopes: ['openid', 'email', 'offline_access'], scope_reasons: { email: 'Receipts' } })
    for (const field of ['url', 'domain', 'redirect_uri']) expect(request).not.toHaveProperty(field)
    expect(request.hosting).toBe(false)
    // A mini-app cannot ask to stay signed in.
    expect(request.mini).toEqual({ source: 'hosted', slug: 'rooms', submit: true, scopes: ['openid', 'email'], scope_reasons: { email: 'Receipts' } })
  })

  it('needs them for a mini-app at the developer’s own address', () => {
    const external: ApplicationInput = { ...hosted, mini: { source: 'external', slug: 'rooms', url: 'http://x', submit: false } }
    expect(stepProblems('mini', external, catalog).map(problem => problem.field)).toEqual(['mini_url'])
    expect(stepProblems('addresses', external, catalog).map(problem => problem.field)).toEqual(['url', 'domain', 'redirect_uri'])
  })

  it.each(['', 'ab', 'Rooms', '-rooms', 'a'.repeat(41)])('refuses the short name “%s” before the server does', slug => {
    expect(stepProblems('mini', { ...hosted, mini: { ...hosted.mini!, slug } }, catalog).map(problem => problem.field)).toEqual(['slug'])
  })

  it('leaves the mini-app out of the request when it is not wanted', () => {
    expect(applicationRequest(valid)).not.toHaveProperty('mini')
    expect(applicationRequest(valid).url).toBe(valid.url)
  })

  it('takes a refusal back to the field that caused it', () => {
    expect(refusedField('slug_taken')).toEqual({ step: 'mini', field: 'slug' })
    expect(refusedField('slug_reserved')).toEqual({ step: 'mini', field: 'slug' })
    expect(refusedField('app_address_required')).toEqual({ step: 'addresses', field: 'url' })
    expect(refusedField('constructor')).toBeUndefined()
  })
})

describe('sign-in page', () => {
  it('is optional but must be on the registered domain', () => {
    expect(messages('addresses', { ...valid, login_url: 'https://example.org/login' })).toBe('')
    for (const login_url of ['https://other.org/login', 'http://example.org/login', 'https://example.org.evil.test/', `https://example.org/${'a'.repeat(500)}`]) {
      expect(stepProblems('addresses', { ...valid, login_url }, catalog).map(problem => problem.field)).toEqual(['login_url'])
    }
  })
})

describe('sign-in snippet', () => {
  it('encodes attribute values and includes the approved permissions', () => {
    expect(integrationSnippet({ ...valid, client_id: 'client-id' })).toBe('<script defer src="https://app.21id.uz/auth/static/button.js" data-client-id="client-id" data-redirect-uri="https://example.org/callback?flow=login&amp;continue=home" data-scope="openid profile"></script>')
  })
})
