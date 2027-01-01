import { useCallback, useEffect, useRef, useState } from 'react'
import { Home, LogOut, Wifi, WifiOff } from 'lucide-react'
import { DeviceView } from '../components/device-view'
import type { Card } from '../components/device-view'
import { Button, useTitle } from '../components/ui'
import { useLocale, useT } from '../i18n'
import './terminal.css'

/** The browser kind of 21ID Screen: it speaks the same protocol as the panel and draws the same views. */
const stored = '21id:terminal'
const base = '/api/terminal'
const firmware = 'web-1'

type Session = { token?: string; nickname: string; expires_in: number; warn_s: number }
type Answer = { state: string; view: Card; title: string; subtitle?: string; refresh_s: number | null; toast: string | null; session: Session | null; camera: { prompt: string } | null }
class Refused extends Error { constructor(public code: string) { super(code) } }

export function TerminalScreen() {
  const t = useT()
  const { locale } = useLocale()
  useTitle(t('Screen'))
  const [token, setToken] = useState(() => localStorage.getItem(stored) ?? '')
  const [code, setCode] = useState('')
  const [answer, setAnswer] = useState<Answer>()
  const [online, setOnline] = useState(true)
  const [blocked, setBlocked] = useState(false)
  const [left, setLeft] = useState<number>()
  const [clock, setClock] = useState(() => new Date())
  // Kept outside rendering: every request needs the latest ones.
  const beat = useRef('')
  const session = useRef('')
  const state = useRef<string | undefined>(undefined)
  const touched = useRef(0)
  const beating = useRef<Promise<void>>(undefined)
  const [failures, setFailures] = useState(0)
  const video = useRef<HTMLVideoElement>(null)

  const forget = useCallback(() => {
    localStorage.removeItem(stored)
    beat.current = session.current = ''
    state.current = undefined
    setToken('')
    setAnswer(undefined)
  }, [])

  const call = useCallback(async (path: string, init: RequestInit = {}): Promise<Response> => {
    const headers = new Headers(init.headers)
    if (token) headers.set('Authorization', `Bearer ${token}`)
    if (beat.current) headers.set('X-Terminal-Beat', beat.current)
    if (session.current) headers.set('X-Terminal-Session', session.current)
    if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
    const response = await fetch(path, { ...init, headers, credentials: 'omit' }).catch(error => { setOnline(false); throw error })
    setOnline(true)
    if (response.ok) return response
    const body = await response.json().catch(() => null) as { code?: string } | null
    if (body?.code === 'terminal_revoked') forget()
    if (body?.code === 'terminal_cloned') setBlocked(true)
    throw new Refused(body?.code ?? String(response.status))
  }, [token, forget])

  // One at a time: answers that cross would look like a second holder of the token, which blocks the screen.
  const heartbeat = useCallback(() => {
    beating.current ??= (async () => {
      const data = await (await call(`${base}/heartbeat`, { method: 'POST', body: JSON.stringify({ beat: beat.current, firmware }) })).json() as { beat: string; expires_in: number | null }
      beat.current = data.beat
    })().finally(() => { beating.current = undefined })
    return beating.current
  }, [call])

  const view = useCallback(async (event?: string, values?: Record<string, string | number | boolean>) => {
    const send = async () => await (await call(`${base}/view`, { method: 'POST', body: JSON.stringify({ state: state.current, event, values, lang: locale }) })).json() as Answer
    let data: Answer
    try {
      try {
        data = await send()
      } catch (error) {
        if (!(error instanceof Refused && error.code === 'stale_beat')) throw error
        await heartbeat()
        data = await send()
      }
    } catch {
      // No network or a busy server: the screen asks again by itself.
      setFailures(value => value + 1)
      return
    }
    state.current = data.state
    if (!data.session) session.current = ''
    else if (data.session.token) session.current = data.session.token
    setLeft(data.session?.expires_in)
    setAnswer(data)
  }, [call, heartbeat, locale])

  // Pairing: show a code until an administrator types it in.
  useEffect(() => {
    if (token) return
    let stopped = false
    let timer: number
    const poll = async (pairing: string) => {
      try {
        const data = await (await call(`${base}/pair/poll`, { method: 'POST', body: JSON.stringify({ pairing }) })).json() as { status: string; token?: string }
        if (stopped) return
        if (data.token) { localStorage.setItem(stored, data.token); setBlocked(false); setToken(data.token); return }
        timer = window.setTimeout(() => { void poll(pairing) }, 3000)
      } catch {
        if (!stopped) timer = window.setTimeout(() => { void start() }, 5000)
      }
    }
    const start = async () => {
      try {
        const data = await (await call(`${base}/pair`, { method: 'POST', body: JSON.stringify({ kind: 'browser', firmware }) })).json() as { code: string; pairing: string }
        if (stopped) return
        setCode(data.code)
        timer = window.setTimeout(() => { void poll(data.pairing) }, 3000)
      } catch {
        if (!stopped) timer = window.setTimeout(() => { void start() }, 5000)
      }
    }
    void start()
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [token, call])

  useEffect(() => {
    if (!token || blocked) return
    void heartbeat().then(() => view()).catch(() => setFailures(value => value + 1))
    const timer = window.setInterval(() => { void heartbeat().catch(() => undefined) }, 30_000)
    return () => window.clearInterval(timer)
  }, [token, blocked, heartbeat, view])

  useEffect(() => {
    if (!failures || !token || blocked) return
    const timer = window.setTimeout(() => { void view() }, 5000)
    return () => window.clearTimeout(timer)
  }, [failures, token, blocked, view])

  useEffect(() => {
    if (!answer?.refresh_s) return
    const timer = window.setTimeout(() => { void view() }, answer.refresh_s * 1000)
    return () => window.clearTimeout(timer)
  }, [answer, view])

  useEffect(() => {
    const timer = window.setInterval(() => {
      setClock(new Date())
      setLeft(value => value === undefined ? undefined : Math.max(0, value - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])

  // The server ends the session by itself; this only clears the screen.
  useEffect(() => { if (left === 0) { setLeft(undefined); void view() } }, [left, view])

  const touch = useCallback(async (now = false) => {
    if (!session.current || (!now && Date.now() - touched.current < 5000)) return
    touched.current = Date.now()
    try {
      const data = await (await call(`${base}/session/touch`, { method: 'POST' })).json() as { expires_in: number }
      setLeft(data.expires_in)
    } catch {
      void view()
    }
  }, [call, view])

  const signOut = useCallback(async () => {
    await call(`${base}/session`, { method: 'DELETE' }).catch(() => undefined)
    session.current = ''
    setLeft(undefined)
    await view()
  }, [call, view])

  const load = useCallback(async (url: string) => URL.createObjectURL(await (await call(url)).blob()), [call])

  const filming = Boolean(answer?.camera)
  useEffect(() => {
    if (!filming) return
    let stream: MediaStream | undefined
    let stopped = false
    let sending = false
    const canvas = document.createElement('canvas')
    void navigator.mediaDevices?.getUserMedia({ video: { width: 640, facingMode: 'user' } }).then(found => {
      if (stopped) { found.getTracks().forEach(track => track.stop()); return }
      stream = found
      if (video.current) { video.current.srcObject = found; void video.current.play() }
    }).catch(() => undefined)
    const timer = window.setInterval(() => {
      const source = video.current
      if (!source?.videoWidth || sending) return
      canvas.width = Math.min(640, source.videoWidth)
      canvas.height = Math.round(source.videoHeight * canvas.width / source.videoWidth)
      canvas.getContext('2d')?.drawImage(source, 0, 0, canvas.width, canvas.height)
      canvas.toBlob(blob => {
        if (!blob || stopped) return
        sending = true
        void call(`${base}/frame`, { method: 'POST', body: blob, headers: { 'Content-Type': 'image/jpeg' } })
          .catch(() => undefined).finally(() => { sending = false })
      }, 'image/jpeg', 0.85)
    }, 500)
    return () => { stopped = true; window.clearInterval(timer); stream?.getTracks().forEach(track => track.stop()) }
  }, [filming, call])

  const warning = answer?.session && left !== undefined && left <= answer.session.warn_s
  return <main className="terminal" onPointerDown={() => { void touch() }} onKeyDown={() => { void touch() }} onScrollCapture={() => { void touch() }}>
    <div className="terminal-glass">
      <header>
        <strong>{answer?.title ?? '21ID'}{answer?.subtitle && <small className="muted" style={{ display: 'block', fontWeight: 400 }}>{answer.subtitle}</small>}</strong>
        <time>{clock.toLocaleTimeString(locale === 'uz_new' ? 'uz-Latn' : locale, { hour: '2-digit', minute: '2-digit' })}</time>
        {online ? <Wifi size={20} role="img" aria-label={t('Online')} /> : <WifiOff size={20} role="img" aria-label={t('No network')} />}
        {token && !blocked && <button type="button" aria-label={t('Home')} onClick={() => { void view('21id.home') }}><Home size={22} aria-hidden /></button>}
        {answer?.session && <button type="button" aria-label={t('Sign out')} onClick={() => { void signOut() }}><LogOut size={22} aria-hidden /></button>}
      </header>
      <div className="terminal-view">
        {blocked ? <div className="terminal-note"><p>{t('This screen is blocked. Ask an administrator to pair it again.')}</p><Button onClick={() => { setBlocked(false); forget() }}>{t('Pair again')}</Button></div>
          : !token ? <div className="terminal-note"><p>{t('Ask an administrator to enter this code for the screen.')}</p><output>{code || '…'}</output></div>
            : answer ? <DeviceView key={answer.state} card={answer.view} load={load} act={(event, values) => { void view(event, values) }} />
              : <div className="terminal-note"><p role="status">{t('Loading…')}</p></div>}
        {filming && <video ref={video} muted playsInline aria-label={t('Camera')} />}
      </div>
      {answer?.toast && <p className="terminal-toast" role="status" key={answer.state + answer.toast}>{answer.toast}</p>}
      {warning && <div className="terminal-warning" role="alertdialog" aria-label={t('Signing out soon')}>
        <p>{t('Signing out in {seconds} s', { seconds: left })}</p>
        <Button variant="primary" onClick={() => { void touch(true) }}>{t('Stay signed in')}</Button>
        <Button onClick={() => { void signOut() }}>{t('Sign out now')}</Button>
      </div>}
    </div>
  </main>
}
