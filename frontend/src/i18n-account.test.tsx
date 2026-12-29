// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { page, setup, show } from '../test/harness'
import { I18nProvider, useAccountLocale, useT } from './i18n'

setup()

function Portal({ language }: { language: string | null }) {
  useAccountLocale(language)
  return <p>{useT()('Given name')}</p>
}
const open = (languages: string[], language: string | null) => {
  vi.spyOn(navigator, 'languages', 'get').mockReturnValue(languages)
  vi.spyOn(navigator, 'language', 'get').mockReturnValue(languages[0] ?? '')
  return show(<I18nProvider><Portal language={language} /></I18nProvider>)
}

describe('the language of an account', () => {
  it.each([
    [['de-DE', 'ru-RU', 'en'], 'Имя'],
    [['tg-TJ'], 'Ном'],
    [['uz-Latn-UZ'], 'Ism'],
    [['de-DE', 'fr'], 'Given name'],
    [[], 'Given name'],
  ])('follows the browser %o while none is chosen', async (languages, text) => {
    await open(languages, null)
    expect(page()).toBe(text)
  })

  it('lets an explicit choice win over the browser', async () => {
    await open(['ru-RU'], 'en')
    expect(page()).toBe('Given name')
  })
})
