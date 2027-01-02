// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { click, dialog, field, page, refusal, routes, sent, setup, settle, show, shows, submit, type } from '../../../test/harness'
import { JoinPage } from '../../auth'
import { ImportStudents, NotJoined } from './bulk'

setup()

const fields = { campus: 'TAS', name: 'Neo', surname: '', wave: '' }
const rows = [
  { line: 2, nickname: 'neo', email: 'neo@student.21-school.ru', status: 'new', ...fields },
  { line: 3, nickname: 'trin', email: 'trin@student.21-school.ru', status: 'differs', stored: { ...fields, name: 'Old' }, ...fields },
  { line: 4, nickname: 'bad', email: '', status: 'wrong', reason: 'unknown_campus', ...fields },
]
const counts = { new: 1, exists: 0, differs: 1, enable: 0, wrong: 1 }

async function choose() {
  const input = document.querySelector<HTMLInputElement>('input[type=file]')!
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'], 'a.csv')] })
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
}
const press = async (selector: string) => {
  await act(async () => { document.querySelector<HTMLElement>(selector)!.click() })
  await settle()
}

describe('adding students from a file', () => {
  it('checks, shows differences, asks before links without codes and offers the result', async () => {
    routes['POST /admin/roster/check'] = { counts, rows, campuses: ['TAS'] }
    routes['POST /admin/roster/import-no-code'] = { id: 'i1', counts, rows, replaced: true }
    await show(<ImportStudents account="boss" />)
    await choose()
    await press('button[role=switch]')
    await submit(document.querySelector('input[type=file]')!)
    await shows('Known campuses: TAS')
    // Wrong rows first; every row on request.
    expect(page()).not.toContain('→ Neo')
    await click('All · 3')
    await shows('→ Neo')
    await click('New · 1')
    await press('.form .check-row input')
    await type(field('Audit reason'), 'typo in the name')
    await click('Import 2 people')
    expect(dialog().textContent).toContain('without an email code')
    await click('Confirm', dialog())
    await shows('Download the result')
    expect(sent('POST', '/admin/roster/import-no-code')).toHaveLength(1)
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    routes['POST /admin/roster/imports/i1/csv'] = { ok: true }
    await click('Download the template')
    await click('Download the result')
    expect(URL.createObjectURL).toHaveBeenCalledTimes(2)
  })

  it('imports without a question when codes stay, and shows a refusal', async () => {
    routes['POST /admin/roster/check'] = refusal(422, 'The file is empty.')
    routes['POST /admin/roster/import'] = { id: 'i2', counts: { ...counts, differs: 0, wrong: 0 }, rows: [rows[0]], replaced: false }
    await show(<ImportStudents account="boss" />)
    await choose()
    await submit(document.querySelector('input[type=file]')!)
    await shows('The file is empty.')
    routes['POST /admin/roster/check'] = { counts: { ...counts, differs: 0, wrong: 0 }, rows: [rows[0]] }
    await submit(document.querySelector('input[type=file]')!)
    await click('Import 1 people')
    await shows('Download the result')
  })
})

const person = { nickname: 'neo', email: 'neo@student.21-school.ru', no_code: true, check: 'confirmed', added_at: '2027-01-01T00:00:00Z', invite: 'sending', ...fields }
const batch = { id: 'b1', created_at: '2027-01-01T00:00:00Z', state: 'active', total: 1, joined: 0, queued: 1, sent: 0, failed: 0, cancelled: 1, skipped: 0 }
const preview = { recipients: 1, reminders: 1, skipped: { not_confirmed: 2, joined: 0 }, subject: 'Subject', text: 'Body', per_minute: 5, per_hour: 100, per_day: 400, minutes: 3000 }

function list(minutes = 3000) {
  routes['GET /admin/roster'] = { items: [person, { ...person, nickname: 'trin', name: '', no_code: false, check: 'not_found', invite: null }], next: 'trin', total: 2 }
  routes['GET /admin/invitations'] = { ready: false, held: { reason: 'SMTPDataError', seconds: 7200 }, invited: 1, joined: 0, items: [batch, { ...batch, id: 'b2', state: 'paused', cancelled: 0 }] }
  routes['POST /admin/invitations/preview'] = { ...preview, minutes }
  routes['POST /admin/invitations/test'] = null
  routes['POST /admin/invitations'] = { id: 'x' }
}

