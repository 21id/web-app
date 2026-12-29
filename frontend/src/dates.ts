import type { Locale } from './i18n'

/** A date in the language chosen in 21ID. The browser's own language is never used. */
export function formatDate(value: string | number | Date, locale: Locale, options: Intl.DateTimeFormatOptions = { dateStyle: 'medium' }) {
  const date = new Date(value)
  if (Number.isNaN(date.valueOf())) return ''
  // Chrome has no Uzbek or Tajik month names and writes "2026 M12 28", so there the date is in numbers: 28.12.2026.
  const named = locale === 'en' || locale === 'ru'
  return new Intl.DateTimeFormat(locale === 'en' ? 'en-GB' : 'ru', named || !options.dateStyle ? options : { ...options, dateStyle: 'short' }).format(date)
}
