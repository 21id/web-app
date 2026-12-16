import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

export const locales = ['en', 'ru', 'uz'] as const
export type Locale = typeof locales[number]
export const localeNames: Record<Locale, string> = { en: 'English', ru: 'Русский', uz: 'Oʻzbekcha' }

type Catalog = { ru: Record<string, string>; uz: Record<string, string> }
const catalogs = import.meta.glob<{ default: Catalog }>('./locales/*.ts', { eager: true })
const sources = Object.values(catalogs).map(module => module.default)

function dictionary(pick: (catalog: Catalog) => Record<string, string>): Record<string, string> {
  const merged: Record<string, string> = Object.create(null)
  for (const source of sources) Object.assign(merged, pick(source))
  return merged
}

const dictionaries: Record<Locale, Record<string, string>> = {
  en: Object.create(null),
  ru: dictionary(catalog => catalog.ru),
  uz: dictionary(catalog => catalog.uz),
}

export function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (locales as readonly string[]).includes(value)
}

/** Browser-derived fallback, used when no valid account language applies (e.g. logged out). Nothing account-specific is stored in the browser. */
export function browserLocale(): Locale {
  const browser = (navigator.language || 'en').slice(0, 2).toLowerCase()
  return isLocale(browser) ? browser : 'en'
}

interface I18n { locale: Locale; setLocale: (locale: unknown) => void }
const Context = createContext<I18n>({ locale: 'en', setLocale: () => undefined })

export function I18nProvider({ children }: { children: ReactNode }) {
  const [locale, setCurrent] = useState<Locale>(browserLocale)
  // In-memory only: the account language is owned by the server and must not leak across accounts or logged-out sessions.
  const setLocale = useCallback((value: unknown) => {
    setCurrent(isLocale(value) ? value : browserLocale())
  }, [])
  useEffect(() => { document.documentElement.lang = locale }, [locale])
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
