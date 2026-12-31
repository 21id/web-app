import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { errorText } from '../api-platform'
import { Button, ErrorMessage } from '../components/ui'
import { useT } from '../i18n'
import { Skeleton } from '../components/skeleton'
import './developer.css'

/** Loads on mount and whenever `load` changes; `reload` retries after a failure. */
export function useResource<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const reload = useCallback(() => setAttempt(value => value + 1), [])
  useEffect(() => {
    let active = true
    setError('')
    void load().then(result => { if (active) setData(result) }, failure => { if (active) setError(errorText(failure)) })
    return () => { active = false }
  }, [load, attempt])
  return { data, setData, error, reload }
}

export function LoadState({ error, loading, retry }: { error: string; loading: string; retry: () => void }) {
  const t = useT()
  return error ? <div className="load-error"><ErrorMessage>{t(error)}</ErrorMessage><Button onClick={retry}>{t('Try again')}</Button></div>
    : <Skeleton label={loading} />
}

export function CopyButton({ value, label }: { value: string; label?: string }) {
  const t = useT()
  const [feedback, setFeedback] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setFeedback(t('Copied to clipboard.'))
    } catch {
      setFeedback(t('Select the text to copy it manually.'))
    }
  }
  return <span className="copy-control"><Button icon={Copy} onClick={() => { void copy() }}>{label ?? t('Copy')}</Button><small role="status">{feedback}</small></span>
}

/** Takes focus when it appears, so a keyboard user is not left on the page body after a confirmation dialog. */
export function Outcome({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { ref.current?.focus() }, [])
  return <div ref={ref} tabIndex={-1} className="outcome">{children}</div>
}

/** A secret the server returns once: it lives only in component state and is gone after "Done". */
export function SecretReveal({ title, value, done }: { title: string; value: string; done: () => void }) {
  const t = useT()
  return <Outcome><div className="secret-reveal" role="group" aria-label={title}>
    <strong>{title}</strong>
    <p className="muted">{t('Copy it now. You will not see it again.')}</p>
    <pre tabIndex={0}>{value}</pre>
    <div className="actions-row"><CopyButton value={value} /><Button variant="primary" onClick={done}>{t('I saved it')}</Button></div>
  </div></Outcome>
}

export function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '' : date.toLocaleDateString(globalThis.document?.documentElement.lang || undefined, { dateStyle: 'medium' })
}
