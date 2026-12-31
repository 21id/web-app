import { useState } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import { PublicProfile, PublicProfileManager, publicProfileUrl } from './public-profile'

vi.mock('react', { spy: true })

const student: Student = {
  id: 'student-id',
  nickname: 'alex',
  name: 'Alex',
  surname: 'Student',
  phone_number: '',
  isic: '',
  photo_url: '/photos/alex.png',
  campus: 'Tashkent',
  wave: '',
  tribe_logo: '',
  communities: [],
  public_profile: { enabled: false, url: null }, card: null,
  accounts: [],
  devices: [],
  grants_available: false,
  grants: [],
  apps: [],
}

describe('public student profiles', () => {
  it('uses a lowercase nickname in the public short link', () => {
    expect(publicProfileUrl('Alex')).toBe('https://21id.uz/alex')
  })

  it('shows an invalid-link message when no profile identifier is available', () => {
    const html = renderToStaticMarkup(<PublicProfile id="" />)

    expect(html).toContain('Profile unavailable')
    expect(html).toContain('This profile link is invalid.')
    expect(html).not.toContain('Loading profile')
  })

  it('renders published links in order and omits unsafe or unfinished links', () => {
    vi.mocked(useState).mockReturnValueOnce([{
      nickname: 'alex',
      modules: [
        { type: 'resume', summary: 'Software student', link: null },
        { type: 'social', entries: [
          { title: '', url: 'https://example.org/alex' },
          { title: 'Insecure', url: 'http://example.org/alex' },
          { title: 'Credentials', url: 'https://user:secret@example.org/alex' },
          { title: 'Unfinished', url: 'https://' },
        ] },
      ],
    }, vi.fn()])

    const html = renderToStaticMarkup(<PublicProfile id="alex" />)

    expect(html).toContain('<h1>alex</h1>')
    expect(html).toContain('href="https://example.org/alex" target="_blank" rel="noopener noreferrer"')
    expect(html).toContain('<strong>example.org</strong>')
    expect(html).not.toMatch(/Insecure|Credentials|Unfinished/)
    expect(html).toMatch(/Software student.*Social links/)
  })
})

describe('public profile editor', () => {
  it.each([true, false])('reflects full-profile visibility (%s) in the preview', enabled => {
    vi.mocked(useState).mockReturnValueOnce([{
      settings: {
        enabled,
        show_name: true,
        show_photo: true,
        modules: [{ type: 'stats' }],
      },
      stats: { campus: 'Tashkent', wave: '', projects: 0 },
    }, vi.fn()])

    const html = renderToStaticMarkup(<PublicProfileManager student={student} />)
    const preview = html.slice(html.indexOf('aria-label="Live preview"'))

    expect(html).toMatch(/<button type="submit"[^>]*disabled=""[^>]*>Save changes<\/button>/)
    expect(preview).toContain('Live preview')
    if (enabled) {
      expect(html).toContain('href="/@alex" rel="noopener noreferrer" target="_blank"')
      expect(html).toContain('href="https://21id.uz/alex" target="_blank"')
      expect(preview).toContain('<span class="muted">Published</span>')
      expect(preview).toContain('<h3>Alex Student</h3>')
      expect(preview).toContain('src="/photos/alex.png"')
      expect(preview).toContain('<dd>Tashkent</dd>')
    } else {
      expect(html).not.toMatch(/href="(\/@alex|https:\/\/21id\.uz\/alex)"/)
      expect(preview).toContain('<span class="muted">Not published</span>')
      expect(preview).toContain('Nobody can open this page yet.')
      expect(preview).not.toMatch(/Verified School 21 student|Alex Student|photos\/alex.png|Tashkent/)
    }
  })
})
