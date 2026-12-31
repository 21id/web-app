import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import type { Application } from '../api'
import { FaceIntro } from '../components/face'
import { Applications } from './apps'

const app: Application = {
  id: 'example / app',
  name: 'Example app',
  description: 'An app for students',
  url: 'https://example.org',
  domain: 'example.org',
  redirect_uri: 'https://example.org/callback',
  scopes: ['openid', 'email'],
  hosting: true,
  subdomain: 'example',
  status: 'pending',
  client_id: '',
}
const appPath = '/apps/example%20%2F%20app'

describe('student app request controls', () => {
  const props = { account: 'student-id', save: vi.fn(), busy: false, error: '', path: appPath }

  it('links a pending request to its encoded edit route', () => {
    expect(renderToStaticMarkup(<Applications {...props} apps={[app]} />)).toContain('href="' + appPath + '/edit"')
  })

  it('shows why an app was rejected and offers no developer tools', () => {
    const html = renderToStaticMarkup(<Applications {...props} apps={[{ ...app, status: 'rejected', review_reason: 'Broken callback' } as Application]} />)
    expect(html).toContain('This app was rejected: Broken callback')
    expect(html).not.toContain('API keys')
    expect(html).not.toContain('/edit"')
  })

  it('lets long cross-app scope ids wrap', () => {
    const scope = 'app.' + 'a'.repeat(32) + '.' + 'b'.repeat(32)
    expect(renderToStaticMarkup(<Applications {...props} apps={[{ ...app, scopes: [scope] }]} />)).toContain(`<span class="chip wrap">${scope}</span>`)
  })

  it('explains a suspension and hides the integration tools', () => {
    const html = renderToStaticMarkup(<Applications {...props} apps={[{ ...app, status: 'suspended', client_id: 'live', test_client_id: 'test' } as Application]} />)
    expect(html).toContain('This app is suspended: No reason given.')
    expect(html).not.toContain('Sandbox testing')
    expect(html).not.toContain('data-client-id')
  })
})

describe('Face ID consent controls', () => {
  const callbacks = { start: vi.fn(), close: vi.fn() }
  const terminals = { on: true, change: vi.fn(), error: '', retry: vi.fn() }

  it('exposes separate accessible controls for consenting and starting practice', () => {
    const consent = renderToStaticMarkup(<FaceIntro {...callbacks} available terminals={terminals} />)
    const practice = renderToStaticMarkup(<FaceIntro {...callbacks} practice />)

    expect(consent).toContain('aria-label="Agree to use Face ID" aria-describedby="face-consent-note"')
    expect(consent).toContain('We keep an encrypted face reference')
    expect(consent).not.toContain('passkey')
    expect(practice).toContain('aria-label="Start camera practice" aria-describedby="face-consent-note"')
    expect(practice).not.toContain('Agree to use Face ID')
    expect(callbacks.start).not.toHaveBeenCalled()
    // No consent before the student can see the switch it covers.
    expect(renderToStaticMarkup(<FaceIntro {...callbacks} available terminals={{ ...terminals, on: undefined }} />)).not.toContain('Agree to use Face ID')
  })

  it('links to Security when Face ID and practice are unavailable', () => {
    const html = renderToStaticMarkup(<FaceIntro {...callbacks} />)

    expect(html).toContain('href="/settings/security"')
    expect(html).not.toContain('face-slide-knob')
  })
})
