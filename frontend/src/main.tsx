import { useCallback, useEffect, useRef, useState } from 'react'
import { AppWindow, CreditCard, KeyRound, Laptop, Link2, UserRound } from 'lucide-react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/manrope'
import { api, RequestError } from './api'
import type { Save, Student } from './api'
import { SignIn } from './auth'
import { Avatar, Brand, ErrorMessage } from './components/ui'
import { Applications } from './pages/apps'
import { CardPage, PublicProfile } from './pages/card'
import { Profile } from './pages/profile'
import { Settings } from './pages/settings'
import type { SettingsPage } from './pages/settings'
import './style.css'

const route = location.pathname.replace(/\/$/, '') || '/'
const nav = [
  { href: '/', text: 'Profile', icon: UserRound },
  { href: '/card', text: 'Student card', icon: CreditCard },
  { href: '/accounts', text: 'Accounts', icon: Link2 },
  { href: '/devices', text: 'Devices', icon: Laptop },
  { href: '/access', text: 'Connected apps', icon: KeyRound },
  { href: '/apps', text: 'Student apps', icon: AppWindow },
]

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function AccountApp() {
  const [student, setStudent] = useState<Student>()
  const [starting, setStarting] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const operation = useRef(false)

  const reload = useCallback(async () => setStudent(await api<Student>('/me')), [])
  const login = useCallback(async (data: { init_data: string } | { telegram: Record<string, unknown> }) => {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    try {
      await api('/login', 'POST', data)
      await reload()
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      operation.current = false
      setBusy(false)
    }
  }, [reload])
  const widgetLogin = useCallback((user: Record<string, unknown>) => login({ telegram: user }), [login])
  const miniAppLogin = useCallback(async () => {
    const data = window.Telegram?.WebApp?.initData
    if (data) await login({ init_data: data })
  }, [login])

  useEffect(() => {
    const telegram = window.Telegram?.WebApp
    if (telegram?.initData) {
      telegram.ready()
      telegram.expand()
      telegram.setHeaderColor?.('#161616')
      telegram.setBackgroundColor?.('#161616')
    }
    void reload().catch(async (error: unknown) => {
      if (error instanceof RequestError && error.status === 401) await miniAppLogin()
      else setError(errorMessage(error))
    }).finally(() => setStarting(false))
  }, [miniAppLogin, reload])

  const save: Save = async (path, method, body) => {
    if (operation.current) return false
    operation.current = true
    setBusy(true)
    setError('')
    try {
      await api(path, method, body, student?.id)
      await reload()
      return true
    } catch (error) {
      if (error instanceof RequestError && error.status === 401) setStudent(undefined)
      else setError(errorMessage(error))
      return false
    } finally {
      operation.current = false
      setBusy(false)
    }
  }

  if (starting) return <main className="standalone"><div className="standalone-card"><Brand /><p role="status">Loading your account…</p></div></main>
  if (!student) return <SignIn signIn={widgetLogin} error={error} waiting={busy} retry={() => { void miniAppLogin() }} />

  const active = route.startsWith('/apps/') ? '/apps' : route
  const settingsPage = route === '/accounts' || route === '/devices' || route === '/access' ? route as `/${SettingsPage}` : ''
  return <div className="shell">
    <a className="skip-link" href="#main">Skip to content</a>
    <aside className="sidebar"><a href="/" className="home-link"><Brand /><span>Student account</span></a>
      <nav aria-label="Student account">{nav.map(({ href, text, icon: Icon }) => <a key={href} href={href} aria-current={href === active ? 'page' : undefined}><Icon size={19} aria-hidden />{text}</a>)}</nav>
      <div className="sidebar-account"><Avatar url={student.photo_url} nickname={student.nickname} /><div><strong>{student.nickname}</strong><span>{student.campus}</span></div></div>
    </aside>
    <main id="main" className="main-content">
      <ErrorMessage>{error}</ErrorMessage>
      {route === '/card' ? <CardPage student={student} save={save} busy={busy} />
        : settingsPage ? <Settings key={`${settingsPage}-${student.id}`} page={settingsPage.slice(1) as SettingsPage} student={student} save={save} signIn={widgetLogin} busy={busy} error={error} />
          : active === '/apps' ? <Applications apps={student.apps} path={route} save={save} busy={busy} error={error} />
            : <Profile key={student.id} student={student} save={save} busy={busy} error={error} />}
    </main>
  </div>
}

const publicId = /^\/p\/([a-f0-9]{24})$/i.exec(route)?.[1]
const mount = document.getElementById('root')
if (mount) createRoot(mount).render(route.startsWith('/p/') ? <PublicProfile id={publicId ?? ''} /> : <AccountApp />)
