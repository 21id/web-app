import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, RequestError } from './api'
import type { Save, Student, WebConfig } from './api'
import { SignIn, SignInHandoff } from './auth'
import { AccountNavigation, SectionTabs } from './components/navigation'
import { AdminSearch } from './components/admin-search'
import { Brand, ErrorMessage } from './components/ui'
import { ErrorBoundary } from './components/error-boundary'
import { CardPage } from './pages/card'
import { PublicProfile, PublicProfileManager } from './pages/public-profile'
import { managementRoute } from './management-routes'
import { HardwareDevices } from './pages/hardware'
import { VerifyStudent } from './pages/verify'
import { Profile } from './pages/profile'
import { Onboarding } from './pages/onboarding'
import { SearchPage } from './pages/directory'
import { StudentPage } from './pages/student'
import { openSession, startPath, studentNickname } from './deep-link'
import { I18nProvider, useAccountLocale, useT } from './i18n'
import { ScanPage } from './pages/scan'
import { Settings } from './pages/settings'
import type { SettingsPage } from './pages/settings'
import './brand/tokens.css'
import './brand/fonts.css'
import './style.css'
import './motion.css'
import { Home } from './pages/home'
import { Skeleton } from './components/skeleton'
import { applyTheme, effectiveTheme, savedTheme, themeChanged } from './theme'

const Applications = lazy(() => import('./pages/apps').then(module => ({ default: module.Applications })))
const ConnectedApps = lazy(() => import('./pages/connected-apps').then(module => ({ default: module.ConnectedApps })))
const Management = lazy(() => import('./pages/management').then(module => ({ default: module.Management })))
const MiniApps = lazy(() => import('./mini/apps').then(module => ({ default: module.MiniApps })))

const entry = location.pathname.replace(/\/$/, '') || '/'
const route = startPath(entry, location.search, window.Telegram?.WebApp?.initDataUnsafe?.start_param)
// The hash carries Telegram launch data and must survive the rewrite.
if (route !== entry) history.replaceState(null, '', route + location.hash)
const params = new URLSearchParams(location.search)
const challenge = route === '/signin' ? params.get('challenge') || '' : ''
const requested = params.get('method')
const requestedMethod = requested === 'email' || requested === 'face' || requested === 'telegram' ? requested : undefined

