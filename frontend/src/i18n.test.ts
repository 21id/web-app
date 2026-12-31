import { describe, expect, it } from 'vitest'
import { locales } from './i18n'
import type { Catalog } from './i18n'
import { errorCodes } from './locales/errors'

const catalogs = import.meta.glob<{ default: Catalog }>('./locales/*.ts', { eager: true })
const sources = import.meta.glob<string>(['./**/*.{ts,tsx}', '!./**/*.test.{ts,tsx}', '!./locales/**'], { eager: true, query: '?raw', import: 'default' })
const translated = locales.filter(locale => locale !== 'en')
const placeholders = (text: string) => (text.match(/\{\w+\}/g) ?? []).sort()

describe('language catalogs', () => {
  it.each(Object.entries(catalogs))('%s has the same keys and placeholders in every language', (_file, module) => {
    const keys = Object.keys(module.default.ru).sort()
    for (const locale of translated) {
      expect(Object.keys(module.default[locale] ?? {}).sort(), locale).toEqual(keys)
      for (const key of keys) {
        expect(module.default[locale][key], `${locale}: ${key}`).toBeTruthy()
        expect(placeholders(module.default[locale][key]), `${locale}: ${key}`).toEqual(placeholders(key))
      }
    }
  })

  it('translates every literal shown through t() and every server error', () => {
    const known = new Set(Object.values(catalogs).flatMap(module => Object.keys(module.default.ru)))
    const used = Object.values(sources).flatMap(source => [...source.matchAll(/\bt\(\s*(?:'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)")/g)]
      .map(match => (match[1] ?? match[2]).replace(/\\(.)/g, '$1')))
    expect([...new Set([...used, ...Object.values(errorCodes)])].filter(key => !known.has(key))).toEqual([])
  })
})
