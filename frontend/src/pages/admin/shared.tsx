import { RecentSignIn } from '../../components/recent-sign-in'
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ArrowRight, ShieldCheck } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, RequestError } from '../../api'
import type { EventRow } from '../../api-admin'
import { Button, Dialog, Empty, ErrorMessage, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Skeleton } from '../../components/skeleton'
import '../../table.css'

export const words = (value: string) => value.replace(/[-_]/g, ' ')
export const sentence = (value: string) => value.charAt(0).toUpperCase() + value.slice(1)
export const when = (value?: string | null) => value ? new Date(value).toLocaleString() : ''

/** Lets a page refresh the navigation badges after it decides something. */
export const CountsContext = createContext<() => void>(() => undefined)
export const useRefreshCounts = () => useContext(CountsContext)

export function useResource<T>(path: string, account: string) {
  const key = account + ' ' + path
  const [state, setState] = useState<{ key: string; data?: T; error?: unknown }>()
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (!path) return
    let active = true
    setState(previous => previous?.key === key ? { key, data: previous.data } : { key })
    void api<T>(path, 'GET', undefined, account)
      .then(data => { if (active) setState({ key, data }) })
      .catch((error: unknown) => { if (active) setState(previous => ({ key, data: previous?.key === key ? previous.data : undefined, error })) })
    return () => { active = false }
  }, [key, path, account, revision])
  const current = state?.key === key ? state : undefined
  const reload = useCallback(() => setRevision(value => value + 1), [])
  return { data: current?.data, error: current?.error, reload }
}

