// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { routes, setup, show, shows } from '../../test/harness'
import { I18nProvider } from '../i18n'
import { Notices } from './notices'

setup()

describe('notices', () => {
  it('keeps the button rows and their styles', async () => {
    routes['GET /me/notices'] = { items: [{ id: 'n', text: 'News', at: '2026-01-01T00:00:00Z', buttons: [
      [{ label: 'Join', url: 'https://a.example', style: 'success' }, { label: 'Read', url: 'https://b.example', style: null }],
      [{ label: 'Leave', url: 'https://c.example', style: 'danger' }],
    ] }] }
    await show(<I18nProvider><Notices account="me" /></I18nProvider>)
    await shows('News')
    const rows = [...document.querySelectorAll('.notice-actions > div')].map(row => [...row.querySelectorAll('a')].map(link => [link.textContent, link.getAttribute('data-style')]))
    expect(rows).toEqual([[['Join', 'success'], ['Read', null]], [['Leave', 'danger']]])
  })
})
