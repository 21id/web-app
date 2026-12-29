// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import { button, click, dialog, find, fire, held, offline, page, refusal, routes, sent, settle, setup, show, shows, until } from '../../test/harness'
import { Home } from '../pages/home'

setup()

const student: Student = {
  id: 'me', nickname: 'neo', name: 'Thomas', surname: 'Anderson', phone_number: '', isic: '', photo_url: '/me.jpg', campus: 'Tashkent', wave: 'W1',
  tribe_logo: '', communities: [], card: { student_id: '01 001 001', document: 'DTAS 000001', spic: '1' }, language: 'en', telegram_linked: true,
  public_profile: { enabled: false, url: null }, accounts: [], devices: [], grants_available: true, grants: [], apps: [],
}
const widget = {
  id: 'w1', key: 'pulse', app: { id: 'a1', slug: 'pulse', name: 'Pulse app', icon_url: '' }, title: 'Campus pulse', description: 'What is on',
  sizes: ['small', 'wide'] as const, refresh_seconds: 300, has_data: true, frame_url: 'https://pulse.21app.uz/widget', open: '/today',
}
const scope = { id: 'email', title: 'Email', description: 'Your email', sensitive: false, locked: false }
const listed = { id: scope.id, title: scope.title, description: scope.description, sensitive: scope.sensitive }
const offered = { ...widget, scopes: [listed], demo: {} }
const miniApp = (n: number, extra: object = {}) => ({ id: 'a' + n, slug: 'app' + n, name: 'App ' + n, description: '', url: 'https://app.21app.uz/', position: n, test: false, consent: 'none', ...extra })
const builtin = (ref: string, size = 'wide') => ({ id: 'builtin:' + ref, kind: 'builtin', ref, size })
const placed = (n = 1, extra: object = {}) => ({ id: 'app:w' + n, kind: 'app', ref: 'w' + n, size: 'small', widget: { ...widget, id: 'w' + n, title: 'Widget ' + n, consent: 'none' }, ...extra })
type Saved = { revision: number; items: { kind: 'builtin' | 'app'; ref: string; size: string }[] }

const screen = (items: object[], revision = 3) => { routes['GET /me/dashboard'] = { revision, items } }
const order = () => [...document.querySelectorAll('[data-item]')].map(node => node.getAttribute('data-item'))
const tile = (id: string) => document.querySelector<HTMLElement>(`[data-item="${id}"]`)!
const focused = () => document.activeElement?.getAttribute('aria-label')

beforeEach(() => {
  routes['GET /me/notices'] = { items: [] }
  routes['GET /mini-apps'] = { items: [] }
  routes['GET /public/widgets'] = { items: [offered] }
  screen([builtin('card'), builtin('quick'), builtin('todo')])
  routes['PUT /me/dashboard'] = call => {
    const { revision, items } = call.body as Saved
    return { revision: revision + 1, items: items.map(item => ({ ...item, id: item.kind + ':' + item.ref })) }
  }
})
const open = async (extra: Partial<Student> = {}, faceAvailable?: boolean) => {
  await show(<Home student={{ ...student, ...extra }} faceAvailable={faceAvailable} />)
  await until(() => order().length || document.querySelector('.empty'), 'screen')
}
const edit = async (extra: Partial<Student> = {}) => { await open(extra); await click('Edit screen') }

