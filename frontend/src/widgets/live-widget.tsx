import { useCallback, useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { errorText } from '../api-platform'
import { Button } from '../components/ui'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import type { Locale } from '../i18n'
import { consentScopes } from '../mini/api'
import type { ConsentAccount } from '../mini/consent'
import { AppGlyph, useAppColour } from '../mini/glyph'
import { listWidgets, widgetData } from './api'
import { WidgetConsent } from './consent'
import type { Asking } from './consent'
import { createFeed } from './feed'
import type { Answer, Feed, FeedState } from './feed'
import type { Connection } from './frame'
import type { Size, WidgetCard } from './layout'
import { WidgetFrame } from './widget-frame'
import './widgets.css'

/** On screen and in a tab somebody looks at. */
function useVisible(ref: React.RefObject<HTMLElement | null>) {
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined')
  const [open, setOpen] = useState(!document.hidden)
  useEffect(() => {
    const change = () => setOpen(!document.hidden)
    document.addEventListener('visibilitychange', change)
    return () => document.removeEventListener('visibilitychange', change)
  }, [])
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(entries => setNear(entries.at(-1)!.isIntersecting))
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [ref])
  return near && open
}

const clock = (at: string | number, locale: Locale) =>
  formatDate(at, locale, new Date(at).toDateString() === new Date().toDateString() ? { timeStyle: 'short' } : { dateStyle: 'short', timeStyle: 'short' })

export function RemovedWidget({ remove }: { remove: () => void }) {
  const t = useT()
  return <div className="widget-cover">
    <p>{t('This widget is not available now.')}</p>
    <Button onClick={remove}>{t('Remove')}</Button>
  </div>
}

export function LiveWidget({ widget, size, account, student, remove }: {
  widget: WidgetCard; size: Size; account: string; student: ConsentAccount; remove: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const colour = useAppColour(widget.app)
  const box = useRef<HTMLElement>(null)
  const visible = useVisible(box)
  const [state, setState] = useState<FeedState>({ loading: false })
  const [connection, setConnection] = useState<Connection>()
  const [allowed, setAllowed] = useState(widget.consent !== 'required')
  const [asking, setAsking] = useState<Asking>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [unsupported, setUnsupported] = useState(false)
  const cannotRun = useCallback(() => setUnsupported(true), [])
  const feed = useRef<Feed>(undefined)
  const last = useRef<Answer>(undefined)
  const port = useRef<Connection>(undefined)

  useEffect(() => {
    if (!widget.has_data || !allowed) return
    const current = createFeed({
      ask: refresh => widgetData(widget.id, refresh, locale, account),
      refreshSeconds: widget.refresh_seconds,
      show: answer => { last.current = answer; port.current?.data(answer.data, answer.at) },
      fail: code => port.current?.error(code),
      change: setState,
    })
    feed.current = current
    return () => { current.stop(); feed.current = undefined }
  }, [widget.id, widget.has_data, widget.refresh_seconds, allowed, locale, account])

  useEffect(() => {
    port.current = connection
    if (connection && last.current) connection.data(last.current.data, last.current.at)
  }, [connection])
  useEffect(() => { feed.current?.activate(visible && Boolean(connection)) }, [visible, connection, allowed, locale])
  const refresh = useCallback(() => feed.current?.refresh(true), [])

  /** The server names the permissions of the whole app, as when the app is opened. */
  async function ask() {
    setBusy(true)
    setError('')
    try {
      const scopes = state.consent ?? await widgetData(widget.id, false, locale, account).then(() => undefined, failure => {
        const asked = consentScopes(failure)
        if (!asked) throw failure
        return asked
      })
      if (!scopes) { setAllowed(true); return }
      // Only the public card names the widget's own permissions.
      const card = (await listWidgets(locale)).find(item => item.id === widget.id)
      if (!card) throw new Error('This widget is not available now.')
      setAsking({ widget, scopes, needed: card.scopes.map(scope => scope.id) })
    } catch (failure) {
      setError(errorText(failure))
    } finally {
      setBusy(false)
    }
  }
  function granted() {
    setAsking(undefined)
    setAllowed(true)
    feed.current?.retry()
  }

  const locked = !allowed || Boolean(state.consent)
  const old = state.at !== undefined && Date.now() - Date.parse(state.at) > Math.max(widget.refresh_seconds * 2000, 300_000)
  const problem = state.problem && { failed: t('The app did not answer.'), timeout: t('The app took too long to answer.'), offline: t('You are offline'), gone: '' }[state.problem]
  const note = state.wait ? t('Next update at {time}', { time: clock(state.wait, locale) }) : (problem || old) && state.at ? t('Data from {time}', { time: clock(state.at, locale) }) : ''

  return <article ref={box} className="widget-tile" aria-label={widget.title}>
    <header>
      <a href={`/mini/${widget.app.slug}`} title={t('Open {name}', { name: widget.app.name })}><AppGlyph app={widget.app} style={colour} /><strong>{widget.title}</strong></a>
      {widget.has_data && !locked && !unsupported && state.problem !== 'gone' && <button type="button" className="widget-refresh" data-busy={state.loading || undefined} aria-label={t('Refresh {name}', { name: widget.title })} title={t('Refresh')} onClick={() => feed.current?.refresh()}><RefreshCw size={15} aria-hidden /></button>}
    </header>
    <div className="widget-body">
      {state.problem === 'gone' ? <RemovedWidget remove={remove} />
        : locked ? <div className="widget-cover">
          <p>{error ? t(error) : t('The widget needs your permission to show your data.')}</p>
          <Button variant="primary" disabled={busy} onClick={() => { void ask() }}>{t('Allow access')}</Button>
        </div>
          : <>
            <WidgetFrame widget={widget} size={size} connected={setConnection} refresh={refresh} unsupported={cannotRun} />
            {problem && !state.at && <div className="widget-cover" role="alert"><p>{problem}</p><Button onClick={() => feed.current?.retry()}>{t('Try again')}</Button></div>}
          </>}
    </div>
    {note && !locked && <p className="widget-note" role="status" title={problem || undefined}>{note}</p>}
    {asking && <WidgetConsent asking={asking} account={account} student={student} granted={granted} close={() => setAsking(undefined)} />}
  </article>
}
