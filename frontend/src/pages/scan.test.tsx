import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { RequestError } from '../api'
import { qrClosed, QrOutcome, QrReview } from './scan'
import type { QrRequest, ScopeInfo } from './scan'

const request: QrRequest = {
  name: 'Example app', domain: 'example.org', scopes: ['openid', 'messages:send'], secure: false,
  expires_at: '2030-01-01T00:00:00Z', device: 'Firefox on Linux', ip: '192.0.2.10', city: 'Tashkent', country: null,
}
const catalog: ScopeInfo[] = [{ id: 'messages:send', titles: { en: 'Send messages' }, sensitive: true, provider: null }]
const actions = { decide: vi.fn(), passkey: vi.fn(), pending: false, error: '' }

describe('QR sign-in review', () => {
  it('shows who is asking, from where and for what, with approve and deny', () => {
    const html = renderToStaticMarkup(<QrReview {...actions} request={request} nickname="alice" catalog={catalog} />)
    for (const text of ['alice', 'Example app', 'example.org', 'Firefox on Linux', '192.0.2.10', 'Tashkent', 'Send messages', 'Sensitive', 'Approve sign-in', 'This isn’t me']) {
      expect(html).toContain(text)
    }
    expect(html).toContain('Unverified application')
  })

  it('offers a terminal only what its server accepts', () => {
    const html = renderToStaticMarkup(<QrReview {...actions} hardware request={{ ...request, purpose: 'terminal', scopes: [] }} nickname="alice" catalog={catalog} />)
    expect(html).toContain('Approve sign-in</button>')
    expect(html).not.toContain('Approve with a passkey')
    expect(html).not.toContain('grant permissions')
  })

  it('tells an expired code apart from a used one and offers no approval', () => {
    expect(qrClosed(new RequestError(410, 'gone', 'qr_expired'))).toBe('expired')
    expect(qrClosed(new RequestError(409, 'used', 'qr_used'))).toBe('used')
    expect(qrClosed(new RequestError(403, 'no', 'qr_passkey_required'))).toBeUndefined()
    const expired = renderToStaticMarkup(<QrOutcome outcome="expired" reset={vi.fn()} />)
    expect(expired).toContain('Code expired')
    expect(expired).not.toContain('Approve sign-in')
    expect(renderToStaticMarkup(<QrOutcome outcome="used" reset={vi.fn()} />)).toContain('href="/settings/security"')
  })

  it('confirms that a denied device was not signed in', () => {
    const html = renderToStaticMarkup(<QrOutcome outcome="denied" reset={vi.fn()} />)
    expect(html).toContain('Sign-in blocked')
    expect(html).toContain('That device was not signed in.')
    expect(html).toContain('role="status"')
  })
})
