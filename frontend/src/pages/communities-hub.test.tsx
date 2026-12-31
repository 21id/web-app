import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { categoryName, CommunityRows, communityQuery, filterOptions, readCommunityFilters } from './communities-hub'
import { linkKind } from './communities-link'
import { CommunityLogo, initials } from './communities-logo'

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

  it('marks the student’s own chats and opens only public Telegram links directly', () => {
    const community = { visibility: 'public', link: 'open', logo_url: null } as const
    const html = renderToStaticMarkup(<CommunityRows account="me" mine={new Set(['own'])} communities={[
      { ...community, id: 'own', title: 'Own chat', url: 'https://t.me/sample_chat' },
      { ...community, id: 'other', title: 'Other chat', url: 'javascript:alert(1)' },
      { ...community, id: 'leak', title: 'Invite chat', url: 'https://t.me/+AbCdEfGhIjKlMnOp' },
    ]} />)
    expect(html.match(/Your chat/g)).toHaveLength(1)
    expect(html.match(/href=/g)).toHaveLength(1)
    expect(html).not.toContain('AbCdEfGhIjKlMnOp')
  })

  it('offers a private link only to those who may read it', () => {
    const community = { visibility: 'private', url: null, logo_url: null } as const
    const html = (link: 'open' | 'request' | 'none') => renderToStaticMarkup(<CommunityRows account="me" mine={new Set()} communities={[{ ...community, id: 'a', title: 'Chess club', link }]} />)
    expect(html('open')).toContain('Get link')
    expect(html('open')).toContain('Private community')
    expect(html('request')).not.toContain('<button')
    expect(html('request')).toContain('Link for members only')
    expect(html('none')).not.toContain('Link for members only')
  })
})

describe('community logo', () => {
  it('falls back to initials of the title', () => {
    expect(initials('Шахматный клуб — Ташкент')).toBe('ШК')
    expect(initials('🎲🎲')).toBe('#')
    expect(renderToStaticMarkup(<CommunityLogo title="Chess club" />)).toContain('>CC<')
    expect(renderToStaticMarkup(<CommunityLogo title="Chess club" url="/api/icons/communities/a.jpg" />)).toContain('src="/api/icons/communities/a.jpg"')
  })
})

describe('Telegram links', () => {
  it.each([
    ['https://t.me/chess_club', 'username'],
    ['https://t.me/+AbCdEfGhIjKlMnOp', 'invite'],
    ['https://t.me/joinchat/AbCdEfGhIjKlMnOp', 'invite'],
    ['https://t.me/joinchat', undefined],
    ['https://t.me/+short', undefined],
    ['http://t.me/chess_club', undefined],
    ['https://t.me/chess_club?start=1', undefined],
    ['https://t.me.evil.test/chess_club', undefined],
  ])('reads %s as %s', (link, kind) => expect(linkKind(link)).toBe(kind))
})
