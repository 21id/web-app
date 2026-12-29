import type { Catalog } from './i18n'

/** English, Russian, Uzbek (old alphabet), Tajik. The new Uzbek alphabet is spelled from the old one. */
export type LocaleRow = readonly [en: string, ru: string, uz: string, tg: string]

const letters: Record<string, string> = { 'Oʻ': 'Ö', 'oʻ': 'ö', 'Gʻ': 'Ḡ', 'gʻ': 'ḡ', 'O‘': 'Ö', 'o‘': 'ö', 'G‘': 'Ḡ', 'g‘': 'ḡ', Sh: 'Ş', sh: 'ş', Ch: 'Ç', ch: 'ç' }
const newAlphabet = (text: string) => text.replace(/School|Chrome|[OoGg][ʻ‘]|[Ss]h|[Cc]h/g, match => letters[match] ?? match)

export function rowsCatalog(rows: readonly LocaleRow[]): Catalog {
  const column = (text: (row: LocaleRow) => string) => Object.fromEntries(rows.map(row => [row[0], text(row)]))
  return { ru: column(row => row[1]), uz: column(row => row[2]), uz_new: column(row => newAlphabet(row[2])), tg: column(row => row[3]) }
}