describe('blocks of the home screen', () => {
  it('lists what waits for the student, two at first and all on request', async () => {
    const app = (id: string, status: string) => ({ id, name: 'Bot ' + id, status })
    await open({ name: '', photo_url: '', telegram_linked: false, card: null, face_enrolled: false,
      apps: [app('p', 'pending'), app('r', 'rejected'), app('a', 'approved')] as unknown as Student['apps'] }, true)
    await shows('Show all: 6')
    expect(page()).toContain('Card not issued yet')
    expect(page()).toContain('Hi, neo')
    expect(document.querySelectorAll('.todo li')).toHaveLength(2)
    await click('Show all: 6')
    expect([...document.querySelectorAll('.todo strong')].map(node => node.textContent))
      .toEqual(['Bot r', 'Complete your name', 'Add a photo', 'Link Telegram', 'Set up face sign-in', 'Bot p'])
  })

  it('says nothing is waiting, and gives a large tile more room', async () => {
    screen([builtin('todo', 'large')])
    await open({ face_enrolled: true }, true)
    await shows('Nothing is waiting for you.')
  })

  it('tilts the card under a mouse, not under a finger', async () => {
    await open({ name: '', surname: '' })
    const card = document.querySelector<HTMLElement>('.home-card')!
    vi.spyOn(card, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, width: 200, height: 100 } as DOMRect)
    const move = (pointerType: string) => fire(card, new PointerEvent('pointermove', { bubbles: true, pointerType, clientX: 200, clientY: 0 }))
    await move('touch')
    expect(card.style.getPropertyValue('--tilt-y')).toBe('')
    await move('mouse')
    expect(card.style.getPropertyValue('--tilt-y')).toBe('3.5deg')
    expect(card.style.getPropertyValue('--tilt-x')).toBe('3.5deg')
    await fire(card, new PointerEvent('pointerout', { bubbles: true, pointerType: 'mouse' }))
    expect(card.style.getPropertyValue('--tilt-y')).toBe('')
  })

  it('puts recently used apps first and offers more in a large tile', async () => {
    screen([builtin('apps', 'large')])
    localStorage.setItem('21id:recent-apps:me', JSON.stringify(['app5', 'gone']))
    routes['GET /mini-apps'] = { items: [1, 2, 3, 4, 5, 6].map(n => miniApp(n)).reverse() }
    await open()
    await shows('Recently used')
    const names = [...document.querySelectorAll('.home-apps li')].map(node => node.textContent)
    expect(names).toHaveLength(6)
    expect(names[0]).toContain('App 5')
    expect(names[1]).toContain('App 1')
  })

  it('says when there are no apps yet, and retries a failed list', async () => {
    screen([builtin('apps'), builtin('account')])
    routes['GET /mini-apps'] = refusal(500, 'Apps are down')
    await open()
    await shows('Apps are down')
    routes['GET /mini-apps'] = { items: [] }
    await click('Try again', tile('builtin:apps'))
    await shows('Apps appear here after an administrator approves them.')
    expect(find('Developer console', tile('builtin:account'))).toBeUndefined()
    expect(tile('builtin:account').querySelector('a[href="/apps"]')).toBeTruthy()
  })
})

