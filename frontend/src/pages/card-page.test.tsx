// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, find, fire, host, key, offline, page, refusal, routes, sent, setup, show, shows, until, writes } from '../../test/harness'
import type { Student } from '../api'
import { CardPage } from './card'

setup()

const card = { student_id: '01 001 001', document: 'DTAS 000001', spic: '12345', issued_at: '2026-02-03T10:00:00Z' }
const base = {
  id: 'me', nickname: 'anna', name: 'Anna', surname: 'Testova', school_name: '', school_surname: '', photo_url: '/a.jpg', wave: 'W', tribe_logo: '/t.svg', tribe_name: 'Fire',
  isic: '', public_profile: { url: 'https://21id.uz/p/anna' }, card,
} as unknown as Student
const reload = vi.fn(async () => undefined)
const open = (changes: object = {}) => show(<CardPage student={{ ...base, ...changes } as Student} reload={reload} />)
const artwork = () => until(() => page().includes('Front of School 21') || document.querySelector('.id-card-rotor'))
const rotor = () => document.querySelector<HTMLElement>('.id-card-rotor')!
const surface = () => {
  const node = document.querySelector<HTMLButtonElement>('.id-card-flip')!
  node.setPointerCapture = () => undefined
  for (const name of ['clientWidth', 'clientHeight']) Object.defineProperty(node, name, { configurable: true, value: 300 })
  return node
}
const pointer = (type: string, clientX: number, clientY = 0, extra: PointerEventInit = {}) =>
  fire(surface(), new PointerEvent(type, { bubbles: true, clientX, clientY, pointerId: 1, isPrimary: true, button: 0, ...extra }))

describe('a card that does not exist yet', () => {
  it.each([
    ['card_not_configured', 'not set up for cards yet'],
    ['card_numbers_exhausted', 'no card numbers left'],
    ['something_new', 'We could not issue your card.'],
  ])('explains %s and tries again on request', async (code, text) => {
    routes['POST /onboarding/complete'] = { steps: [], card_error: code }
    await open({ card: null })
    await shows(text)
    await click('Try again')
    expect(sent('POST', '/onboarding/complete')).toHaveLength(2)
    expect(reload).not.toHaveBeenCalled()
  })

  it('offers to try again without a connection', async () => {
    reload.mockClear()
    routes['POST /onboarding/complete'] = offline()
    await open({ card: null })
    await shows('We could not issue your card.')
    routes['POST /onboarding/complete'] = { steps: [], card_error: null }
    await click('Try again')
    expect(reload).toHaveBeenCalledOnce()
  })
})

