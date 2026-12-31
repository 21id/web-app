import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Flag, RotateCw, WifiOff, X } from 'lucide-react'
import { Button, Dialog, ErrorMessage } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { RequestError } from '../api'
import { errorText } from '../api-platform'
import { consentScopes, grantConsent, launchMiniApp, reportMiniApp } from './api'
import type { MiniApp, MiniScope } from './api'
import { Consent } from './consent'
import type { ConsentAccount } from './consent'
import { frameOrigin, readMessage } from './protocol'
import { effectiveTheme } from '../theme'
import { openPath, takeOpenPath } from '../widgets/open-path'
import './mini.css'

/** An app that has neither loaded nor said it is ready by now is reported as failed. */
const loadLimit = 20_000
/** How long an app has to take over the Back button before the window closes instead. */
const backLimit = 500

type Phase =
  | { kind: 'launching' }
  | { kind: 'consent'; scopes: MiniScope[] }
  | { kind: 'running'; url: string; origin: string; attempt: number; loaded: boolean }
  | { kind: 'failed'; message: string }

function subscribeOnline(change: () => void) {
  window.addEventListener('online', change)
  window.addEventListener('offline', change)
  return () => { window.removeEventListener('online', change); window.removeEventListener('offline', change) }
}

function safeArea(probe: HTMLElement | null) {
  const style = probe ? getComputedStyle(probe) : undefined
  const px = (value?: string) => Number.parseFloat(value ?? '') || 0
  // The window header already covers the top inset.
  return { top: 0, right: px(style?.paddingRight), bottom: px(style?.paddingBottom), left: px(style?.paddingLeft) }
}

/** The window as it looks while still sitting on the icon it grows from. */
function collapsed(from?: DOMRect): Keyframe {
  if (!from?.width) return { transform: 'translateY(24px) scale(.96)', opacity: 0, borderRadius: '20px' }
  const x = from.left + from.width / 2 - innerWidth / 2
  const y = from.top + from.height / 2 - innerHeight / 2
  return { transform: `translate(${x}px, ${y}px) scale(${from.width / innerWidth}, ${from.height / innerHeight})`, opacity: .3, borderRadius: '30%' }
}

const moves = (element: Element) => typeof element.animate === 'function' && !matchMedia('(prefers-reduced-motion: reduce)').matches