describe('arranging the screen', () => {
  it('keeps focus on a usable arrow at either end and ignores the dead one', async () => {
    await edit()
    await click('Move Quick actions up')
    expect(focused()).toBe('Move Quick actions down')
    await click('Move Quick actions up')
    expect(order()).toEqual(['builtin:quick', 'builtin:card', 'builtin:todo'])
    await click('Move Quick actions down')
    expect(focused()).toBe('Move Quick actions down')
    await click('Move Quick actions down')
    expect(focused()).toBe('Move Quick actions up')
    expect(page()).toContain('Quick actions moved to position 3')
  })

  it('changes a size, empties the screen and resets it', async () => {
    screen([builtin('card')])
    routes['DELETE /me/dashboard'] = refusal(500, 'Cannot reset')
    await edit()
    await click(tile('builtin:card').querySelector<HTMLElement>('.size-choice button:last-child, [role=radio]:last-child') ?? button('Large', tile('builtin:card')))
    await click('Reset')
    await click('Cancel', dialog())
    expect(sent('DELETE')).toHaveLength(0)
    await click('Reset')
    await click('Reset screen')
    await shows('Cannot reset')
    await click('Remove Student card')
    await shows('Add blocks and widgets, or reset the screen.')
    await click('Done')
    await shows('Choose “Edit screen” to add something.')
  })

  it('saves nothing when nothing changed, and keeps a failed edit', async () => {
    await edit()
    await click('Done')
    expect(sent('PUT')).toHaveLength(0)
    await click('Edit screen')
    await click('Remove To do')
    routes['PUT /me/dashboard'] = refusal(500, 'Cannot save')
    await click('Done')
    await shows('Cannot save')
    expect(order()).toEqual(['builtin:card', 'builtin:quick'])
    await click('Cancel')
    expect(order()).toEqual(['builtin:card', 'builtin:quick', 'builtin:todo'])
    expect(page()).not.toContain('Cannot save')
  })

  it('sends one save for a double click', async () => {
    const slow = held({ revision: 4, items: [builtin('card'), builtin('quick')] })
    routes['PUT /me/dashboard'] = slow.route
    await edit()
    await click('Remove To do')
    const done = button('Done')
    done.click()
    done.click()
    await settle()
    expect(sent('PUT')).toHaveLength(1)
    await slow.release()
  })

  it('takes out widgets that are gone when the layout is refused, and can take the server version', async () => {
    screen([builtin('card'), placed(1), placed(2), placed(3, { widget: undefined, unavailable: true })])
    await edit()
    expect(page()).toContain('Unavailable widget')
    expect(page()).toContain('This widget is not available now.')
    await click('Move Widget 1 down')
    routes['PUT /me/dashboard'] = refusal(422, 'x', 'invalid_layout')
    routes['GET /public/widgets'] = { items: [] }
    screen([builtin('card'), placed(1)], 8)
    await click('Done')
    await shows('Some widgets are not available any more')
    expect(order()).toEqual(['builtin:card', 'app:w1'])
    await click('Use the other version')
    expect(page()).not.toContain('Some widgets are not available')
    expect(button('Edit screen')).toBeTruthy()
  })

  it('removes an unavailable widget outside edit mode and says when that fails', async () => {
    screen([placed(3, { widget: undefined, unavailable: true })])
    await open()
    routes['PUT /me/dashboard'] = refusal(500, 'Cannot remove')
    await click('Remove')
    await shows('Cannot remove')
    expect(order()).toEqual(['app:w3'])
  })
})

describe('adding to the screen', () => {
  const add = async (items: object[] = [builtin('card')]) => { screen(items); await edit(); await click('Add') }

  it('adds a block, then a widget that needs no permission', async () => {
    routes['GET /mini-apps'] = { items: [miniApp(1)] }
    await add()
    await click('Add To do', dialog())
    expect(order()).toEqual(['builtin:card', 'builtin:todo'])
    expect(page()).toContain('To do added')
    await click('Add')
    await until(() => find('Add Campus pulse'), 'widgets')
    await click('Add Campus pulse')
    expect(order()).toEqual(['builtin:card', 'builtin:todo', 'app:w1'])
    await click('Add')
    await shows('You have added every widget.')
  })

  it('asks for permissions first, and adds nothing when cancelled', async () => {
    routes['GET /mini-apps'] = { items: [miniApp(1, { id: 'a1', consent: 'required' })] }
    routes['POST /mini-apps/a1/launch'] = refusal(409, 'x', 'consent_required', { scopes: [scope] })
    routes['POST /mini-apps/a1/consent'] = () => null
    await add()
    await click('Add Campus pulse')
    await click('Cancel', dialog())
    expect(order()).toEqual(['builtin:card'])
    await click('Add')
    await click('Add Campus pulse')
    await click('Allow and add')
    expect(order()).toEqual(['builtin:card', 'app:w1'])
  })

  it('says why a widget could not be added', async () => {
    routes['GET /mini-apps'] = refusal(500, 'Apps are down')
    await add()
    await click('Add Campus pulse')
    expect(dialog().textContent).toContain('Apps are down')
    expect(order()).toEqual(['builtin:card'])
  })

  it('retries the widget list and says when there are none', async () => {
    routes['GET /public/widgets'] = offline()
    await add()
    await shows('Failed to fetch')
    routes['GET /public/widgets'] = { items: [] }
    await click('Try again', dialog())
    await shows('No widgets yet')
    expect(dialog().querySelector('a[href="/widgets"]')).toBeNull()
  })

  it('stops at the limit of widgets', async () => {
    await add(Array.from({ length: 12 }, (_, n) => placed(n + 2)))
    await shows('Your home screen is full.')
    expect(button('Add Campus pulse').hasAttribute('disabled')).toBe(true)
    expect(button('Add To do').hasAttribute('disabled')).toBe(false)
  })
})