/** `changed` reloads what was on screen when the server says it is no longer what the admin saw. */
export function useAction(changed?: () => void) {
  const t = useT()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  const [done, setDone] = useState('')
  const running = useRef(false)
  async function run(work: () => Promise<unknown>) {
    if (running.current) return false
    running.current = true
    setBusy(true)
    setError(undefined)
    setDone('')
    try {
      await work()
      setDone(t('Saved'))
      return true
    } catch (reason) {
      setError(reason)
      if (reason instanceof RequestError && reason.code === 'revision_changed') changed?.()
      return false
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  return {
    busy,
    error,
    run,
    notice: <ActionNotice error={error} done={done} />,
  }
}

/** A confirmed dialog can leave focus on a button that is now disabled or gone; move it to the result. */
export function focusIfLost(target: HTMLElement | null) {
  const active = document.activeElement
  if (!active || active === document.body || active.matches(':disabled')) target?.focus()
}

function ActionNotice({ error, done }: { error: unknown; done: string }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { if (error !== undefined || done) focusIfLost(ref.current) }, [error, done])
  return <div ref={ref} tabIndex={-1}>{error !== undefined && <Failure error={error} />}{done && <p className="chip verified" role="status">{done}</p>}</div>
}

export function needsRecentSignIn(error: unknown) {
  return error instanceof RequestError && (error.status === 428 || error.code === 'recent_sign_in_required')
}

export function Failure({ error, retry }: { error: unknown; retry?: () => void }) {
  const t = useT()
  if (needsRecentSignIn(error)) return <RecentSignIn />
  // A refused load is a permission state; a refused action keeps the server's explanation.
  if (retry && error instanceof RequestError && error.status === 403) return <Panel><Empty icon={ShieldCheck} title={t('You do not have access to this')} /></Panel>
  return <>
    <ErrorMessage>{t(error instanceof RequestError && error.code === 'action_unavailable' ? 'This review action is unavailable.'
      : error instanceof RequestError && error.code === 'revision_changed' ? 'This changed since you opened it. Check it again before deciding.'
      : error instanceof Error ? error.message : 'Request failed. Please try again.')}</ErrorMessage>
    {retry && <div><Button onClick={retry}>{t('Try again')}</Button></div>}
  </>
}

export function Loaded<T>({ resource, children }: { resource: { data?: T; error?: unknown; reload: () => void }; children: (data: T) => ReactNode }) {
  const t = useT()
  return <>
    {resource.error !== undefined && <Failure error={resource.error} retry={resource.reload} />}
    {resource.data !== undefined ? children(resource.data) : resource.error === undefined && <Skeleton label={t('Loading…')} />}
  </>
}

/** Cursor or offset filters mirrored into the address bar without reloading the page. */
export function useSearchState() {
  const [search, setSearch] = useState(() => globalThis.location?.search ?? '')
  const update = useCallback((query: string) => {
    const next = query ? `?${query}` : ''
    history.replaceState(history.state, '', location.pathname + next)
    setSearch(next)
  }, [])
  return [search, update] as const
}

export function Pager({ previous, next }: { previous?: () => void; next?: () => void }) {
  const t = useT()
  if (!previous && !next) return null
  return <div className="manage-actions">
    <Button disabled={!previous} onClick={previous}>{t('Previous')}</Button>
    <Button disabled={!next} onClick={next}>{t('Next')}</Button>
  </div>
}

export function Form({ children, submit, className = 'form' }: { children: ReactNode; submit: (form: FormData) => void; className?: string }) {
  return <form className={className} onSubmit={(event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    submit(new FormData(event.currentTarget))
  }}>{children}</form>
}

/** Confirmation that records why. When the reason is optional, submitting it empty is allowed. */
export function ReasonDialog({ title, note, confirm, required = true, submit, close }: { title: string; note?: string; confirm: string; required?: boolean; submit: (reason: string) => void; close: () => void }) {
  const t = useT()
  return <Dialog title={sentence(title)} close={close}>
    {note && <p>{note}</p>}
    <Form submit={form => {
      const reason = String(form.get('reason') || '').trim()
      if (!required || reason.length >= 4) submit(reason)
    }}>
      <label>{required ? t('Reason') : t('Reason (optional)')}<textarea name="reason" required={required} minLength={required ? 4 : undefined} maxLength={240} /></label>
      <Button type="submit" variant="danger"><span className="cap">{confirm}</span></Button>
      <Button onClick={close}>{t('Cancel')}</Button>
    </Form>
  </Dialog>
}

export function Badge({ count }: { count?: number }) {
  const t = useT()
  return count ? <span className="manage-badge" aria-label={t('{count} pending', { count })}>{count > 99 ? '99+' : count}</span> : null
}

export function Tabs({ label, items }: { label: string; items: { href: string; title: string; icon?: LucideIcon; current: boolean; count?: number }[] }) {
  const nav = useRef<HTMLElement>(null)
  // The row scrolls on narrow screens; the open section must stay in sight, also once badges widen the row.
  const badges = items.reduce((total, item) => total + (item.count ?? 0), 0)
  useEffect(() => { nav.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'center' }) }, [badges])
  return <nav ref={nav} className="manage-tabs" aria-label={label}>
    {items.map(({ href, title, icon: Icon, current, count }) => <a key={href} href={href} aria-current={current ? 'page' : undefined}>
      {Icon && <Icon size={16} aria-hidden />}{title}<Badge count={count} />
    </a>)}
  </nav>
}

export function ResourceLink({ href, title, icon: Icon, description, badge }: { href: string; title: string; icon: LucideIcon; description?: string; badge?: string }) {
  return <a className="management-resource" href={href}>
    <span className="tile-icon"><Icon size={20} aria-hidden /></span>
    <span className="management-copy"><strong>{title}</strong>{description && <small>{description}</small>}</span>
    {badge && <span className="chip cap">{badge}</span>}
    <ArrowRight className="management-arrow" size={17} aria-hidden />
  </a>
}

export function Log({ rows }: { rows: EventRow[] }) {
  const t = useT()
  return <div className="manage-log">
    {rows.length ? rows.map((e, i) => <div key={i}>
      <span>{[
        e.event || e.action || e.method,
        e.target,
        e.actor && t('by {actor}', { actor: e.actor }),
        e.status || e.outcome,
        e.error,
        e.sent_count != null ? t('{count} sent', { count: e.sent_count }) : '',
        e.failed_count != null ? t('{count} failed', { count: e.failed_count }) : '',
        e.fail_reason,
        e.delivered === true ? t('Delivered') : '',
      ].filter(Boolean).join(' · ')}</span>
      <small>{when(e.at || e.created_at)}</small>
    </div>) : <p className="muted">{t('No activity yet.')}</p>}
  </div>
}