export function MiniWindow({ app, account, student, close, from, closing, closed }: {
  app: MiniApp; account: string; student: ConsentAccount; close: () => void; from?: DOMRect; closing?: boolean; closed?: () => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const online = useSyncExternalStore(subscribeOnline, () => navigator.onLine)
  const [phase, setPhase] = useState<Phase>({ kind: 'launching' })
  const [busy, setBusy] = useState(false)
  const [consentError, setConsentError] = useState('')
  const [link, setLink] = useState('')
  const [reporting, setReporting] = useState(false)
  const [reported, setReported] = useState(false)
  const [reportError, setReportError] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  const probe = useRef<HTMLDivElement>(null)
  const data = useRef('')
  const sent = useRef(false)
  // The origin of a page that can go back itself, and the wait for its answer.
  const back = useRef('')
  const unanswered = useRef<ReturnType<typeof setTimeout>>(undefined)
  const answered = useCallback(() => {
    clearTimeout(unanswered.current)
    unanswered.current = undefined
  }, [])
  const resetBack = useCallback(() => {
    back.current = ''
    answered()
  }, [answered])
  // A widget may have asked for one page of this app.
  const [path] = useState(() => openPath(takeOpenPath(app.slug), app.url))
  // Only the newest launch may change the window.
  const sequence = useRef(0)

  const start = useCallback(async () => {
    const run = ++sequence.current
    sent.current = false
    setPhase({ kind: 'launching' })
    try {
      const launch = await launchMiniApp(app.id, locale, account, path).catch(error => {
        // The server refuses the page, not the app.
        if (path && error instanceof RequestError && error.status === 422) return launchMiniApp(app.id, locale, account)
        throw error
      })
      if (run !== sequence.current) return
      const origin = path && URL.parse(launch.url)?.origin !== URL.parse(app.url)?.origin ? null : frameOrigin(launch.url, location)
      data.current = launch.data
      setPhase(origin ? { kind: 'running', url: launch.url, origin, attempt: run, loaded: false }
        : { kind: 'failed', message: t('This app has an address that 21ID will not open.') })
    } catch (error) {
      if (run !== sequence.current) return
      const scopes = consentScopes(error)
      setPhase(scopes ? { kind: 'consent', scopes } : { kind: 'failed', message: t(errorText(error)) })
    }
  }, [app.id, app.url, path, account, locale, t])

  useEffect(() => {
    void start()
    return () => { sequence.current += 1 }
  }, [start])

  async function agree(chosen: string[], asked: MiniScope[]) {
    setBusy(true)
    setConsentError('')
    try {
      await grantConsent(app.id, chosen, asked.map(scope => scope.id), account)
      await start()
    } catch (error) {
      const fresh = consentScopes(error)
      if (fresh) setPhase({ kind: 'consent', scopes: fresh })
      setConsentError(fresh ? 'The app changed what it asks for. Check the list again.' : errorText(error))
    } finally {
      setBusy(false)
    }
  }

  const origin = phase.kind === 'running' ? phase.origin : ''
  useEffect(() => {
    if (!origin) return
    let active = true
    let refreshing = false
    const post = () => {
      sent.current = true
      frame.current?.contentWindow?.postMessage({
        type: '21id:launch', data: data.current, lang: locale,
        theme: effectiveTheme(), safeArea: safeArea(probe.current),
      }, origin)
    }
    async function refresh() {
      if (refreshing) return
      refreshing = true
      try {
        const launch = await launchMiniApp(app.id, locale, account)
        // A launch for another origin must never reach the frame that is open.
        if (!active || frameOrigin(launch.url, location) !== origin) return
        data.current = launch.data
        post()
      } catch (error) {
        if (!active) return
        const scopes = consentScopes(error)
        setPhase(scopes ? { kind: 'consent', scopes } : { kind: 'failed', message: t(errorText(error)) })
      } finally {
        refreshing = false
      }
    }
    function receive(event: MessageEvent) {
      const message = readMessage(event, frame.current?.contentWindow, origin)
      if (!message) return
      if (message.type === 'close') close()
      else if (message.type === 'open-link') setLink(message.url)
      else if (message.type === 'refresh') void refresh()
      else if (message.type === 'back-state') back.current = message.canGoBack ? origin : ''
      else if (message.type === 'back-handled') answered()
      else {
        setPhase(current => current.kind === 'running' ? { ...current, loaded: true } : current)
        // Launch data is single use, so a second "ready" (the app reloaded itself) gets a new one.
        if (sent.current) void refresh()
        else post()
      }
    }
    window.addEventListener('message', receive)
    return () => { active = false; window.removeEventListener('message', receive) }
  }, [origin, app.id, account, locale, close, t, answered])

  // Another frame starts with nothing to go back to.
  useEffect(() => resetBack, [origin, resetBack])

  const waiting = phase.kind === 'running' && !phase.loaded
  useEffect(() => {
    if (!waiting || !online) return
    const timer = setTimeout(() => setPhase({ kind: 'failed', message: t('The app did not answer in time.') }), loadLimit)
    return () => clearTimeout(timer)
  }, [waiting, online, t])

  useLayoutEffect(() => {
    const element = dialog.current
    const trigger = document.activeElement
    element?.showModal()
    closeButton.current?.focus()
    if (element && moves(element)) element.animate([collapsed(from), { transform: 'none', opacity: 1, borderRadius: '0px' }], { duration: 420, easing: 'cubic-bezier(.2, .8, .2, 1)' })
    return () => {
      element?.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps -- the opening animation runs once

  useEffect(() => {
    const element = dialog.current
    if (!closing || !element) return
    if (!moves(element)) { closed?.(); return }
    const animation = element.animate([{ transform: 'none', opacity: 1, borderRadius: '0px' }, collapsed(from)], { duration: 300, easing: 'cubic-bezier(.4, 0, .2, 1)', fill: 'forwards' })
    void animation.finished.then(() => closed?.(), () => {})
    return () => animation.cancel()
  }, [closing, closed, from])

  useEffect(() => {
    const button = window.Telegram?.WebApp?.BackButton
    if (!button) return
    function press() {
      if (!back.current) return close()
      // A second press while waiting changes nothing: the first one still closes on time.
      if (unanswered.current !== undefined) return
      unanswered.current = setTimeout(close, backLimit)
      frame.current?.contentWindow?.postMessage({ type: '21id:back' }, back.current)
    }
    button.onClick(press)
    button.show()
    return () => { button.offClick(press); button.hide(); answered() }
  }, [close, answered])

  async function report(reason: string) {
    setBusy(true)
    setReportError('')
    try {
      await reportMiniApp(app.id, reason, account)
      setReporting(false)
      setReported(true)
    } catch (error) {
      setReportError(errorText(error))
    } finally {
      setBusy(false)
    }
  }

  let host = ''
  try { host = new URL(phase.kind === 'running' ? phase.url : app.url).host } catch { /* no host to show */ }

  return <dialog ref={dialog} className="mini-window" aria-label={app.name}
    // Nested dialogs bubble their own cancel through React; Escape there must only close them.
    onCancel={event => { if (event.target !== event.currentTarget) return; event.preventDefault(); close() }}>
    <header className="mini-bar">
      <button ref={closeButton} type="button" className="icon-button" aria-label={t('Close app')} onClick={close}><X size={21} aria-hidden /></button>
      <div className="mini-title"><strong>{app.name}{app.test && <span className="chip sensitive">{t('Test')}</span>}</strong><span>{host}</span></div>
      <button type="button" className="icon-button" aria-label={t('Reload app')} onClick={() => { void start() }}><RotateCw size={19} aria-hidden /></button>
      <button type="button" className="icon-button" aria-label={t('Report app')} onClick={() => { setReportError(''); setReporting(true) }}><Flag size={19} aria-hidden /></button>
    </header>
    {reported && <p className="mini-banner" role="status">{t('Thank you. An administrator will check the report.')}</p>}
    {!online && <p className="mini-banner" role="alert"><WifiOff size={16} aria-hidden />{t('You are offline. The app may not work until the connection returns.')}</p>}
    <div className="mini-body">
      {(phase.kind === 'launching' || waiting) && <div className="mini-state" role="status"><span className="mini-spinner" aria-hidden />{t('Opening {name}…', { name: app.name })}</div>}
      {phase.kind === 'failed' && <div className="mini-state">
        <h2>{online ? t('The app could not be opened') : t('You are offline')}</h2>
        <p className="muted" role="alert">{phase.message}</p>
        <Button variant="primary" icon={RotateCw} onClick={() => { void start() }}>{t('Try again')}</Button>
      </div>}
      {phase.kind === 'consent' && <Consent key={phase.scopes.map(scope => scope.id).join()} app={app} account={student} host={host} scopes={phase.scopes} busy={busy} error={consentError}
        agree={chosen => { void agree(chosen, phase.scopes) }} cancel={close} />}
      {phase.kind === 'running' && <iframe ref={frame} key={phase.attempt} title={app.name} src={phase.url} data-loaded={phase.loaded}
        sandbox="allow-scripts allow-same-origin allow-forms allow-popups" allow="" referrerPolicy="no-referrer"
        onLoad={() => { resetBack(); setPhase(current => current.kind === 'running' ? { ...current, loaded: true } : current) }} />}
    </div>
    <div ref={probe} className="mini-probe" aria-hidden />
    {link && <Dialog title={t('Open this link?')} close={() => setLink('')}>
      <p className="muted">{t('{name} wants to open a page outside 21ID.', { name: app.name })}</p>
      <pre tabIndex={0}>{link}</pre>
      <div className="dialog-actions"><Button onClick={() => setLink('')}>{t('Cancel')}</Button>
        <a className="button primary" href={link} target="_blank" rel="noopener noreferrer" onClick={event => {
          const telegram = window.Telegram?.WebApp
          if (telegram?.initData && telegram.openLink) {
            event.preventDefault()
            telegram.openLink(link)
          }
          setLink('')
        }}>{t('Open link')}</a></div>
    </Dialog>}
    {reporting && <Dialog title={t('Report {name}', { name: app.name })} close={() => setReporting(false)}>
      <form className="form" onSubmit={event => {
        event.preventDefault()
        const reason = String(new FormData(event.currentTarget).get('reason')).trim()
        if (reason.length >= 4) void report(reason)
      }}>
        <label>{t('What is wrong?')}<textarea name="reason" rows={4} required minLength={4} maxLength={240} /></label>
        <ErrorMessage>{t(reportError)}</ErrorMessage>
        <Button type="submit" variant="primary" disabled={busy}>{t('Send report')}</Button>
      </form>
    </Dialog>}
  </dialog>
}
