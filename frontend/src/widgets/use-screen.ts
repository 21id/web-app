import { useCallback, useEffect, useRef, useState } from 'react'
import { RequestError } from '../api'
import { errorText } from '../api-platform'
import { useLocale } from '../i18n'
import { changeScreen, isStale, listWidgets, readScreen, resetScreen, saveScreen } from './api'
import type { Screen } from './api'
import { rebase, same } from './layout'
import type { Item } from './layout'

/** The saved home screen and the edit on top of it. Nothing is saved until the student says so. */
export function useScreen(account: string) {
  const { locale } = useLocale()
  const [saved, setSaved] = useState<Screen>()
  const [draft, setDraft] = useState<Item[]>()
  const [loadError, setLoadError] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState<'changed' | 'dropped'>()
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const working = useRef(false)

  useEffect(() => {
    let active = true
    setLoadError('')
    void readScreen(locale, account).then(screen => { if (active) setSaved(screen) }, failure => { if (active) setLoadError(errorText(failure)) })
    return () => { active = false }
  }, [locale, account, attempt])

  async function run(work: () => Promise<void>) {
    if (working.current) return
    working.current = true
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (failure) {
      setError(errorText(failure))
    } finally {
      working.current = false
      setBusy(false)
    }
  }
  const finish = (screen: Screen) => { setSaved(screen); setDraft(undefined); setNotice(undefined) }

  const save = () => run(async () => {
    if (!saved || !draft) return
    if (same(draft, saved.items) && !notice) { finish(saved); return }
    try {
      finish(await saveScreen(saved.revision, draft, locale, account))
    } catch (failure) {
      const refused = failure instanceof RequestError && failure.code === 'invalid_layout'
      if (!isStale(failure) && !refused) throw failure
      // The edit stays on screen, now on top of the newest saved version.
      const [fresh, offered] = await Promise.all([readScreen(locale, account), refused ? listWidgets(locale) : undefined])
      const known = new Set([...fresh.items.map(item => item.id), ...offered?.map(widget => 'app:' + widget.id) ?? []])
      setSaved(fresh)
      setDraft(rebase(draft, fresh.items).filter(item => item.kind === 'builtin' || !offered || known.has(item.id)))
      setNotice(refused ? 'dropped' : 'changed')
    }
  })

  return {
    saved, draft, loadError, error, notice, busy, save,
    items: draft ?? saved?.items,
    reload: useCallback(() => setAttempt(value => value + 1), []),
    edit: () => { setError(''); setDraft(saved?.items) },
    change: (next: (items: Item[]) => Item[]) => setDraft(items => items && next(items)),
    cancel: () => { setError(''); setDraft(undefined); setNotice(undefined) },
    reset: () => run(async () => finish(await resetScreen(locale, account))),
    remove: (id: string) => run(async () => setSaved(await changeScreen(items => items.some(item => item.id === id) ? items.filter(item => item.id !== id) : items, locale, account))),
  }
}
