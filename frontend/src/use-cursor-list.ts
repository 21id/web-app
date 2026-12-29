import { useEffect, useState } from 'react'
import { api, RequestError } from './api'

/** A cursor-paged list for one query. The server allows about one search per second, so a refused request is repeated. */
export function useCursorList<T>(path: string, query: string, account: string) {
  const [cursor, setCursor] = useState({ query, after: '' })
  const [page, setPage] = useState<{ query: string; items: T[]; next: string | null }>()
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState('')
  // A query starts from its first page, also when it was paged earlier.
  if (cursor.query !== query) setCursor({ query, after: '' })
  const after = cursor.query === query ? cursor.after : ''

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setError('')
    const params = new URLSearchParams(query)
    if (after) params.set('after', after)
    void api<{ items: T[]; next: string | null }>(`${path}?${params}`, 'GET', undefined, account).then(value => {
      if (!active) return
      setPage(previous => ({ query, next: value.next, items: after && previous?.query === query ? [...previous.items, ...value.items] : value.items }))
    }).catch((reason: Error) => {
      if (!active) return
      if (reason instanceof RequestError && reason.code === 'rate_limited') timer = setTimeout(() => setAttempt(value => value + 1), 1100)
      else setError(reason.message)
    })
    return () => { active = false; clearTimeout(timer) }
  }, [path, query, after, account, attempt])

  const current = page?.query === query ? page : undefined
  return {
    items: current?.items,
    next: current?.next,
    error,
    loadingMore: Boolean(current?.next) && after === current?.next && !error,
    more: () => { if (current?.next) setCursor({ query, after: current.next }) },
    retry: () => setAttempt(value => value + 1),
  }
}

/** Typing is debounced; everything else applies at once. */
export function useDebounced(value: string, delay = 300) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    if (!value) { setSettled(value); return }
    const timer = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return value ? settled : value
}
