import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

export const locales = ['en', 'ru', 'uz', 'uz_new', 'tg'] as const
export type Locale = typeof locales[number]
export const localeNames: Record<Locale, string> = { en: 'English', ru: 'Русский', uz: 'Oʻzbekcha (eski alifbo)', uz_new: 'Özbekça (yangi alifbo)', tg: 'Тоҷикӣ' }

export type Catalog = Record<Exclude<Locale, 'en'>, Record<string, string>>
const catalogs = import.meta.glob<{ default: Catalog }>('./locales/*.ts', { eager: true })
const sources = Object.values(catalogs).map(module => module.default)

function dictionary(locale: keyof Catalog): Record<string, string> {
  const merged: Record<string, string> = Object.create(null)
  for (const source of sources) Object.assign(merged, source[locale])
  return merged
}

const dictionaries: Record<Locale, Record<string, string>> = {
  en: Object.create(null),
  ru: dictionary('ru'),
  uz: dictionary('uz'),
  uz_new: dictionary('uz_new'),
  tg: dictionary('tg'),
}

export function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (locales as readonly string[]).includes(value)
}

/** The browser's best supported language, while the account has chosen none (or nobody is signed in). The guess is never stored. */
function browserLocale(): Locale {
  return navigator.languages.map(tag => tag.slice(0, 2).toLowerCase()).find(isLocale) ?? 'en'
}

interface I18n { locale: Locale; setLocale: (locale: unknown) => void }
const Context = createContext<I18n>({ locale: 'en', setLocale: () => undefined })

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setCurrent] = useState<Locale>(browserLocale)
  // In-memory only: the account language is owned by the server and must not leak across accounts or logged-out sessions.
  const setLocale = useCallback((value: unknown) => {
    setCurrent(isLocale(value) ? value : browserLocale())
  }, [])
  useEffect(() => { document.documentElement.lang = locale === 'uz_new' ? 'uz-Latn' : locale }, [locale])
  const value = useMemo(() => ({ locale, setLocale }), [locale, setLocale])
  return <Context.Provider value={value}>{children}</Context.Provider>
}

export function useLocale() {
  return useContext(Context)
}

/** Applies the validated account language (from /api/me) to the whole app; call from the shell that stays mounted across navigation. */
export function useAccountLocale(language: unknown) {
  const { setLocale } = useLocale()
  useEffect(() => { setLocale(language) }, [language, setLocale])
}

export function useT() {
  const { locale } = useLocale()
  return useCallback((source: string, values?: Record<string, string | number>) => {
    const dictionary = dictionaries[locale]
    const text = Object.hasOwn(dictionary, source) ? dictionary[source] : source
    return values ? text.replace(/\{(\w+)\}/g, (match, key: string) => Object.hasOwn(values, key) ? String(values[key]) : match) : text
  }, [locale])
}