describe('the digital card', () => {
  it('prints the number, the issue date, the ISIC and the profile link on the back', async () => {
    await open({ isic: 'S 123' })
    await artwork()
    const back = document.querySelector('.id-card-back desc')!.textContent
    expect(back).toContain('Issue date 03 02 2026')
    expect(back).toContain('ISIC number S 123')
    expect(back).toContain('QR code links to the public student profile.')
    expect(document.querySelector('.id-card-back svg[x="4651"] path')!.getAttribute('d')).toContain('M10 0h')
  })

  it('draws dashes and no barcode for what is missing, and says the profile is off', async () => {
    await open({ card: { ...card, student_id: 'pending', issued_at: null }, photo_url: '', tribe_logo: '', public_profile: { url: null } })
    await artwork()
    const back = document.querySelector('.id-card-back')!
    expect(back.querySelector('desc')!.textContent).toContain('Issue date —. ISIC number —.')
    expect(back.querySelector('svg[x="4651"]')).toBeNull()
    expect(back.textContent).toContain('Your public profile is off')
    expect(page()).toContain('Your card shows your initials until you add a photo.')
    await click('Show back')
    expect(back.getAttribute('aria-hidden')).toBe('false')
    await click('Show front')
    await click('Public profile')
    expect(dialog().textContent).toContain('Nobody can open this page yet.')
    expect(dialog().querySelector('a')!.textContent).toBe('Publish profile')
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
  })

  it.each(['/a.jpg', ''])('shares the public profile as a QR code (photo "%s")', async photo_url => {
    await open({ photo_url })
    await click('Public profile')
    expect(dialog().querySelector('a')!.getAttribute('href')).toBe(base.public_profile.url)
    expect(dialog().textContent).toContain('Public profile QR for anna')
    expect(dialog().querySelector('.public-share-qr image') !== null).toBe(Boolean(photo_url))
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('opens for inspection, flips there and closes', async () => {
    await open()
    await artwork()
    await click(button('Inspect card in 3D'))
    expect(dialog().textContent).toContain('Drag to rotate or tap to flip.')
    await click('Flip card to the back')
    expect(rotor().className).toContain('is-flipped')
    expect(find('Flip card to the front')).toBeTruthy()
    await click('Show front', dialog())
    await click('Show back', dialog())
    expect(rotor().className).toContain('is-flipped')
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
    expect(find('Inspect card in 3D')).toBeTruthy()
  })

  it('follows a drag, turns after a long one and does not count it as a tap', async () => {
    await open()
    await artwork()
    await pointer('pointerdown', 0)
    await pointer('pointermove', 3)
    expect(rotor().className).not.toContain('is-dragging')
    await pointer('pointermove', 100)
    expect(rotor().className).toContain('is-dragging')
    expect(rotor().style.transform).toContain('rotateY(100deg)')
    await pointer('pointerup', 100)
    await click(surface())
    expect(rotor().style.transform).toContain('rotateY(180deg)')
    expect(document.querySelector('dialog')).toBeNull()
    // A short one snaps back.
    await pointer('pointerdown', 0)
    await pointer('pointermove', 20)
    await pointer('pointerup', 20)
    expect(rotor().style.transform).toContain('rotateY(180deg)')
  })

  it('ignores other buttons and pointers, and resets when the capture is lost', async () => {
    await open()
    await artwork()
    await pointer('pointerdown', 0, 0, { button: 2 })
    await pointer('pointermove', 100)
    await pointer('pointerdown', 0, 0, { isPrimary: false })
    await pointer('pointerup', 100)
    expect(rotor().style.transform).toContain('rotateY(0deg)')
    await pointer('pointerdown', 0)
    await pointer('pointermove', 100, 0, { pointerId: 2 })
    await pointer('pointerup', 100, 0, { pointerId: 2 })
    expect(rotor().className).not.toContain('is-dragging')
    await pointer('pointermove', 1000)
    expect(rotor().style.transform).toContain('rotateY(175deg)')
    await pointer('lostpointercapture', 0)
    expect(rotor().style.transform).toContain('rotateY(0deg)')
  })

  it('tilts while inspected', async () => {
    await open()
    await artwork()
    await click(button('Inspect card in 3D'))
    await pointer('pointerdown', 0, 0)
    await pointer('pointermove', 0, -600)
    expect(rotor().style.transform).toContain('rotateX(48deg)')
    await pointer('pointerup', 0, -600)
    expect(rotor().style.transform).toContain('rotateX(0deg)')
  })

  it('explains the single-use code and shows why none could be made', async () => {
    routes['POST /verification'] = refusal(429, 'Too many codes')
    await open()
    await click('About single-use verification')
    expect(dialog().textContent).toContain('expires after 60 seconds')
    await click('Close', dialog())
    expect(document.querySelector('dialog')).toBeNull()
    await click('Reveal QR')
    expect(page()).toContain('Too many codes')
    expect(writes()).toHaveLength(1)
  })
})

describe('the two tabs', () => {
  it('switches by click and by arrow keys, keeping the address', async () => {
    for (const path of ['/issuance/orders', '/issuance/series']) routes[`GET ${path}`] = []
    routes['GET /physical'] = { rows: [] }
    history.replaceState(null, '', '/physical?series=x')
    await open()
    const tab = (name: string) => host.querySelector<HTMLButtonElement>(`#card-tab-${name}`)!
    expect(tab('physical').getAttribute('aria-selected')).toBe('true')
    await key(tab('physical'), 'Enter')
    expect(tab('physical').getAttribute('aria-selected')).toBe('true')
    await key(tab('physical'), 'ArrowRight')
    expect(tab('digital').getAttribute('aria-selected')).toBe('true')
    expect(document.activeElement).toBe(tab('digital'))
    expect(location.pathname + location.search).toBe('/card')
    await key(tab('digital'), 'ArrowLeft')
    expect(location.search).toBe('?tab=physical')
    await shows('Ordering is not open now')
    await click(tab('digital'))
    expect(location.search).toBe('')
  })
})
