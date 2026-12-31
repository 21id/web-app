// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { click, routes, sent, setup, show, shows } from '../../../test/harness'
import { ReviewQueue } from './review-queue'

setup()

const item = (kind: string, id: string, extra: object = {}) => ({ kind, id, app_id: 'a 1', app_name: 'Lunch', owner: 'neo', title: null, submitted_at: '2026-01-01T00:00:00Z', ...extra })

describe('the review queue', () => {
  it('keeps the order of the server and opens the tab where the decision is', async () => {
    routes['GET /admin/review-queue'] = { items: [
      item('mini', 'a 1', { submitted_at: null }), item('template', 't1', { title: 'Hello' }), item('action', 'app.x.y'), item('app_change', 'a 1'),
    ], next: null, total: 4 }
    await show(<ReviewQueue account="boss" counts={{}} />)
    await shows('Hello')
    expect([...document.querySelectorAll('.row-link')].map(link => link.getAttribute('href'))).toEqual([
      '/admin/apps/a%201?tab=mini', '/admin/apps/a%201?tab=messages', '/admin/apps/a%201?tab=permissions', '/admin/apps/a%201',
    ])
    expect(document.querySelector('tbody tr')!.textContent).toContain('Date not recorded')
  })

  it('narrows to one kind from the address and keeps it while paging', async () => {
    history.replaceState(null, '', '/admin/apps/review?kind=widget')
    routes['GET /admin/review-queue'] = call => call.query.get('after') ? { items: [], next: null, total: 0 } : { items: [item('widget', 'w1')], next: '40', total: 41 }
    await show(<ReviewQueue account="boss" counts={{ widgets: 41 }} />)
    await click('Next')
    await shows('Nothing to review.')
    expect(location.search).toBe('?kind=widget&after=40')
    expect(sent('GET').map(call => call.query.toString())).toEqual(['kind=widget', 'kind=widget&after=40'])
  })
})