applyTheme(savedTheme())

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function AccountApp() {
  const t = useT()
  const [student, setStudent] = useState<Student>()
  const [config, setConfig] = useState<WebConfig>()
  const [appName, setAppName] = useState('')
  const [choosingMethod, setChoosingMethod] = useState(Boolean(challenge && (requestedMethod || requested === 'passkey' || requested === 'id_card')))
  const [usedMethodHint, setUsedMethodHint] = useState(false)
  const [loginInfoError, setLoginInfoError] = useState('')
  const [starting, setStarting] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [onboarded, setOnboarded] = useState(false)
  const operation = useRef(false)
  // Follows the signed-in account on every change; signing out keeps the last language until another account loads.
  useAccountLocale(student?.language)

  const reload = useCallback(async () => setStudent(await api<Student>('/me')), [])
  const completeLogin = useCallback(async () => {
    await reload()
    setChoosingMethod(false)
  }, [reload])
  const login = useCallback(async (data: { init_data: string } | { telegram: Record<string, unknown> }) => {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    try {
      await api('/login', 'POST', data)
      await completeLogin()
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      operation.current = false
      setBusy(false)
    }
  }, [completeLogin])
  const widgetLogin = useCallback((user: Record<string, unknown>) => login({ telegram: user }), [login])
  const miniAppLogin = useCallback(async () => {
    const data = window.Telegram?.WebApp?.initData
    if (data) await login({ init_data: data })
  }, [login])

  useEffect(() => {
    void api<WebConfig>('/config').then(setConfig).catch(() => setConfig({bot_username:''}))
    if (challenge) void api<{ name: string }>(`/login-info?challenge=${encodeURIComponent(challenge)}`).then(result => setAppName(result.name)).catch(error => setLoginInfoError(errorMessage(error)))
  }, [])

  // Mini App sign-in is only offered automatically outside the app sign-in handoff page; the server verifies initData either way.
  const resumeMiniApp = useCallback(async () => {
    if (route !== '/signin' || !params.get('challenge')) await miniAppLogin()
  }, [miniAppLogin])

  useEffect(() => {
    const telegram = window.Telegram?.WebApp
    if (telegram?.initData) {
      telegram.ready()
      telegram.expand()
    }
    const light = matchMedia('(prefers-color-scheme: light)')
    const paint = () => {
      if (!telegram?.initData) return
      const color = effectiveTheme() === 'light' ? '#f5f6f5' : '#161616'
      telegram.setHeaderColor?.(color)
      telegram.setBackgroundColor?.(color)
    }
    paint()
    light.addEventListener('change', paint)
    window.addEventListener(themeChanged, paint)
    void openSession(reload, resumeMiniApp).catch((error: unknown) => setError(errorMessage(error))).finally(() => setStarting(false))
    return () => {
      light.removeEventListener('change', paint)
      window.removeEventListener(themeChanged, paint)
    }
  }, [resumeMiniApp, reload])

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

  if (starting || !config || (challenge && !appName && !loginInfoError)) return challenge || route === '/signin'
    ? <main className="standalone"><div className="standalone-card"><Brand /><p role="status">{t('Loading your account…')}</p></div></main>
    : <div className="shell"><div className="sidebar"><span className="home-link"><Brand /></span></div>
      <main className="main-content"><Skeleton shape="panels" count={3} label={t('Loading your account…')} /></main></div>
  if (loginInfoError) return <main className="standalone"><div className="standalone-card"><Brand /><h1>{t('Sign-in request unavailable')}</h1><ErrorMessage>{t(loginInfoError)}</ErrorMessage><a className="button" href="/">{t('Open 21ID')}</a></div></main>
  if (!student || choosingMethod) return <SignIn signIn={widgetLogin} complete={completeLogin} error={t(error)}
    waiting={busy} retry={() => { void miniAppLogin() }} scan={route === '/scan'} appName={appName}
    hardware={config?.hardware} cards={config?.hardware_cards} initialMethod={usedMethodHint ? undefined : requestedMethod} faceAvailable={config?.face_available} telegramAvailable={Boolean(config.telegram_bot_id)} />
  if (challenge) return <SignInHandoff student={student} challenge={challenge} appName={appName} chooseAccount={params.get('switch') === '1' && !usedMethodHint} switchAccount={() => {
    setUsedMethodHint(true)
    setChoosingMethod(true)
  }} />

  const onboarding = !onboarded && (route === '/onboarding' || (route === '/' && !student.card))
  const finishOnboarding = () => {
    setOnboarded(true)
    if (route === '/onboarding') location.assign('/')
  }
  const nickname = studentNickname(route)
  const management = managementRoute(route, params, student.global_admin)
  const active = route.startsWith('/apps/') ? '/apps' : route
  const miniRoute = route === '/mini' || route.startsWith('/mini/')
  // The bot links to /security, which is the history section of the devices page.
  const settingsPage: SettingsPage | '' = route === '/accounts' ? 'accounts' : route === '/devices' || route === '/security' ? 'devices' : ''
  return <div className="shell">
    <a className="skip-link" href="#main">{t('Skip to content')}</a>
    <AccountNavigation path={route} student={student} />
    {student.global_admin && <AdminSearch key={student.id} account={student.id} />}
    <main id="main" className="main-content">
      <ErrorMessage>{t(error)}</ErrorMessage>
      <SectionTabs path={route} />
      <ErrorBoundary><Suspense fallback={<Skeleton label={t('Loading…')} />}>
        {management ? <Management key={student.id} student={student} route={management}/>
          : onboarding ? <Onboarding key={student.id} student={student} save={save} reload={reload} busy={busy} error={t(error)} done={finishOnboarding} />
          : nickname ? <StudentPage key={`${student.id}-${nickname}`} account={student.id} nickname={nickname} />
          : route === '/search' || route === '/directory' || route === '/peers' || route === '/communities' ? <SearchPage key={student.id} account={student.id} communities={route === '/communities'} />
          : route === '/public-profile' ? <PublicProfileManager key={student.id} student={student}/>
          : route === '/card' || route === '/physical' ? <CardPage student={student} reload={reload} />
          : route === '/scan' ? <ScanPage hardware={config?.hardware} key={student.id} account={student.id} nickname={student.nickname} />
          : route === '/access' ? <ConnectedApps key={student.id} account={student.id} />
          : miniRoute ? <MiniApps key={student.id} account={student.id} student={student} path={route} />
          : settingsPage ? <Settings key={`${settingsPage}-${student.id}`} page={settingsPage} student={student} save={save} signIn={widgetLogin} busy={busy} error={t(error)}>
            {config?.hardware && <HardwareDevices key={student.id} account={student.id}/>}
          </Settings>
          : active === '/apps' ? <Applications apps={student.apps} account={student.id} path={route} save={save} busy={busy} error={t(error)} />
          : route === '/' ? <Home key={student.id} student={student} faceAvailable={config?.face_available} />
          : <Profile key={student.id} student={student} save={save} reload={reload} hardware={config?.hardware} facePractice={config?.face_practice} faceAvailable={config?.face_available} busy={busy} error={t(error)} />}
      </Suspense></ErrorBoundary>
    </main>
  </div>
}

const publicId = /^\/@([a-z]{1,8})$/i.exec(route)?.[1] || /^\/p\/([a-f0-9]{24})$/i.exec(route)?.[1]
const mount = document.getElementById('root')
const page = route.startsWith('/p/') || route.startsWith('/@') ? <PublicProfile id={publicId ?? ''} /> : route === '/verify' ? <VerifyStudent /> : <AccountApp />
if (mount) createRoot(mount).render(<I18nProvider><ErrorBoundary>{page}</ErrorBoundary></I18nProvider>)
