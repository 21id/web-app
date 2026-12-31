// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Broadcast } from '../../api-admin'
import { click, dialog, field, fire, page, refusal, routes, sent, setup, settle, show, shows, type, writes } from '../../../test/harness'
import { MessageEditor } from './message-editor'

setup()

const draft: Broadcast = {
  id: 'm1', title: 'Exam week', texts: { en: 'Good luck' }, buttons: [],
  audience: { campuses: [], waves: [], parallels: [] }, is_default: false, position: null, status: 'draft',
  created_by: 'boss', created_at: '2026-01-02T03:00:00Z', started_at: null, finished_at: null, revision: 3,
  counts: { total: 0, delivered: 0, failed: 0, blocked: 0 },
}
const reach = { total: 42, telegram: 30, email: 9, portal_only: 3 }
const open = async (row: Partial<Broadcast> = {}, count = reach) => {
  routes['GET /admin/students/facets'] = { campuses: [], waves: [], parallels: [] }
  routes['GET /admin/broadcasts/m1'] = { ...draft, ...row }
  routes['POST /admin/broadcasts/m1/audience-count'] = count
  await show(<MessageEditor account="me" id="m1" />)
  await shows('Delivery options')
}
const choice = (text: string) => [...document.querySelectorAll('label')].find(node => node.textContent?.trim().startsWith(text))!.querySelector('input')!
const text = () => document.querySelector<HTMLTextAreaElement>('.editor-main textarea')!
const picture = (name: string, kind: string, size = 10) => new File([new Uint8Array(size)], name, { type: kind })
const drop = (file: File) => {
  const event = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: { files: [file] } })
  return fire(document.querySelector('.image-drop')!, event)
}

describe('an essential message', () => {
  const essential = async () => {
    await open()
    routes['PATCH /admin/broadcasts/m1'] = { ...draft, delivery_class: 'essential', revision: 4 }
    await click(choice('Essential'))
    await click(choice('Send to current students now'))
    await click('Review and send')
  }

  it('shows how each student is reached and waits for a reason of ten characters', async () => {
    routes['POST /admin/broadcasts/m1/send'] = { ...draft, delivery_class: 'essential', status: 'sent', counts: { total: 42, delivered: 30, failed: 0, blocked: 0, emailed: 9 } }
    await essential()
    for (const line of ['By Telegram30', 'By email9', 'Only in the portal3']) expect(dialog().textContent).toContain(line)
    const send = () => [...dialog().querySelectorAll('button')].find(node => node.textContent === 'Send to 42 students')!
    await type(dialog().querySelector('textarea')!, ' too short ')
    expect(send().disabled).toBe(true)
    await type(dialog().querySelector('textarea')!, ' The campus closes tonight ')
    await click(send())
    expect(sent('POST', '/admin/broadcasts/m1/send')[0].body).toEqual({ revision: 4, reason: 'The campus closes tonight' })
    expect(page()).toContain('Emailed9')
  })

  it('stays in the confirmation with the server answer when sending is refused', async () => {
    routes['POST /admin/broadcasts/m1/send'] = refusal(409, 'Another message is still being sent', 'already_sending')
    await essential()
    await type(dialog().querySelector('textarea')!, 'The campus closes tonight')
    await click('Send to 42 students', dialog())
    expect(dialog().textContent).toContain('Another message is still being sent')
    await click('Back', dialog())
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('cannot be a message for new students', async () => {
    await open({ is_default: true })
    expect(choice('Essential').disabled).toBe(true)
    expect(page()).toContain('A message for new students cannot be essential.')
  })

  it('offers nothing to send when nobody matches', async () => {
    await open({}, { total: 0, telegram: 0, email: 0, portal_only: 0 })
    await click(choice('Send to current students now'))
    await click('Review and send')
    expect(([...dialog().querySelectorAll('button')].at(-1) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('what stops a draft from being sent', () => {
  it('refuses a file that is not a picture or is too large', async () => {
    await open()
    await drop(picture('a.gif', 'image/gif'))
    expect(page()).toContain('Choose a JPEG, PNG or WebP image.')
    await drop(picture('a.png', 'image/png', 10 * 1024 * 1024 + 1))
    expect(page()).toContain('Choose an image up to 10 MB.')
    expect(writes().filter(call => call.path.endsWith('/image'))).toHaveLength(0)
  })

  it('limits the text to a caption while a picture is attached', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:picture')
    URL.revokeObjectURL = vi.fn()
    await open()
    await type(text(), 'a'.repeat(1025))
    await drop(picture('a.png', 'image/png'))
    expect(page()).toContain('With an image, a text can be at most 1024 characters.')
    await click('Remove image')
    expect(page()).not.toContain('With an image, a text can be at most 1024 characters.')
    await type(text(), 'a'.repeat(3501))
    expect(page()).toContain('A text is longer than 3500 characters.')
  })

  it('removes a stored picture before saving the longer text', async () => {
    const image = { sha256: 'abc', width: 1, height: 1 }
    await open({ image } as Partial<Broadcast>)
    routes['DELETE /admin/broadcasts/m1/image'] = { ...draft, revision: 4 }
    routes['PATCH /admin/broadcasts/m1'] = { ...draft, texts: { en: 'Longer' }, revision: 5 }
    await click('Remove image')
    await type(text(), 'Longer')
    await click(choice('Send to current students now'))
    await click('Review and send')
    await settle()
    expect(writes().filter(call => !call.path.endsWith('/audience-count')).map(call => call.method)).toEqual(['DELETE', 'PATCH'])
    expect(field('Title').value).toBe('Exam week')
  })
})
