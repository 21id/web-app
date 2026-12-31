// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, field, find, fire, held, offline, page, refusal, reply, routes, sent, setup, settle, show, shows, submit, type, until, writes } from '../../test/harness'
import { choose, fakeCamera, fakeCanvas, fakeImages, fakePasskeys, FakeStream, noCamera } from '../../test/media'
import { HardwareDevices, HardwareLogin } from './hardware'
import { ScanPage } from './scan'

const decode = vi.hoisted(() => vi.fn())
vi.mock('jsqr', () => ({ default: decode }))

setup()

const token = 'a'.repeat(43)
const publicUrl = 'https://21id.uz/neo'
const options = { ceremony: 'c1', publicKey: {} }
const poll = () => settle(1850)

describe('signing in with a passkey or card', () => {
  it('registers the browser’s answer and completes the sign-in', async () => {
    fakePasskeys()
    routes['POST /hardware/login/options'] = options
    routes['POST /hardware/login/verify'] = {}
    const complete = vi.fn(async () => undefined)
    await show(<HardwareLogin card={false} complete={complete} />)
    await click('Sign in with a passkey')
    expect(sent('POST', '/hardware/login/verify')[0].body).toEqual({ ceremony: 'c1', credential: { id: 'credential' } })
    expect(complete).toHaveBeenCalled()
  })

  it.each([
    [new DOMException('x', 'NotAllowedError'), 'Verification cancelled.'],
    [new DOMException('x', 'InvalidStateError'), 'This device already has a passkey'],
    [new Error('Key is broken'), 'Key is broken'],
  ])('explains a passkey window that did not work: %#', async (error, message) => {
    const ask = fakePasskeys()
    ask.mockRejectedValue(error)
    routes['POST /hardware/login/options'] = options
    const complete = vi.fn()
    await show(<HardwareLogin card={false} complete={complete} />)
    await click('Sign in with a passkey')
    await shows(message)
    expect(complete).not.toHaveBeenCalled()
  })

  it('says when the browser has no passkeys', async () => {
    await show(<HardwareLogin card={false} complete={vi.fn()} />)
    await click('Sign in with a passkey')
    await shows('Open 21ID in a browser that supports passkeys.')
  })

  it('waits for the phone to approve', async () => {
    routes['POST /hardware/phone/start'] = { scan: 's', poll: 'p' }
    const statuses = ['pending', 'approved']
    routes['POST /hardware/phone/poll'] = () => ({ status: statuses.shift() })
    const complete = vi.fn(async () => undefined)
    await show(<HardwareLogin card={false} complete={complete} />)
    await click('Sign in with a passkey on your phone')
    await shows('Only approve a request you started.')
    await poll()
    await poll()
    expect(complete).toHaveBeenCalledTimes(1)
  }, 10_000)

  it('closes the phone request when it is denied or cannot start', async () => {
    routes['POST /hardware/phone/start'] = refusal(429, 'Too many requests')
    await show(<HardwareLogin card={false} complete={vi.fn()} />)
    await click('Sign in with a passkey on your phone')
    await shows('Too many requests')
    routes['POST /hardware/phone/start'] = { scan: 's', poll: 'p' }
    routes['POST /hardware/phone/poll'] = { status: 'denied' }
    await click('Sign in with a passkey on your phone')
    await poll()
    await shows('Phone sign-in expired or was denied.')
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('signs in from an approved reader and cancels the request when closed', async () => {
    routes['POST /hardware/card/options'] = { ceremony: 'card1' }
    routes['POST /hardware/card/poll'] = { status: 'approved' }
    routes['POST /hardware/card/cancel'] = refusal(500, 'ignored')
    const complete = vi.fn(async () => undefined)
    await show(<HardwareLogin card complete={complete} />)
    await click('Sign in with a 21ID card')
    await click('Close', dialog())
    expect(sent('POST', '/hardware/card/cancel')[0].body).toEqual({ ceremony: 'card1' })
    await click('Sign in with a 21ID card')
    await poll()
    expect(complete).toHaveBeenCalled()
  })

  it('reports an expired reader request', async () => {
    routes['POST /hardware/card/options'] = { ceremony: 'card1' }
    routes['POST /hardware/card/poll'] = { status: 'expired' }
    await show(<HardwareLogin card complete={vi.fn()} />)
    await click('Sign in with a 21ID card')
    await poll()
    await shows('Reader request expired.')
  })
})

describe('passkeys of the account', () => {
  const devices = { devices: [{ id: 'k1', label: 'Phone', created_at: '2026-01-01T00:00:00Z' }, { id: 'k2', label: 'Gone', created_at: '2026-01-01T00:00:00Z', revoked_at: 'x' }] }

  it('lists working keys, adds a named one and revokes', async () => {
    fakePasskeys()
    routes['POST /hardware/devices'] = devices
    routes['POST /hardware/register/options'] = options
    routes['POST /hardware/register/verify'] = {}
    routes['POST /hardware/revoke'] = refusal(403, 'Not allowed to revoke')
    await show(<HardwareDevices account="a1" />)
    await shows('Phone')
    expect(page()).not.toContain('Gone')
    await click('Revoke')
    await shows('Not allowed to revoke')
    expect(sent('POST', '/hardware/revoke')[0].body).toEqual({ id: 'k1' })
    await click('Add a passkey')
    await type(field('Device name'), '  Laptop ')
    await submit(field('Device name'))
    expect(sent('POST', '/hardware/register/verify')[0].body).toMatchObject({ label: 'Laptop' })
    expect(sent('POST', '/hardware/register/verify')[0].account).toBe('a1')
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('offers one line in the welcome steps and reports a failed load', async () => {
    routes['POST /hardware/devices'] = { devices: [] }
    await show(<HardwareDevices account="a1" choice />)
    await shows('Sign in with your device’s screen lock')
    await click('Add a passkey')
    await click('Close', dialog())
    routes['POST /hardware/devices'] = offline()
    await show(<HardwareDevices key="x" account="a2" choice />)
    await shows('Failed to fetch')
    routes['POST /hardware/devices'] = { devices: [] }
    await show(<HardwareDevices key="y" account="a3" />)
    await shows('No passkeys yet.')
  })
})

const request = { name: 'Lunch', domain: 'lunch.example', scopes: ['profile', 'x.pay'], expires_at: new Date(Date.now() + 60_000).toISOString(), secure: false, device: 'Safari', ip: '10.0.0.1', city: 'Tashkent', country: 'UZ' }
const scopeList = [{ id: 'x.pay', titles: { en: 'Pay for you' }, sensitive: true, provider: { name: 'Bank' } }]
/** The approval screen for a code carried in the address. */
async function approve(preview: object = request, hardware = false) {
  history.replaceState(null, '', `/scan#${token}`)
  routes['GET /auth/scopes'] = scopeList
  routes['POST /qr/preview'] = preview
  await show(<ScanPage account="a1" nickname="neo" hardware={hardware} publicUrl={publicUrl} />)
}

describe('approving a sign-in by QR code', () => {
  it('shows who is asking and approves once on a double click', async () => {
    const slow = held()
    routes['POST /qr/decision'] = slow.route
    await approve()
    await shows('Unverified application')
    await shows('Pay for you (through Bank) · Sensitive')
    await shows('Tashkent, UZ')
    const yes = button('Approve sign-in')
    await click(yes)
    await click(yes)
    await shows('Sending your decision…')
    await slow.release()
    expect(sent('POST', '/qr/decision')).toHaveLength(1)
    expect(sent('POST', '/qr/decision')[0].body).toEqual({ token, approve: true })
    expect(sent('POST', '/qr/decision')[0].account).toBe('a1')
    await shows('Sign-in approved')
    await click('Scan another code')
    expect(location.hash).toBe('')
    expect(find('Open camera')).toBeTruthy()
  })

  it('blocks a device that is not the student’s', async () => {
    routes['POST /qr/decision'] = {}
    await approve({ ...request, secure: true, scopes: [], device: null, ip: null, city: null, country: null })
    await shows('Secure application')
    await shows('Unknown')
    await click('This isn’t me')
    expect(sent('POST', '/qr/decision')[0].body).toEqual({ token, approve: false })
    await shows('Sign-in blocked')
  })

  it.each([
    [refusal(410, 'x', 'qr_expired'), 'Code expired'],
    [refusal(409, 'x', 'qr_used'), 'Code already used'],
  ])('says when the code can no longer be used: %#', async (route, title) => {
    await approve(route)
    await shows(title)
  })

  it('expires the request on screen', async () => {
    await approve({ ...request, expires_at: new Date(Date.now() + 40).toISOString() })
    await until(() => page().includes('Code expired'))
  })

  it('offers to check again after a failed preview', async () => {
    await approve(refusal(500, 'Preview failed'))
    await shows('Preview failed')
    routes['POST /qr/preview'] = request
    await click('Try again')
    await shows('Approve sign-in?')
  })

  it('keeps the request open when the decision fails, and needs a passkey when told to', async () => {
    fakePasskeys()
    routes['POST /qr/decision'] = refusal(403, 'x', 'qr_passkey_required')
    routes['POST /hardware/approve-qr/begin'] = options
    routes['POST /hardware/approve-qr/finish'] = refusal(409, 'x', 'qr_used')
    await approve(request, true)
    await click('Approve sign-in')
    await shows('Approve this request with a passkey.')
    await click('Approve with a passkey')
    expect(sent('POST', '/hardware/approve-qr/begin')[0].body).toEqual({ scan: token })
    await shows('Code already used')
    expect(find('Open Security')?.getAttribute('href')).toBe('/settings/security')
  })

  it('allows only a passkey for a portal sign-in', async () => {
    fakePasskeys()
    routes['POST /hardware/approve-qr/begin'] = options
    routes['POST /hardware/approve-qr/finish'] = {}
    await approve({ ...request, purpose: 'portal_passkey' }, true)
    expect(find('Approve sign-in')).toBeUndefined()
    await click('Approve with a passkey')
    await shows('Return to the other device to continue in the portal.')
    await click('Scan another code')
    await approve({ ...request, purpose: 'portal_passkey' })
    await show(<ScanPage key="again" account="a1" nickname="neo" publicUrl={publicUrl} />)
    await shows('Passkey sign-in is unavailable')
  })
})

describe('getting the code onto this device', () => {
  const open = async (url = '/scan') => {
    history.replaceState(null, '', url)
    routes['GET /auth/scopes'] = () => reply(500)
    routes['POST /qr/preview'] = request
    await show(<ScanPage account="a1" nickname="neo" publicUrl={publicUrl} />)
  }

  it('accepts only a 21ID link, pasted or arriving in the address', async () => {
    await open('/scan#nonsense')
    await shows('This sign-in link is invalid.')
    await type(field('Or paste a sign-in link'), 'https://evil.example/scan#' + token)
    await submit(field('Or paste a sign-in link'))
    await shows('This is not a 21ID sign-in QR code')
    history.replaceState(null, '', `/scan#${token}`)
    await fire(window, new Event('hashchange'))
    await shows('Approve sign-in?')
    expect(sent('POST', '/qr/preview')).toHaveLength(1)
  })

  it('reads a picture of the code', async () => {
    fakeImages(2000, 1000)
    fakeCanvas()
    await open()
    const input = document.querySelector<HTMLInputElement>('input[type=file]')!
    const picture = () => fire(input, choose(input, new File(['x'], 'qr.png', { type: 'image/png' })))
    decode.mockReturnValueOnce(null)
    await picture()
    await shows('No QR code found.')
    fakeImages(10, 10, async () => { throw new Error('broken') })
    await picture()
    await shows('Unable to read this image.')
    fakeImages(10, 10)
    decode.mockReturnValue({ data: `https://app.21id.uz/scan#${token}` })
    await click('Upload QR image')
    await picture()
    await shows('Approve sign-in?')
  })

  it('scans with the camera and releases it', async () => {
    const stream = new FakeStream()
    const camera = fakeCamera(async () => stream)
    fakeCanvas()
    decode.mockReturnValueOnce(null).mockReturnValue({ data: `${location.origin}/scan#${token}` })
    await open()
    expect(camera).not.toHaveBeenCalled()
    await click('Open camera')
    await until(() => page().includes('Approve sign-in?'), 'scanned')
    expect(stream.stopped).toBe(true)
  })

  it.each([
    ['NotAllowedError', 'Camera access was denied.'],
    ['NotFoundError', 'No camera found.'],
    ['NotReadableError', 'Unable to open the camera.'],
  ])('explains a %s from the camera', async (name, message) => {
    fakeCamera(async () => { throw new DOMException('x', name) })
    await open()
    await click('Open camera')
    await shows(message)
  })

  it('says when the page cannot ask for a camera', async () => {
    vi.stubGlobal('isSecureContext', false)
    await open()
    await click('Open camera')
    await shows('The camera needs a secure (HTTPS) connection.')
    await click('Stop camera')
    vi.stubGlobal('isSecureContext', true)
    noCamera()
    await click('Open camera')
    await shows('This app can’t use the camera.')
  })

  it('releases the camera when stopped and shows the student’s own QR', async () => {
    const stream = new FakeStream()
    fakeCamera(async () => stream)
    fakeCanvas()
    decode.mockReturnValue(null)
    await open()
    await click('Open camera')
    await until(() => Boolean(document.querySelector('video')?.srcObject), 'streaming')
    await click('Show my QR')
    expect(stream.stopped).toBe(true)
    expect(dialog()?.querySelector('a')?.getAttribute('href')).toBe(publicUrl)
  })

  it('falls back to the in-app camera when Telegram’s scanner throws, and offers it by hand', async () => {
    const stream = new FakeStream()
    const camera = fakeCamera(async () => stream)
    fakeCanvas()
    decode.mockReturnValue({ data: 'https://elsewhere.example' })
    const popup = vi.fn()
    Object.assign(window, { Telegram: { WebApp: { initData: 'x', isVersionAtLeast: () => true, showScanQrPopup: popup } } })
    await open()
    expect(camera).not.toHaveBeenCalled()
    popup.mockImplementation(() => { throw new Error('WebAppMethodUnsupported') })
    await click('Scan QR code')
    // Camera values pass the same check as Telegram's.
    await until(() => page().includes('This is not a 21ID sign-in QR code'), 'read by the fallback')
    expect(stream.stopped).toBe(true)
    decode.mockReturnValue({ data: `${location.origin}/scan#${token}` })
    await click('Use in-app camera')
    await until(() => page().includes('Approve sign-in?'), 'opened by hand')
    expect(camera).toHaveBeenCalledTimes(2)
    delete (window as { Telegram?: unknown }).Telegram
  })

  it('explains a camera that does not open and can be stopped', async () => {
    fakeCamera(async () => { throw new Error('broken') })
    await open()
    await click('Open camera')
    await shows('Unable to open the camera.')
    await click('Stop camera')
    expect(page()).not.toContain('Unable to open the camera.')
    expect(writes()).toHaveLength(0)
  })

  it('uses Telegram’s scanner inside Telegram, keeping it open for other codes', async () => {
    let read!: (value: string) => boolean | void
    const close = vi.fn()
    vi.stubGlobal('Telegram', undefined)
    Object.assign(window, { Telegram: { WebApp: { initData: 'x', isVersionAtLeast: () => true, showScanQrPopup: (_: unknown, callback: typeof read) => { read = callback }, closeScanQrPopup: close } } })
    await open()
    expect(read('https://elsewhere.example')).toBe(false)
    expect(close).not.toHaveBeenCalled()
    await click('Scan QR code')
    let accepted
    await act(async () => { accepted = read(`https://app.21id.uz/scan#${token}`) })
    expect(accepted).toBe(true)
    expect(close).toHaveBeenCalled()
    await shows('Approve sign-in?')
    delete (window as { Telegram?: unknown }).Telegram
  })
})
