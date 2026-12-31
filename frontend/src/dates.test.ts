import { describe, expect, it } from 'vitest'
import { formatDate } from './dates'

const at = new Date(2026, 11, 28, 18, 5)

describe('dates in the selected language', () => {
  it('follows the language of 21ID, not of the browser', () => {
    expect(formatDate(at, 'ru')).toBe('28 дек. 2026 г.')
    expect(formatDate(at, 'en')).toBe('28 Dec 2026')
    // Chrome has no month names for these.
    for (const locale of ['uz', 'uz_new', 'tg'] as const) expect(formatDate(at, locale), locale).toBe('28.12.2026')
  })

  it('shows the time in 24 hours and nothing for a broken date', () => {
    for (const locale of ['ru', 'en', 'uz', 'uz_new', 'tg'] as const) expect(formatDate(at, locale, { timeStyle: 'short' }), locale).toBe('18:05')
    expect(formatDate('x', 'ru')).toBe('')
  })
})