describe('dragging a tile by its grip', () => {
  let under: string | undefined
  const scrolled = vi.fn()
  beforeEach(async () => {
    under = undefined
    scrolled.mockReset()
    document.elementFromPoint = () => under ? tile(under) : null
    vi.stubGlobal('scrollBy', scrolled)
    await edit()
  })
  const grip = () => tile('builtin:card').querySelector<HTMLElement>('.tile-grip')!
  const pointer = (target: EventTarget, type: string, extra: PointerEventInit = {}) =>
    fire(target, new PointerEvent(type, { bubbles: true, cancelable: true, pointerId: 1, button: 0, clientX: 100, clientY: 300, ...extra }))
  const frames = () => settle(60)

  it('moves it onto the tile it is released over, ignoring other fingers', async () => {
    await pointer(grip(), 'pointerdown', { pointerType: 'touch' })
    under = 'builtin:todo'
    await pointer(window, 'pointermove', { pointerId: 2 })
    expect(tile('builtin:todo').hasAttribute('data-over')).toBe(false)
    await pointer(window, 'pointermove', { clientY: 400 })
    expect(tile('builtin:todo').hasAttribute('data-over')).toBe(true)
    expect(tile('builtin:card').style.transform).toBe('translate(0px, 100px)')
    await pointer(window, 'pointerup', { pointerId: 2 })
    expect(order()[0]).toBe('builtin:card')
    await pointer(window, 'pointerup')
    expect(order()).toEqual(['builtin:quick', 'builtin:todo', 'builtin:card'])
  })

  it('scrolls near the top and bottom edges', async () => {
    await pointer(grip(), 'pointerdown')
    await pointer(window, 'pointermove', { clientY: 10 })
    await frames()
    expect(scrolled.mock.calls.at(-1)![1]).toBeLessThan(0)
    await pointer(window, 'pointermove', { clientY: innerHeight - 10 })
    await frames()
    expect(scrolled.mock.calls.at(-1)![1]).toBeGreaterThan(0)
    await pointer(window, 'pointerup')
    expect(order()[0]).toBe('builtin:card')
  })

  it('gives up on Escape, on a cancelled gesture and over itself', async () => {
    await pointer(grip(), 'pointerdown')
    under = 'builtin:todo'
    await pointer(window, 'pointermove')
    await fire(window, new KeyboardEvent('keydown', { key: 'a' }))
    expect(tile('builtin:card').hasAttribute('data-dragged')).toBe(true)
    await fire(window, new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(tile('builtin:card').hasAttribute('data-dragged')).toBe(false)
    await pointer(window, 'pointerup')
    await pointer(grip(), 'pointerdown')
    await pointer(window, 'pointermove')
    await pointer(window, 'pointercancel')
    await pointer(grip(), 'pointerdown')
    under = 'builtin:card'
    await pointer(window, 'pointermove')
    await pointer(window, 'pointerup')
    expect(order()).toEqual(['builtin:card', 'builtin:quick', 'builtin:todo'])
  })

  it('ignores the right button and lets go when the screen closes mid-drag', async () => {
    await pointer(grip(), 'pointerdown', { button: 2 })
    expect(tile('builtin:card').hasAttribute('data-dragged')).toBe(false)
    await pointer(grip(), 'pointerdown')
    const dragged = tile('builtin:card')
    await pointer(window, 'pointermove', { clientY: 400 })
    await show(null)
    expect(dragged.style.transform).toBe('')
  })
})
