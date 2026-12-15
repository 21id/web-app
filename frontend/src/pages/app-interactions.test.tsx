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
  it('links a pending request to its encoded edit route and pre-fills the form', () => {
    const props = { apps: [app], account: 'student-id', save: vi.fn(), busy: false, error: '' }
    const details = renderToStaticMarkup(<Applications {...props} path={appPath} />)
    const editor = renderToStaticMarkup(<Applications {...props} path={appPath + '/edit'} />)

    expect(details).toContain('href="' + appPath + '/edit"')
    expect(editor).toContain('Edit app request')
    expect(editor).toMatch(/<input[^>]*name="name"[^>]*value="Example app"/)
    expect(editor).toMatch(/<input[^>]*name="redirect_uri"[^>]*value="https:\/\/example.org\/callback"/)
    expect(editor).toMatch(/<button type="submit"[^>]*>Save changes<\/button>/)
  })
})

describe('Face ID consent controls', () => {
  const callbacks = { start: vi.fn(), close: vi.fn() }

  it('exposes separate accessible controls for consenting and starting practice', () => {
    const consent = renderToStaticMarkup(<FaceIntro {...callbacks} available />)
    const practice = renderToStaticMarkup(<FaceIntro {...callbacks} practice />)

    expect(consent).toContain('aria-label="Agree to use Face ID" aria-describedby="face-consent-note"')
    expect(consent).toContain('Enrollment captures an encrypted face reference')
    expect(consent).not.toContain('passkey')
    expect(practice).toContain('aria-label="Start camera practice" aria-describedby="face-consent-note"')
    expect(practice).not.toContain('Agree to use Face ID')
    expect(callbacks.start).not.toHaveBeenCalled()
  })

  it('links to Devices when Face ID and practice are unavailable', () => {
    const html = renderToStaticMarkup(<FaceIntro {...callbacks} />)

    expect(html).toContain('href="/devices"')
    expect(html).not.toContain('face-slide-knob')
  })
})
