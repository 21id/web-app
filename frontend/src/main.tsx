import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, RequestError, sessionEnded } from './api'
import type { Save, Student, WebConfig } from './api'
import { hostedSignIn, JoinPage, SignIn, SignInHandoff, SignInPage, signInMethods } from './auth'
import { arrivedAt, clearPage, leaveSignedOut, pendingPage, rememberPage, signedInAs, signedInPath, startSignIn } from './signin-return'
import { AccountNavigation } from './components/navigation'
import { ConfirmIdentity } from './components/confirm-identity'
import { SessionEnded, SignedIn } from './components/session-ended'
import { AdminSearch } from './components/admin-search'
import { Brand, ErrorMessage } from './components/ui'
import { ErrorBoundary } from './components/error-boundary'
import { CardPage } from './pages/card'
import { SeriesLanding } from './pages/card-landing'
import { PublicProfile } from './pages/public-profile'
import { visitorApp } from './mini/api'
import type { MiniApp } from './mini/api'
import { miniSlug } from './mini/protocol'
import { managementRoute } from './management-routes'
import { VerifyStudent } from './pages/verify'
import { ProfilePage, PublicProfilePage } from './pages/profile'
import { Onboarding } from './pages/onboarding'
import { SearchPage } from './pages/directory'
import { StudentPage } from './pages/student'
import { openSession, startPath, studentNickname } from './deep-link'
import { I18nProvider, useAccountLocale, useT } from './i18n'
import { ScanPage } from './pages/scan'
import { AccountSettings, PreferencesSettings, SettingsLayout } from './pages/settings'
import { SecuritySettings } from './pages/security'
import { DeletionScreen } from './pages/deletion-screen'
import type { Deletion } from './api-deletion'
import { NotFound } from './pages/not-found'
import { settingsHref, settingsRoute } from './settings-routes'
import './brand/tokens.css'
import './brand/fonts.css'
import './style.css'
import './motion.css'
import { Home } from './pages/home'
import { Skeleton } from './components/skeleton'
import { applyTheme, effectiveTheme, savedTheme, themeChanged } from './theme'

const Applications = lazy(() => import('./pages/apps').then(module => ({ default: module.Applications })))
const PrivacySettings = lazy(() => import('./pages/privacy-settings').then(module => ({ default: module.PrivacySettings })))
const Management = lazy(() => import('./pages/management').then(module => ({ default: module.Management })))
const WidgetMarket = lazy(() => import('./widgets/market').then(module => ({ default: module.WidgetMarket })))
const VisitorApp = lazy(() => import('./mini/visitor').then(module => ({ default: module.VisitorApp })))
const TerminalScreen = lazy(() => import('./pages/terminal').then(module => ({ default: module.TerminalScreen })))
const TerminalLogin = lazy(() => import('./pages/terminal-login').then(module => ({ default: module.TerminalLogin })))
const ScreenVisitor = lazy(() => import('./pages/terminal-login').then(module => ({ default: module.ScreenVisitor })))
const MiniApps = lazy(() => import('./mini/apps').then(module => ({ default: module.MiniApps })))

// Before any rewrite: the address a saved page is compared with.
const openedAt = location.pathname + location.search + location.hash
const entry = location.pathname.replace(/\/$/, '') || '/'
const started = startPath(entry, location.search, window.Telegram?.WebApp?.initDataUnsafe?.start_param)
const settings = settingsRoute(started, location.search)
const route = settings?.redirect ?? started
// The hash carries Telegram launch data and must survive the rewrite.
if (route !== entry) history.replaceState(null, '', route + (location.hash || settings?.hash || ''))
const params = new URLSearchParams(location.search)
const challenge = route === '/signin' ? params.get('challenge') || '' : ''
const requested = params.get('method')
const requestedMethod = challenge ? signInMethods.find(method => method === requested) : undefined
// The hosted pages could not sign the student in: offer to start again instead of looping.
// Adding an account through hosted sign-in failed: the accounts page says why, and the address forgets it.
const accountSignIn = route === '/settings/accounts' ? params.get('signin') : null
if (accountSignIn) {
  history.replaceState(null, '', route)
  clearPage()
}
const signInFailed = !accountSignIn && params.get('signin') === 'failed'

applyTheme(savedTheme())

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.'
}

