// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { button, click, fire, held, page, refusal, routes, sent, setup, show, shows, submit, type, until } from '../../test/harness'
import type { Student } from '../api'
import { PublicModule, PublicProfile, PublicProfileManager } from './public-profile'

setup()

const student = { id: 'me', nickname: 'neo', name: 'Thomas', surname: 'Anderson', photo_url: '' } as Student
const stats = { campus: 'Tashkent', wave: 'W1', projects: 2 }
const settings = (modules: object[]) => ({ settings: { enabled: true, show_name: true, show_photo: false, modules }, stats })
const order = () => [...document.querySelectorAll('[data-profile-module] h3')].map(node => node.textContent)

describe('editing the public profile', () => {
  const open = async (modules: object[]) => {
    routes['GET /public-profile'] = settings(modules)
    await show(<PublicProfileManager student={student} />)
    await until(() => document.querySelector('.public-editor'), 'editor')
  }

  it('adds, edits and removes projects and links', async () => {
    await open([{ type: 'portfolio', entries: [{ title: 'One', url: 'https://one.example', description: '' }, { title: 'Two', url: 'https://two.example', description: '' }] }, { type: 'social', entries: [] }])
    await type(document.querySelectorAll('.public-entry input')[0], 'First')
    await type(document.querySelectorAll('.public-entry textarea')[1], 'About two')
    await click('Add link')
    await click('Add link')
    const links = () => document.querySelectorAll('[data-profile-module="1"] .public-entry')
    await type(links()[1].querySelector('input[type=url]')!, 'https://git.example')
    await click('Remove link', links()[0])
    expect(links()).toHaveLength(1)
    await click('Remove project')
    routes['PATCH /public-profile'] = call => call.body as object
    await submit(button('Save changes'))
    expect(sent('PATCH')[0].body).toMatchObject({ modules: [
      { type: 'portfolio', entries: [{ title: 'Two', url: 'https://two.example', description: 'About two' }] },
      { type: 'social', entries: [{ title: '', url: 'https://git.example' }] },
    ] })
    await shows('Public profile saved.')
  })

  it('refuses a link that is not https and reports a failed save', async () => {
    await open([{ type: 'resume', summary: 'Hi', link: null }])
    await type(document.querySelector('.public-module-editor input[type=url]')!, 'http://cv.example')
    await submit(button('Save changes'))
    await shows('Use HTTPS links without usernames or passwords.')
    expect(sent('PATCH')).toHaveLength(0)
    await type(document.querySelector('.public-module-editor input[type=url]')!, '')
    routes['PATCH /public-profile'] = refusal(500, 'Cannot save the profile')
    await submit(button('Save changes'))
    await shows('Cannot save the profile')
    expect(sent('PATCH')[0].body).toMatchObject({ modules: [{ link: null }] })
  })

  it('reorders by dragging the handle with the primary button only', async () => {
    await open([{ type: 'stats' }, { type: 'social', entries: [] }])
    let target: number | undefined
    document.elementFromPoint = () => target === undefined ? null : document.querySelector(`[data-profile-module="${target}"]`)
    const handle = () => document.querySelector<HTMLElement>('.public-drag-handle')!
    handle().setPointerCapture = vi.fn()
    const pointer = (kind: string, extra: PointerEventInit = {}) => fire(handle(), new PointerEvent(kind, { bubbles: true, isPrimary: true, button: 0, pointerId: 1, ...extra }))
    await pointer('pointerdown', { button: 2 })
    target = 1
    await pointer('pointermove')
    expect(document.querySelector('[data-drop-target]')).toBeNull()
    await pointer('pointerdown')
    await pointer('pointermove', { pointerId: 2 })
    await pointer('pointerup', { pointerId: 2 })
    expect(order()).toEqual(['School 21 stats', 'Social links'])
    target = undefined
    await pointer('pointermove')
    await pointer('pointerup')
    expect(order()).toEqual(['School 21 stats', 'Social links'])
    target = 0
    await pointer('pointerdown')
    await pointer('pointerup')
    target = 1
    await pointer('pointerdown')
    await pointer('pointermove')
    await pointer('pointerup')
    expect(order()).toEqual(['Social links', 'School 21 stats'])
    await pointer('pointerdown')
    await pointer('lostpointercapture')
    expect(document.querySelector('[data-drop-target]')).toBeNull()
  })

  it('ignores answers that arrive after leaving', async () => {
    const slow = held()
    routes['GET /public-profile'] = slow.route
    await show(<PublicProfileManager student={student} />)
    await show(null)
    await slow.release(settings([]))
    routes['GET /public-profile'] = refusal(500, 'late')
    await show(<PublicProfileManager student={student} />)
    await show(null)
    routes['GET /p/neo'] = slow.route
    await show(<PublicProfile id="neo" />)
    await show(null)
    routes['GET /p/trin'] = refusal(500, 'late')
    await show(<PublicProfile id="trin" />)
    await show(null)
    expect(page()).toBe('')
  })

  it('leaves out statistics that did not come', async () => {
    await show(<PublicModule module={{ type: 'stats' }} preview={false} />)
    expect(page()).toBe('')
  })
})
