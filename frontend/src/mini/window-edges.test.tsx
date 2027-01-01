// @vitest-environment jsdom
import { act } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, click, dialog, field, fire, held, page, refusal, routes, sent, settle, setup, show, shows, submit, type, until } from '../../test/harness'
import { MiniWindow } from './window'
import type { MiniApp } from './api'

setup()

const origin = 'https://demo.21app.uz'
const app = { id: 'a1', slug: 'demo', name: 'Demo app', description: 'x', url: `${origin}/`, position: 0, test: false, consent: 'none' } as MiniApp
const launch = { url: app.url, data: 'signed' }
const close = vi.fn()
const viewer = { account: 'me', student: { nickname: 'neo' } }
const window_ = (extra: { from?: DOMRect; closing?: boolean; closed?: () => void } = {}) => show(<MiniWindow app={app} viewer={viewer} close={close} {...extra} />)
const frame = () => document.querySelector('iframe')!
const post = () => vi.spyOn(frame().contentWindow!, 'postMessage').mockImplementation(() => undefined)
const say = async (data: object) => {
  await act(async () => { window.dispatchEvent(new MessageEvent('message', { data, origin, source: frame().contentWindow })) })
  await settle()
}
const ready = () => say({ type: '21id:ready' })

beforeEach(() => {
  close.mockReset()
  routes['POST /mini-apps/a1/launch'] = launch
})

describe('the mini-app window', () => {
  it('grows from the icon and shrinks back into it', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
    let finish!: () => void
    const cancel = vi.fn()
    const animate = vi.fn<(frames: Keyframe[]) => object>(() => ({ finished: new Promise<void>(resolve => { finish = resolve }), cancel }))
    Element.prototype.animate = animate as unknown as typeof Element.prototype.animate
    const closed = vi.fn()
    const from = { left: 10, top: 20, width: 50, height: 50 } as DOMRect
    await window_({ from, closed })
    expect(String(animate.mock.calls[0][0]![0]!.transform)).toContain('scale(')
    await window_({ from, closed, closing: true })
    finish()
    await settle()
    expect(closed).toHaveBeenCalled()
    delete (Element.prototype as Partial<Element>).animate
  })

  it('closes at once without animation', async () => {
    const closed = vi.fn()
    await window_({ closed })
    await window_({ closed, closing: true })
    expect(closed).toHaveBeenCalled()
  })

  it('gives focus back to what opened it', async () => {
    const trigger = document.body.appendChild(document.createElement('button'))
    trigger.focus()
    await window_()
    expect(document.activeElement).not.toBe(trigger)
    await show(null)
    expect(document.activeElement).toBe(trigger)
  })

  it('stops the spinner when the frame loads and closes on Escape only itself', async () => {
    await window_()
    await fire(frame(), new Event('load'))
    expect(document.querySelector('.mini-state')).toBeNull()
    await click('Report app')
    const nested = [...document.querySelectorAll('dialog')].at(-1)!
    await fire(nested, new Event('cancel', { bubbles: true, cancelable: true }))
    expect(close).not.toHaveBeenCalled()
    await fire(dialog(), new Event('cancel', { bubbles: true, cancelable: true }))
    expect(close).toHaveBeenCalled()
  })

  it('keeps the report open when it cannot be sent', async () => {
    routes['POST /mini-apps/a1/report'] = refusal(500, 'Cannot report')
    await window_()
    await click('Report app')
    await type('reason', 'it is broken')
    await submit(field('reason'))
    await shows('Cannot report')
    routes['POST /mini-apps/a1/report'] = () => null
    await submit(field('reason'))
    await shows('Thank you. An administrator will check the report.')
    expect(sent('POST', '/mini-apps/a1/report')[1].body).toEqual({ reason: 'it is broken' })
  })

  it('opens an outside link through Telegram, or the browser', async () => {
    const openLink = vi.fn()
    window.Telegram = { WebApp: { initData: 'x', openLink } as never }
    await window_()
    await ready()
    await say({ type: '21id:open-link', url: 'https://out.example/page' })
    await shows('Open this link?')
    await click('Open link')
    expect(openLink).toHaveBeenCalledWith('https://out.example/page')
    delete window.Telegram
    await say({ type: '21id:open-link', url: 'https://out.example/page' })
    await click('Cancel')
    expect(page()).not.toContain('Open this link?')
  })

  it('drops stale answers: a reload over a slow launch, and a refresh after closing', async () => {
    const slow = held(launch)
    routes['POST /mini-apps/a1/launch'] = slow.route
    await window_()
    routes['POST /mini-apps/a1/launch'] = launch
    await click('Reload app')
    await slow.release({ url: 'https://evil.example/', data: 'x' })
    expect(frame().getAttribute('src')).toBe(app.url)
    const second = held(launch)
    routes['POST /mini-apps/a1/launch'] = second.route
    const messages = post()
    await say({ type: '21id:refresh-launch' })
    await say({ type: '21id:refresh-launch' })
    expect(sent('POST')).toHaveLength(3)
    await show(null)
    await second.release()
    expect(messages).not.toHaveBeenCalled()
  })

  it('asks for consent again when a refresh needs it', async () => {
    await window_()
    routes['POST /mini-apps/a1/launch'] = refusal(409, 'x', 'consent_required', { scopes: [{ id: 'email', title: 'Email', description: '', sensitive: false }] })
    post()
    await say({ type: '21id:refresh-launch' })
    await until(() => document.querySelector('input[name=scope]'), 'consent')
    expect(document.querySelector('iframe')).toBeNull()
    expect(button('Close app')).toBeTruthy()
  })
})