describe('people who have not joined', () => {
  it('selects, corrects and removes with a reason', async () => {
    list()
    for (const path of ['remove', 'require-code', 'recheck']) routes[`POST /admin/roster/${path}`] = { changed: 1 }
    routes['PATCH /admin/roster/neo'] = refusal(422, 'Unknown campus')
    await show(<NotJoined account="boss" />)
    await shows('Not found')
    await press('.data-table .check-row input')
    await click('Correct')
    await type(field('Audit reason', dialog()), 'wrong name')
    await submit(field('Audit reason', dialog()))
    await shows('Unknown campus')
    routes['PATCH /admin/roster/neo'] = { changed: 1 }
    await submit(field('Audit reason', dialog()))
    for (const name of ['Remove from the list', 'Ask for the email code', 'Check again']) {
      await press('.data-table .check-row input')
      await click(name)
      await type(field('Audit reason', dialog()), 'a mistake')
      await submit(field('Audit reason', dialog()))
    }
    expect(sent('POST', '/admin/roster/remove')[0].body).toEqual({ nicknames: ['neo'], reason: 'a mistake' })
    await click('Next')
    await click('Previous')
    await type(document.querySelector<HTMLInputElement>('input[type=search]')!, 'ne')
    await submit(document.querySelector('input[type=search]')!)
  })

  it('previews, tests and sends to the chosen people', async () => {
    list()
    await show(<NotJoined account="boss" />)
    await shows('The mail server refuses us')
    await press('input[name=scope]:not(:checked)')
    await press('input[name=scope]:not(:checked)')
    await type(document.querySelector<HTMLTextAreaElement>('textarea')!, 'neo@student.21-school.ru')
    await click('Send a test to me')
    await shows('The test mail was sent')
    for (const [minutes, text] of [[30, '30 minutes'], [200, '3 hours'], [3000, '3 days']] as const) {
      list(minutes)
      await click('Preview')
      await shows(text)
    }
    await click('Send invitations')
    await click('Confirm', dialog())
    await shows('The invitations are queued.')
  })

  it('shows batches, their people and pauses, resumes and cancels them', async () => {
    list()
    for (const what of ['b1/pause', 'b1/cancel', 'b2/resume']) routes[`POST /admin/invitations/${what}`] = batch
    routes['GET /admin/invitations/b1'] = { items: [{ nickname: 'neo', reminder: true, status: 'probably_sent', sent_at: '2027-01-01T00:00:00Z' }], next: 'neo:1' }
    await show(<NotJoined account="boss" />)
    await shows('Paused')
    await click('Pause')
    await click('Resume')
    await click('Cancel batch')
    await click('Confirm', dialog())
    await press('button[aria-expanded]')
    await shows('Probably sent')
    await click('Next')
    await click('Refresh')
    expect(sent('POST', '/admin/invitations/b1/cancel')).toHaveLength(1)
  })
})

describe('the personal link', () => {
  const token = 'a'.repeat(43)

  it('shows the nickname and joins only on the button, with the secret gone from the address', async () => {
    history.replaceState(null, '', '/join#k=' + token)
    routes['POST /join/info'] = { nickname: 'neo' }
    routes['POST /join'] = refusal(503, 'School 21 does not answer. Try the link again later.')
    const complete = vi.fn(async () => undefined)
    await show(<JoinPage complete={complete} />)
    await shows('Create the account of neo.')
    expect(location.hash).toBe('')
    expect(sent('POST', '/join')).toHaveLength(0)
    await click('Join')
    await shows('School 21 does not answer')
    routes['POST /join'] = { nickname: 'neo' }
    await click('Join')
    expect(complete).toHaveBeenCalled()
  })

  it('offers to ask again after a busy answer, keeping the secret', async () => {
    history.replaceState(null, '', '/join#k=' + token)
    routes['POST /join/info'] = refusal(429, 'Please wait before trying again.')
    await show(<JoinPage complete={async () => undefined} />)
    await shows('Please wait')
    routes['POST /join/info'] = { nickname: 'neo' }
    await click('Try again')
    await shows('Create the account of neo.')
    expect(sent('POST', '/join/info').at(-1)!.body).toEqual({ token })
    expect(location.hash).toBe('')
  })

  it('says when the link is dead, and asks for a code without one', async () => {
    history.replaceState(null, '', '/join#k=' + token)
    routes['POST /join/info'] = refusal(410, 'This link no longer works. Sign in with your school email.')
    await show(<JoinPage complete={async () => undefined} />)
    await shows('This link no longer works')
    history.replaceState(null, '', '/join#nickname=neo')
    await show(<JoinPage key="code" complete={async () => undefined} />)
    await shows('Send code')
  })
})
