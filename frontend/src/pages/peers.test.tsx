import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { PeerResults, UsefulChats } from './peers'

describe('peer search privacy', () => {
  it('renders only the nickname and enabled public profile, never extra private fields', () => {
    const peer = { nickname: 'sample', profile_url: '/@sample', chats: [{ title: 'Private synthetic chat' }], telegram_username: 'private_handle', phone_number: '+000000000' }
    const html = renderToStaticMarkup(<PeerResults peers={[peer]} />)
    expect(html).toContain('sample')
    expect(html).toContain('href="/@sample"')
    expect(html).not.toContain('Private synthetic chat')
    expect(html).not.toContain('private_handle')
    expect(html).not.toContain('+000000000')
  })

  it('does not invent profiles or follow external and API URLs from search results', () => {
    const html = renderToStaticMarkup(<PeerResults peers={[
      { nickname: 'sample', profile_url: null },
      { nickname: 'second', profile_url: 'https://example.org/profile' },
      { nickname: 'third', profile_url: '/api/p/third' },
      { nickname: 'fourth', profile_url: 'javascript:alert(1)' },
    ]} />)
    expect(html).not.toContain('href=')
    expect(html).toContain('sample')
    expect(html).toContain('second')
  })

  it('gives an explicit empty result without suggesting membership or visibility status', () => {
    const html = renderToStaticMarkup(<PeerResults peers={[]} />)
    expect(html).toContain('No discoverable peer matches that exact username or login.')
    expect(html).not.toContain('href=')
  })
})

describe('useful directory navigation', () => {
  it('links only provided HTTPS destinations and keeps unlinked chats visible', () => {
    const html = renderToStaticMarkup(<UsefulChats chats={[
      { id: 'synthetic-public', title: 'Public resource', url: 'https://example.org/community' },
      { id: 'synthetic-private', title: 'Unlinked chat', url: null },
      { id: 'synthetic-invalid', title: 'Invalid destination', url: 'javascript:alert(1)' },
    ]} />)
    expect(html).toContain('href="https://example.org/community"')
    expect(html).toContain('rel="noopener noreferrer"')
    expect(html).toContain('Unlinked chat')
    expect(html).toContain('Invalid destination')
    expect(html).not.toContain('javascript:')
    expect(html).not.toContain('t.me')
    expect(html.match(/href=/g)).toHaveLength(1)
  })
})
