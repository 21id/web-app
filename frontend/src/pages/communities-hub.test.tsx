import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { categoryName, CommunityRows, communityQuery, filterOptions, readCommunityFilters } from './communities-hub'

const names = { ru: 'Спорт', uz: 'Sport turlari' }

describe('community search', () => {
  it('keeps the filters in the address and drops unknown or empty ones', () => {
    expect(communityQuery(readCommunityFilters('?q=+chess+&campus=Test&utm=1'))).toBe('q=chess&campus=Test')
    expect(communityQuery(readCommunityFilters(''))).toBe('')
  })

  it('translates category names and falls back to the original', () => {
    expect(categoryName('Sport', names, 'ru')).toBe('Спорт')
    expect(categoryName('Sport', names, 'uz_new')).toBe('Sport turlari')
    expect(categoryName('Sport', names, 'tg')).toBe('Sport')
  })

  it('offers only options the server search can match', () => {
    const options = filterOptions([
      { category: 'Sport', chats: [{ campuses: ['Test'] }] },
      { category: 'Test', kind: 'campus', chats: [] },
      { category: 'Other communities', kind: 'other', chats: [] },
    ], 'en')
    expect(options.categories.map(option => option.value)).toEqual(['Sport'])
    expect(options.campuses.map(option => option.value)).toEqual(['Test'])
  })

  it('marks the student’s own chats and links only Telegram addresses', () => {
    const html = renderToStaticMarkup(<CommunityRows mine={new Set(['own'])} communities={[
      { id: 'own', title: 'Own chat', url: 'https://t.me/sample_chat' },
      { id: 'other', title: 'Other chat', url: 'javascript:alert(1)' },
    ]} />)
    expect(html.match(/Your chat/g)).toHaveLength(1)
    expect(html.match(/href=/g)).toHaveLength(1)
  })
})
