import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RequestError } from '../../api'
import { errorCodes } from '../../locales/errors'
import { apiPath, auditPath, decision, followSync, readQuery, studentFilterKeys, writeQuery } from '../../api-admin'
import type { StudentDetails, SyncJob } from '../../api-admin'
import { AppChanges, Permissions, ReviewActions } from './apps'
import { Failure, focusIfLost, ReasonDialog } from './shared'
import { StudentActions, StudentFilters, SyncResult } from './students'

afterEach(() => { vi.unstubAllGlobals() })

describe('student filters', () => {
  it('round-trips filters and the cursor trail through the address, sending only the current cursor', () => {
    const search = '?q=ab&campus=Tashkent&parallel=core&after=one&after=two'
    const { filters, after } = readQuery(search, studentFilterKeys)
    expect(filters).toEqual({ ...Object.fromEntries(studentFilterKeys.map(key => [key, ''])), q: 'ab', campus: 'Tashkent', parallel: 'core' })
    expect('?' + writeQuery(filters, after)).toBe(search)
    expect(apiPath('/admin/students', filters, after)).toBe('/admin/students?q=ab&campus=Tashkent&parallel=core&after=two')
  })

  it('shows the filters from the address as selected, even before facets load', () => {
    const { filters } = readQuery('?wave=wave_1&campus=Samarkand', studentFilterKeys)
    const html = renderToStaticMarkup(<StudentFilters filters={filters} apply={vi.fn()} />)
    expect(html).toMatch(/<option value="wave_1" selected="">/)
    expect(html).toMatch(/<option value="Samarkand" selected="">/)
  })

  it('widens audit dates to whole local days', () => {
    const { filters } = readQuery('?from=2026-01-02&to=2026-01-03', ['actor', 'subject', 'action', 'service', 'from', 'to'])
    const query = new URL(auditPath(filters, []), 'https://app.21id.uz').searchParams
    expect(query.get('from')).toBe(new Date(2026, 0, 2).toISOString())
    expect(query.get('to')).toBe(new Date(2026, 0, 3, 23, 59, 59, 999).toISOString())
  })
})

describe('account actions', () => {
  it('offers only what the server allows for this account', () => {
    const student = { id: 'admin', nickname: 'sample', actions: ['cancel_auth', 'cancel_migration'] } as StudentDetails
    const html = renderToStaticMarkup(<StudentActions account="account" student={student} done={vi.fn()} />)
    expect(html).toContain('value="cancel_auth"')
    expect(html).not.toContain('value="telegram"')
    expect(html).not.toContain('value="invalidate"')
    expect(html).not.toContain('value="verify"')
  })
})

describe('platform update result', () => {
  const job: SyncJob = { id: 'job', status: 'done', created_at: '2026-01-01T00:00:00Z', before: { campus: 'Tashkent', wave_name: 'old_wave' }, after: { campus: 'Tashkent', wave_name: 'new_wave' } }

  it('shows before and after for changed fields only', () => {
    const html = renderToStaticMarkup(<SyncResult job={job} />)
    expect(html).toContain('<s>old_wave</s> → <strong>new_wave</strong>')
    expect(html).not.toContain('<s>Tashkent</s>')
  })

  it('reports a failed job as an error with its code', () => {
    const html = renderToStaticMarkup(<SyncResult job={{ ...job, status: 'failed', error_code: 'platform_unavailable' }} />)
    expect(html).toContain('role="alert"')
    expect(html).toContain('platform_unavailable')
    expect(html).not.toContain('new_wave')
  })

  it('follows a job until it finishes and stops asking', async () => {
    const states = ['pending', 'processing', 'done', 'done']
    const fetch = vi.fn(async () => new Response(JSON.stringify({ ...job, status: states[fetch.mock.calls.length - 1] })))
    vi.stubGlobal('fetch', fetch)
    const seen: string[] = []
    const last = await followSync('job', 'account', new AbortController().signal, value => seen.push(value.status), 0)
    expect(seen).toEqual(['pending', 'processing', 'done'])
    expect(last?.status).toBe('done')
    expect(fetch).toHaveBeenCalledTimes(3)
  })
})

describe('application review', () => {
  it('never sends a rejection without a written reason', () => {
    expect(decision('reject', '   ')).toBeUndefined()
    expect(decision('reject-change', 'no')).toBeUndefined()
    expect(decision('reject', ' Broken callback ')).toEqual({ reason: 'Broken callback' })
    expect(decision('approve', '')).toEqual({})
  })

  it('requires the reason field in the rejection dialog', () => {
    const html = renderToStaticMarkup(<ReasonDialog title="Reject" confirm="Reject" submit={vi.fn()} close={vi.fn()} />)
    expect(html).toMatch(/<textarea name="reason" required=""/)
  })

  it('offers only the decisions the server allows', () => {
    const html = renderToStaticMarkup(<ReviewActions name="Rooms" actions={['approve', 'reject']} busy={false} decide={vi.fn()} />)
    expect(html).toContain('>approve<')
    expect(html).toContain('>reject<')
    expect(html).not.toContain('suspend')
  })

  it('labels rejecting an approved action as a withdrawal', () => {
    const html = renderToStaticMarkup(<ReviewActions name="Rooms" actions={['reject']} busy={false} decide={vi.fn()} withdrawing />)
    expect(html).toContain('>Withdraw<')
  })

  it('tells the admin when the item changed since they opened it', () => {
    const html = renderToStaticMarkup(<Failure error={new RequestError(409, 'x', 'revision_changed')} />)
    expect(html).toContain('This changed since you opened it.')
  })

  it('shows old against new values and each stated permission reason', () => {
    const html = renderToStaticMarkup(<>
      <AppChanges changes={[{ field: 'redirect_uri', old: 'https://a.example/old', new: 'https://a.example/new' }]} />
      <Permissions scopes={['openid', 'email', 'phone']} reasons={{ email: 'To send booking receipts' }} />
    </>)
    expect(html).toContain('<s>https://a.example/old</s>')
    expect(html).toContain('<strong>https://a.example/new</strong>')
    expect(html).toContain('To send booking receipts')
    expect(html).toContain('No reason given')
    // Cross-app scope ids are long; this class lets them wrap on a phone.
    expect(html).toContain('<code class="manage-code">email</code>')
  })
})

describe('focus after a confirmed action', () => {
  it('moves focus to the result only when the opener can no longer hold it', () => {
    const body = {}
    const target = { focus: vi.fn() } as unknown as HTMLElement
    vi.stubGlobal('document', { body, activeElement: body })
    focusIfLost(target)
    vi.stubGlobal('document', { body, activeElement: { matches: () => true } })
    focusIfLost(target)
    vi.stubGlobal('document', { body, activeElement: { matches: () => false } })
    focusIfLost(target)
    expect(target.focus).toHaveBeenCalledTimes(2)
  })
})

describe('denied and stale sessions', () => {
  it('says that nothing was changed when the admin did not confirm who they are', () => {
    const html = renderToStaticMarkup(<Failure error={new RequestError(428, errorCodes.recent_sign_in_required, 'recent_sign_in_required')} />)
    expect(html).toContain('Nothing was changed. To do this, confirm it’s you.')
  })

  it('shows a permission state instead of a retry for a refused page', () => {
    const html = renderToStaticMarkup(<Failure error={new RequestError(403, 'Global administrator access required')} retry={vi.fn()} />)
    expect(html).toContain('You do not have access to this')
    expect(html).not.toContain('Try again')
  })
})
