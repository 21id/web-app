import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Button } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { effectiveTheme, themeChanged } from '../theme'
import { connectFrame, frameAddress } from './frame'
import type { Connection } from './frame'
import type { Size, WidgetCard } from './layout'
import { openPath, sendOpenPath } from './open-path'

function subscribeTheme(change: () => void) {
  const system = matchMedia('(prefers-color-scheme: light)')
  window.addEventListener(themeChanged, change)
  system.addEventListener('change', change)
  return () => { window.removeEventListener(themeChanged, change); system.removeEventListener('change', change) }
}

/** Opens the widget's app in its own window, only on a click in this very frame. */
function openApp(frame: HTMLIFrameElement | null, slug: string, path: string | undefined) {
  if (document.activeElement !== frame || !navigator.userActivation?.isActive) return
  sendOpenPath(slug, path)
  location.assign(`/mini/${slug}`)
}

/** One widget in its closed frame. Give `demo` for a preview; without it the parent sends data through `connected`. */
export function WidgetFrame({ widget, size, demo, connected, refresh, reload, unsupported }: {
  widget: WidgetCard; size: Size; demo?: { data: unknown }
  connected?: (connection: Connection | undefined) => void; refresh?: () => void
  /** For addresses that expire: gets a new one instead of loading the old again. */
  reload?: () => void
  /** This browser cannot run widgets, so there is nothing to ask data for. */
  unsupported?: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const theme = useSyncExternalStore(subscribeTheme, effectiveTheme)
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<'loading' | 'ready' | 'failed' | 'unsupported'>('loading')
  const frame = useRef<HTMLIFrameElement>(null)
  const connection = useRef<Connection>(undefined)
  const view = useRef({ size, theme, lang: locale })
  const props = useRef({ demo, connected, refresh, unsupported, widget })
  const allowed = frameAddress(widget.frame_url)

  // Before the connection effect, which reads them.
  useLayoutEffect(() => {
    props.current = { demo, connected, refresh, unsupported, widget }
    view.current = { size, theme, lang: locale }
    connection.current?.update(view.current)
  }, [demo, connected, refresh, unsupported, widget, size, theme, locale])

  const slug = widget.app.slug
  useEffect(() => {
    if (!frame.current) return
    setState('loading')
    const { demo, widget: { has_data: hasData } } = props.current
    const current = connectFrame(frame.current, view.current, demo && (hasData ? demo : {}), {
      ready: () => { setState('ready'); props.current.connected?.(current) },
      gone: () => { setState('failed'); props.current.connected?.(undefined) },
      unsupported: () => { setState('unsupported'); props.current.unsupported?.() },
      refresh: () => props.current.refresh?.(),
      // A preview leads to the start page only: nobody chose this widget yet.
      open: path => {
        const { demo, widget } = props.current
        openApp(frame.current, slug, demo ? undefined : path ?? openPath(widget.open, widget.frame_url))
      },
    })
    connection.current = current
    return () => { current.stop(); props.current.connected?.(undefined) }
  }, [widget.frame_url, attempt, slug])

  const again = useCallback(() => {
    if (reload) reload()
    setState('loading')
    setAttempt(value => value + 1)
  }, [reload])

  if (state === 'unsupported') return <div className="widget-cover" role="status">
    <p>{t('This browser can’t show widgets yet. Try the latest Chrome, Edge, Firefox or Safari.')}</p>
  </div>
  if (!allowed || state === 'failed') return <div className="widget-cover" role="alert">
    <p>{allowed ? t('The widget did not answer.') : t('This app has an address that 21ID will not open.')}</p>
    {allowed && <Button onClick={again}>{t('Try again')}</Button>}
  </div>
  return <>
    <iframe key={attempt} ref={frame} src={widget.frame_url} title={widget.title} sandbox="allow-scripts" allow="" referrerPolicy="no-referrer" loading="lazy" data-ready={state === 'ready' || undefined} />
    {state === 'loading' && <span className="widget-loading" role="status"><span className="visually-hidden">{t('Loading…')}</span></span>}
  </>
}