function AccountApp() {
  const t = useT()
  const [student, setStudent] = useState<Student>()
  const [config, setConfig] = useState<WebConfig>()
  const [app, setApp] = useState<{ name: string; first_party?: boolean }>()
  const [choosingMethod, setChoosingMethod] = useState(Boolean(requestedMethod))
  const [loginInfoError, setLoginInfoError] = useState('')
  const [signedInHere, setSignedInHere] = useState(false)
  const [starting, setStarting] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(signInFailed ? 'Sign-in failed. Try again.' : '')
  // The account that finished the welcome steps here, so a failed request cannot keep them open.
  const [welcomed, setWelcomed] = useState('')
  const [expired, setExpired] = useState(false)
  const operation = useRef(false)
  // Follows the signed-in account on every change; signing out keeps the last language until another account loads.
  useAccountLocale(student?.language)

  const reload = useCallback(async () => setStudent(await api<Student>('/me')), [])
  const completeLogin = useCallback(async () => {
    await reload()
    setSignedInHere(true)
    setChoosingMethod(false)
  }, [reload])
  const login = useCallback(async (data: { init_data: string }) => {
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
  const miniAppLogin = useCallback(async () => {
    const data = window.Telegram?.WebApp?.initData
    if (data) await login({ init_data: data })
  }, [login])

  useEffect(() => {
    void api<WebConfig>('/config').then(setConfig).catch(() => setConfig({bot_username:''}))
    if (challenge) void api<{ name: string; first_party?: boolean }>(`/login-info?challenge=${encodeURIComponent(challenge)}`).then(setApp).catch(error => setLoginInfoError(errorMessage(error)))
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

  // A session that ends under an open page: offer to sign in again without losing the page.
  const account = student?.id
  // A requested deletion is the first thing shown after signing in.
  const [asked, setAsked] = useState<{ account: string; deletion?: Deletion }>()
  const [kept, setKept] = useState('')
  useEffect(() => {
    if (!account) return
    void api<Deletion>('/me/deletion', 'GET', undefined, account)
      .then(deletion => setAsked({ account, deletion }), () => setAsked({ account }))
  }, [account])
  const deletion = asked?.account === account ? asked?.deletion : undefined
  const deletionChanged = useCallback((value: Deletion) => {
    if (!account) return
    setKept('')
    if (value.state === 'running') clearPage()
    setAsked({ account, deletion: value })
  }, [account])
  useEffect(() => {
    if (!account) return
    const ended = () => setExpired(true)
    window.addEventListener(sessionEnded, ended)
    return () => window.removeEventListener(sessionEnded, ended)
  }, [account])
  const resumed = useCallback((value: Student) => {
    setStudent(value)
    setExpired(false)
  }, [])

  const save: Save = async (path, method, body) => {
    if (operation.current) return false
    operation.current = true
    setBusy(true)
    setError('')
    try {
      const result = await api<{ signed_out?: boolean } | null>(path, method, body, student?.id)
      if (result?.signed_out) {
        leaveSignedOut()
        return true
      }
    } catch (error) {
      // An ended session has its own dialog.
      if (!(error instanceof RequestError && error.status === 401)) setError(errorMessage(error))
      operation.current = false
      setBusy(false)
      return false
    }
    try {
      await reload()
    } catch (error) {
      // The change itself ended this session, for example removing the Face ID it was opened with.
      if (error instanceof RequestError && error.status === 401) setStudent(undefined)
      else setError(errorMessage(error))
    } finally {
      operation.current = false
      setBusy(false)
    }
    return true
  }

  async function signOut() {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    try {
      await api('/logout', 'POST')
      leaveSignedOut()
    } catch (error) {
      setError(errorMessage(error))
      operation.current = false
      setBusy(false)
    }
  }

  const miniApp = Boolean(window.Telegram?.WebApp?.initData)
  const appReady = !starting && (!challenge || Boolean(app))
  // Where to go without a click: the hosted sign-in, or back to the page that needed it.
  // The shared link of a card series is readable without signing in.
  const sharedSeries = route === '/physical' && params.has('series')
  const nobody = appReady && !student && route !== '/join' && !sharedSeries && !challenge && !miniApp && !signInFailed && !error
  // Some apps open without sign-in; the address of any other leads to the sign-in page.
  const visited = miniSlug(route)
  const [visiting, setVisiting] = useState<MiniApp | 'asking' | 'none'>(visited ? 'asking' : 'none')
  useEffect(() => {
    if (nobody && visited) void visitorApp(visited).then(setVisiting, () => setVisiting('none'))
  }, [nobody, visited])
  // The QR of a screen, opened by somebody who may be a guest without an account.
  const atScreen = nobody && route === '/terminal-login'
  const signedOut = nobody && visiting === 'none' && !atScreen
  const methodList = appReady && challenge && !student && !requestedMethod
  const ownSignIn = appReady && app?.first_party && student && !choosingMethod
  const ready = Boolean(student) && !challenge
  useEffect(() => {
    if (signedOut) {
      rememberPage()
      location.replace(startSignIn)
    } else if (methodList) location.replace(hostedSignIn(challenge))
    else if (ownSignIn && account) location.replace(pendingPage(account) ?? '/')
    else if (ready && account) {
      signedInAs(account)
      arrivedAt(openedAt)
      // A failed attempt to add an account stays here with its message.
      if (route === '/join') return location.replace('/')
      const wanted = route === '/' && !signInFailed ? pendingPage(account) : undefined
      if (wanted) location.replace(wanted)
    }
  }, [signedOut, methodList, ownSignIn, ready, account])

  // First sign-in only, on whatever page was asked for. A QR approval in progress comes first.
  const welcome = ready && Boolean(student?.onboarding) && welcomed !== account && route !== '/scan'
  // The bot still opens this address; a student who is past the steps gets the profile.
  const welcomeOver = ready && !student?.onboarding && welcomed !== account && route === '/onboarding'
  // Staff have no student card and no public page.
  const studentsOnly = ready && Boolean(student?.account_type) && (route === '/card' || route === '/physical' || settings?.page === 'public-profile')
  const toProfile = welcomeOver || (studentsOnly && !welcome)
  useEffect(() => { if (toProfile) location.replace(settingsHref('profile')) }, [toProfile])

  if (route === '/join' && !student && !starting && config && !miniApp) return <JoinPage complete={completeLogin} />
  if (nobody && typeof visiting === 'object') return <Suspense fallback={<Skeleton label={t('Loading…')} />}><VisitorApp app={visiting} /></Suspense>
  if (atScreen) return <Suspense fallback={<Skeleton label={t('Loading…')} />}><ScreenVisitor /></Suspense>
  if (nobody || methodList || ownSignIn || starting || !config || (challenge && !app && !loginInfoError)) return challenge || route === '/signin' || signedOut
    ? <main className="standalone"><div className="standalone-card"><Brand /><p role="status">{t('Loading your account…')}</p></div></main>
    : <div className="shell"><div className="sidebar"><span className="home-link"><Brand /></span></div>
      <main className="main-content"><Skeleton shape="panels" count={3} label={t('Loading your account…')} /></main></div>
  if (loginInfoError) return <main className="standalone"><div className="standalone-card"><Brand /><h1>{t('Sign-in request unavailable')}</h1><ErrorMessage>{t(loginInfoError)}</ErrorMessage><a className="button" href="/">{t('Open 21ID')}</a></div></main>
  if (choosingMethod && requestedMethod && app) return <SignIn method={requestedMethod} challenge={challenge} appName={app.name}
    complete={completeLogin} error={t(error)}
    hardware={config.hardware} cards={config.hardware_cards} faceAvailable={config.face_available} />
  // Reached without a session only when the Mini App sign-in failed or the hosted pages could not finish.
  if (!student && sharedSeries && !miniApp && !signInFailed) return <SeriesLanding search={location.search} />
  if (!student) return <SignInPage>
    <h1>{t('Sign in with 21ID')}</h1>
    <ErrorMessage>{error}</ErrorMessage>
    {miniApp ? <p>{t('Close 21ID and open it again in Telegram.')}</p> : <a className="button primary" href={startSignIn}>{t('Sign in with 21ID')}</a>}
  </SignInPage>
  if (asked?.account !== student.id) return <main className="standalone"><div className="standalone-card"><Brand /><p role="status">{t('Loading your account…')}</p></div></main>
  // A running deletion covers every page; a scheduled one leaves Apps and privacy open for its connected apps.
  if (deletion && (deletion.state === 'running' || (deletion.state === 'scheduled' && kept !== student.id && route !== settingsHref('apps')))) return <>
    <ConfirmIdentity key={student.id} student={student} />
    <DeletionScreen account={student.id} deletion={deletion} cancelled={() => deletionChanged({ ...deletion, state: 'none', requested_at: null, scheduled_for: null })}
      keepGoing={challenge ? undefined : () => setKept(student.id)} signOut={deletion.state === 'running' ? () => { leaveSignedOut() } : miniApp ? undefined : () => { void signOut() }} />
  </>
  if (challenge) return <SignInHandoff student={student} challenge={challenge} appName={app?.name ?? ''} chosen={signedInHere}
    switchAccount={() => location.assign(hostedSignIn(challenge))} />

  const finishWelcome = async () => {
    setWelcomed(student.id)
    // Not recorded means the steps come back on the next visit; they never block this one.
    await api('/onboarding/finish', 'POST', undefined, student.id).catch(() => undefined)
    if (route === '/onboarding') location.replace('/')
  }
  if (welcome) return <>
    <ConfirmIdentity key={student.id} student={student} />
    {expired && <SessionEnded account={student.id} resumed={resumed} close={() => setExpired(false)} />}
    <ErrorBoundary><Onboarding key={student.id} student={student} save={save} reload={reload} busy={busy} error={t(error)} hardware={config.hardware} faceAvailable={config.face_available} done={() => { void finishWelcome() }} /></ErrorBoundary>
  </>
  const nickname = studentNickname(route)
  const management = managementRoute(route, params, student.global_admin)
  const active = route.startsWith('/apps/') ? '/apps' : route
  const miniRoute = route === '/mini' || route.startsWith('/mini/')
  const leave = miniApp ? undefined : () => { void signOut() }
  return <div className="shell">
    <a className="skip-link" href="#main">{t('Skip to content')}</a>
    <AccountNavigation path={route} student={student} signOut={leave} />
    <ConfirmIdentity key={student.id} student={student} />
    {expired && <SessionEnded account={student.id} resumed={resumed} close={() => setExpired(false)} />}
    {student.global_admin && <AdminSearch key={`search-${student.id}`} account={student.id} />}
    <main id="main" className="main-content">
      <ErrorMessage>{t(error)}</ErrorMessage>
      <ErrorBoundary><Suspense fallback={<Skeleton label={t('Loading…')} />}>
        {studentsOnly ? <Skeleton label={t('Loading…')} /> : management ? <Management key={student.id} student={student} route={management}/>
          : nickname ? <StudentPage key={`${student.id}-${nickname}`} account={student.id} nickname={nickname} />
          : route === '/search' || route === '/directory' || route === '/peers' || route === '/communities' ? <SearchPage key={student.id} account={student.id} communities={route === '/communities'} />
          : settings?.page === 'profile' ? <ProfilePage key={student.id} student={student} save={save} reload={reload} busy={busy} error={error} faceAvailable={config?.face_available} hardware={config?.hardware} />
          : settings?.page === 'public-profile' ? <PublicProfilePage key={student.id} student={student} />
          : settings ? <SettingsLayout page={settings.page} signOut={leave} busy={busy}>
            {settings.page === 'preferences' ? <PreferencesSettings student={student} save={save} busy={busy} error={error} />
              : settings.page === 'security' ? <SecuritySettings key={student.id} student={student} save={save} reload={reload} hardware={config?.hardware} facePractice={config?.face_practice} faceAvailable={config?.face_available} busy={busy} error={error} />
              : settings.page === 'accounts' ? <AccountSettings key={student.id} student={student} save={save} busy={busy} error={error} signInCode={accountSignIn} />
              : <PrivacySettings key={student.id} account={student.id} deletion={deletion} changed={deletionChanged} />}
          </SettingsLayout>
          : route === '/card' || route === '/physical' ? <CardPage student={student} reload={reload} />
          : route === '/terminal-login' ? <TerminalLogin key={student.id} account={student.id} />
          : route === '/scan' ? <ScanPage hardware={config?.hardware} key={student.id} account={student.id} nickname={student.nickname} photo={student.photo_url} publicUrl={student.public_profile.url} />
          : miniRoute ? <MiniApps key={student.id} account={student.id} student={student} path={route} />
          : active === '/apps' ? <Applications apps={student.apps} account={student.id} path={route} save={save} busy={busy} error={t(error)} />
          : route === '/widgets' ? <WidgetMarket key={student.id} account={student.id} student={student} />
          : route === '/' ? <Home key={student.id} student={student} faceAvailable={config?.face_available} />
          : <NotFound />}
      </Suspense></ErrorBoundary>
    </main>
  </div>
}

const publicId = /^\/@([a-z]{1,8})$/i.exec(route)?.[1] || /^\/p\/([a-f0-9]{24})$/i.exec(route)?.[1]
const mount = document.getElementById('root')
const page = route.startsWith('/p/') || route.startsWith('/@') ? <PublicProfile id={publicId ?? ''} /> : route === '/verify' ? <VerifyStudent /> : route === '/terminal' ? <Suspense fallback={null}><TerminalScreen /></Suspense> : route === signedInPath ? <SignedIn /> : <AccountApp />
if (mount) createRoot(mount).render(<I18nProvider><ErrorBoundary>{page}</ErrorBoundary></I18nProvider>)
