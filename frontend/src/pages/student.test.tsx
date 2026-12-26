import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { StudentCard } from './student'
import type { StudentDetails } from './student'
import { filterQuery, readFilters, StudentRows } from './directory'

const student: StudentDetails = {
  nickname: 'sample', name: null, photo_url: null, campus: 'Test campus', wave: 'W1', parallel: 'core', tribe: null,
  contacts: { telegram: null, phone: null, other: [] }, can_notify: true, can_request_contact: true,
}

describe('contact visibility', () => {
  it('shows nothing the server withheld', () => {
    const html = renderToStaticMarkup(<StudentCard student={student} />)
    expect(html).toContain('No contacts are visible to you yet.')
    expect(html).not.toContain('t.me')
    expect(html).not.toContain('tel:')
  })

  it('links exactly the permitted contacts', () => {
    const html = renderToStaticMarkup(<StudentCard student={{ ...student, contacts: { telegram: 'test_user', phone: null, other: [{ label: 'Site', value: 'javascript:alert(1)' }] } }} />)
    expect(html).toContain('href="https://t.me/test_user"')
    expect(html).not.toContain('tel:')
    expect(html).not.toContain('href="javascript:')
  })
})

describe('student search', () => {
  it('keeps filters in the address and drops unknown or empty ones', () => {
    const filters = readFilters('?q=sam&campus=Test+campus&parallel=core&utm=1')
    expect(filters).toEqual({ q: 'sam', campus: 'Test campus', wave: '', tribe: '', parallel: 'core' })
    expect(filterQuery(filters)).toBe('q=sam&campus=Test+campus&parallel=core')
    expect(filterQuery(readFilters(''), 'next page')).toBe('after=next+page')
  })

  it('links each row to the student page', () => {
    const html = renderToStaticMarkup(<StudentRows students={[student]} />)
    expect(html).toContain('href="/students/sample"')
    expect(html).toContain('Test campus · W1')
  })
})
