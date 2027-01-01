import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { AppWindow, ArrowLeft, BookOpen, Code2, Copy, KeyRound, ListChecks, Pencil, Plus, Send } from 'lucide-react'
import { api, nicknamePattern } from '../api'
import type { Application, Save } from '../api'
import type { DeveloperApp } from '../api-platform'
import { integrationSnippet } from '../applications'
import { Button, Empty, ErrorMessage, Heading, Panel, Row, Switch } from '../components/ui'
import { ReviewState } from '../components/review-state'
import { ImageUpload } from '../components/image-upload'
import { AppNotificationSettings } from './app-notification-settings'
import { appHref, appsRoute } from './apps-route'
import { AppStatistics } from '../components/app-statistics'
import { AppActions } from './developer-actions'
import { ApplicationForm } from './developer-form'
import { ApiKeys, ClientSecrets } from './developer-keys'
import { MiniOwner } from '../mini/owner'
import { CopyButton, formatDate } from './developer-ui'
import { NotFound } from './not-found'
import { useT } from '../i18n'
import '../table.css'
import './settings.css'
import signInButton from '../assets/button-1.svg'
import signInButtonShort from '../assets/button-2.svg'

const statusNames: Record<string, string> = { pending: 'Pending review', approving: 'Approving', editing: 'Saving changes', approved: 'Approved', rejected: 'Rejected', suspended: 'Suspended' }
const miniNames: Record<string, string> = { draft: 'Draft', pending: 'Pending review', approved: 'Approved', rejected: 'Rejected' }
const inactive = (app: DeveloperApp) => app.status === 'rejected' || app.status === 'suspended'

function Status({ status }: { status?: string }) {
  const t = useT()
  return <span className={`chip ${status === 'approved' ? 'verified' : status === 'rejected' || status === 'suspended' ? 'danger-chip' : ''}`}>{status ? (statusNames[status] ? t(statusNames[status]) : status) : t('Registered')}</span>
}

function StatusNotice({ app }: { app: DeveloperApp }) {
  const t = useT()
  if (!inactive(app)) return <ReviewState status={app.status} submitted={app.submitted_at} reviewed={app.reviewed_at} />
  const reason = app.review_reason || t('No reason given.')
  return <div className="notice" role="status">
    <strong>{app.status === 'rejected' ? t('This app was rejected: {reason}', { reason }) : t('This app is suspended: {reason}', { reason })}</strong>
    <p>{app.status === 'rejected' ? t('Fix the problem and send a new request.') : t('Students cannot sign in with it until an administrator restores it.')}</p>
    {app.reviewed_at && <p>{t('Decided {date}.', { date: formatDate(app.reviewed_at) })}</p>}
  </div>
}

function Integration({ app }: { app: DeveloperApp }) {
  const t = useT()
  const code = integrationSnippet(app)
  return <Panel title={t('21ID sign-in button')} action={<CopyButton value={code} />}>
    <p className="sign-in-preview">
      <img src={signInButton} width={264} height={48} alt="Sign in with 21ID" />
      <img src={signInButtonShort} width={220} height={48} alt='Sign in with 21ID, data-variant="2"' />
    </p>
    <p className="muted">{t('Place this snippet on both the page that starts sign-in and the page at your callback URL.')}</p><pre tabIndex={0}>{code}</pre>
  </Panel>
}

function AppIcon({ url }: { url?: string }) {
  return <span className="tile-icon app-icon">{url ? <img alt="" src={url} /> : <AppWindow size={21} aria-hidden />}</span>
}

const testerNames: Record<string, string> = { pending: 'Invited', accepted: 'Joined', declined: 'Declined', expired: 'Expired' }

function Sandbox({ app, account, save, busy, error }: { app: DeveloperApp; account: string; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const [token, setToken] = useState<{ token: string; expires_at: string }>()
  const [creating, setCreating] = useState(false)
  const [tokenError, setTokenError] = useState('')
  const [copied, setCopied] = useState(false)
  const [inviting, setInviting] = useState(false)
  const [feedback, setFeedback] = useState('')

  const generate = useCallback(async () => {
    setCreating(true)
    setToken(undefined)
    setCopied(false)
    setTokenError('')
    try {
      setToken(await api(`/apps/${encodeURIComponent(app.id)}/test-token`, 'POST', {}, account))
    } catch (error) {
      setTokenError(error instanceof Error ? error.message : t('Could not generate the test token.'))
    } finally {
      setCreating(false)
    }
  }, [account, app.id, t])

  useEffect(() => {
    if (location.hash !== '#created') return
    history.replaceState(null, '', location.pathname + location.search)
    queueMicrotask(() => { void generate() })
  }, [generate])

  async function invite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setInviting(true)
    setFeedback('')
    const form = event.currentTarget
    const nickname = String(new FormData(form).get('nickname')).trim()
    if (await save(`/apps/${encodeURIComponent(app.id)}/testers`, 'POST', { nickname })) {
      form.reset()
      setFeedback(t('Invitation sent to {nickname}.', { nickname }))
    }
    setInviting(false)
  }

  return <>
    <Panel title={t('Sandbox testing')}>
      <div className="sandbox-tools">
        <dl className="facts"><div><dt>{t('Sandbox client ID')}</dt><dd>{app.test_client_id}</dd></div></dl>
        <a className="button secondary" href="https://docs.21id.uz" target="_blank" rel="noopener noreferrer"><BookOpen size={16} aria-hidden />{t('Open the developer docs')}</a>
        <p className="muted">{t('Mint a test token to call')} <code>POST /api/test/userinfo</code> {t('with an Authorization bearer header. The endpoint returns sandbox profile data.')}</p>
        <Button icon={KeyRound} disabled={creating} onClick={() => { void generate() }}>{creating ? t('Generating…') : token ? t('Replace test token') : t('Generate test token')}</Button>
        <ErrorMessage>{tokenError}</ErrorMessage>
        {token && <div className="test-token">
          <p className="muted">{t('Copy this token now. It expires at {time}.', { time: new Date(token.expires_at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) })}</p>
          <pre tabIndex={0}>{token.token}</pre>
          <Button icon={Copy} onClick={async () => {
            try {
              await navigator.clipboard.writeText(token.token)
              setCopied(true)
            } catch {
              setTokenError(t('Select the token to copy it manually.'))
            }
          }}>{copied ? t('Copied') : t('Copy token')}</Button>
        </div>}
        {app.redirect_uri && <details><summary>{t('Sandbox sign-in snippet')}</summary><pre tabIndex={0}>{integrationSnippet({ ...app, client_id: app.test_client_id ?? '' })}</pre></details>}
      </div>
    </Panel>
    <Panel title={t('Testers')}>
      <p className="muted">{t('Invited students can sign in to the sandbox client and try your actions.')}</p>
      <form className="form invite-tester" onSubmit={invite}>
        <label>{t('School 21 nickname')}<input name="nickname" required pattern={nicknamePattern} maxLength={8} autoCapitalize="none" spellCheck={false} /></label>
        <Button type="submit" icon={Send} disabled={inviting || busy}>{inviting ? t('Inviting…') : t('Invite tester')}</Button>
      </form>
      <p className="muted" role="status">{feedback}</p>
      {inviting && <ErrorMessage>{t(error)}</ErrorMessage>}
      {!app.testers?.length ? <p className="muted">{t('No testers yet.')}</p> : <ul className="item-list">{app.testers.map(tester => <li className="list-row" key={tester.nickname}>
        <strong className="row-copy">{tester.nickname}</strong><span className="chip">{t(testerNames[tester.status] ?? tester.status)}</span>
      </li>)}</ul>}
    </Panel>
  </>
}

function IconUpload({ app, save, busy }: { app: Application; save: Save; busy: boolean }) {
  const t = useT()
  const [revision, setRevision] = useState(0)
  return <div className="app-icon-upload">
    <AppIcon url={app.icon_url && (revision ? `${app.icon_url}?v=${revision}` : app.icon_url)} />
    <ImageUpload label={app.icon_url ? t('Replace icon') : t('Upload icon')} busy={busy} upload={form => {
      void save(`/apps/${encodeURIComponent(app.id)}/icon`, 'POST', form).then(saved => { if (saved) setRevision(Date.now()) })
    }} />
  </div>
}

type Overview = Pick<Application,'name'|'domain'|'description'|'icon_url'> & {accounts:{id:string;nickname:string}[]}

function PublishedApp({id: requested,account,save,busy,error}:{id:string;account:string;save:Save;busy:boolean;error:string}) {
  const t = useT()
  const [info,setInfo]=useState<Overview|null>()
  useEffect(()=>{
    const id=/^[a-f0-9-]{36}$/i.test(requested) ? requested : undefined
    let active=true
    async function load(){
      try {
        if (!id) throw new Error('Unknown application')
        const data=await api<Overview>('/apps/'+id+'/overview','GET',undefined,account)
        if(active) setInfo(data)
      } catch {
        if(!active)return
        // Legacy loopback demo exposes only the public client and icon.
        const demo=location.origin==='http://127.0.0.1:8765' && id==='00000000-0000-4000-8000-000000000021'
        setInfo(demo?{name:'Campus Atlas',description:'Local 21ID sign-in demonstration',icon_url:'/api/icons/'+id,domain:'127.0.0.1',accounts:[]}:null)
      }
    }
    void load()
    return ()=>{active=false}
  },[requested,account])
  if(info===undefined)return <p role="status">{t('Loading application…')}</p>
  return <><Heading title={info?.name || t('Application unavailable')} subtitle={info?.description}/>
    <Panel><div className="stack">
      {info&&<><AppIcon url={info.icon_url}/><strong>{info.domain}</strong></>}
      <p className="muted">{t('To manage this app, switch to its owner or an assigned manager account.')}</p>
      {info?.accounts.map(a=><Button key={a.id} disabled={busy} onClick={()=>void save('/accounts/'+a.id+'/main','POST',{})}>{t('Switch to {nickname}', { nickname: a.nickname })}</Button>)}
      <a className="button secondary" href="/settings/accounts">{t('Change account')}</a>
      <ErrorMessage>{error}</ErrorMessage>
    </div></Panel></>
}

interface ManageProps { account: string; save: Save; busy: boolean; error: string }

export function Applications({ apps, path, search = globalThis.location?.search ?? '', ...props }: ManageProps & { apps: DeveloperApp[]; path: string; search?: string }) {
  const t = useT()
  const route = appsRoute(path, search)
  const redirect = route?.page === 'app' ? route.redirect : undefined
  useEffect(() => { if (redirect) history.replaceState(history.state, '', redirect) }, [redirect])
  if (!route) return <NotFound />
  if (route.page === 'list') return <AppList apps={apps} />

  const back = <a className="back-link" href="/apps"><ArrowLeft size={17} aria-hidden />{t('Developer console')}</a>
  const app = 'id' in route ? apps.find(item => item.id === route.id) : undefined
  if (route.page === 'new' || (route.page === 'edit' && app?.status === 'pending')) return <>
    {back}
    <Heading title={app ? t('Edit app request') : t('New app request')} subtitle={t('Register your project to offer sign-in with 21ID.')} />
    <ApplicationForm key={app?.id ?? 'new'} app={app} {...props} />
  </>
  if (!app) return <>{back}<PublishedApp id={'id' in route ? route.id : ''} {...props} /></>
  const tab = route.page === 'app' ? route.tab : 'overview'
  return <div className="settings">
    {back}
    <Heading title={app.name} subtitle={app.description} action={<Status status={app.status} />} />
    <nav className="section-nav" aria-label={app.name}>
      {([['overview', 'Overview'], ['mini', 'Mini-app'], ['statistics', 'Statistics']] as const).map(([key, title]) =>
        <a key={key} href={appHref(app.id, key)} aria-current={key === tab ? 'page' : undefined}>{t(title)}</a>)}
    </nav>
    <div className="settings-sections">
      {tab !== 'statistics' && <StatusNotice app={app} />}
      {tab === 'overview' ? <AppOverview key={app.id} app={app} {...props} />
        : tab === 'statistics' ? <AppStatistics key={app.id} path={`/apps/${encodeURIComponent(app.id)}/statistics`} account={props.account} />
        : inactive(app) && !app.mini ? <Panel><Empty icon={AppWindow} title={t('This app has no mini-app')}>{t('One can be added only to an active app.')}</Empty></Panel>
          : <MiniOwner key={app.id} id={app.id} account={props.account} />}
    </div>
  </div>
}

function AppOverview({ app, account, save, busy, error }: ManageProps & { app: DeveloperApp }) {
  const t = useT()
  const active = !inactive(app)
  const path = `/apps/${encodeURIComponent(app.id)}`
  // Decided once: a secret that is on screen must not move and disappear when the app reloads.
  const [secretFirst] = useState(Boolean(app.secret_rotation_required))
  const secrets = active && app.client_type === 'confidential' && <ClientSecrets key="secret" app={app} account={account} />
  const addresses = app.redirect_uris?.length ? app.redirect_uris : app.redirect_uri ? [app.redirect_uri] : []
  return <>
    {secretFirst && secrets}
    <Panel title={t('Application details')} action={app.status === 'pending' ? <a className="button secondary" href={`${path}/edit`}><Pencil size={16} aria-hidden />{t('Edit request')}</a>
      : app.status === 'approved' && <a className="button secondary" href={`/apps/manage/${encodeURIComponent(app.id)}`}><Pencil size={16} aria-hidden />{t('Request an edit')}</a>}>
      <IconUpload app={app} save={save} busy={busy} />
      <dl className="facts">
        {app.url && <div><dt>{t('Website')}</dt><dd>{app.url}</dd></div>}
        {app.domain && <div><dt>{t('Domain')}</dt><dd>{app.domain}</dd></div>}
        {addresses.length > 0 && <div><dt>{t('Callback URL')}</dt><dd><ul className="app-addresses">{addresses.map(address => <li key={address}>{address}</li>)}</ul></dd></div>}
        {app.login_url && <div><dt>{t('Sign-in page')}</dt><dd>{app.login_url}</dd></div>}
        {app.privacy_url && <div><dt>{t('Privacy policy URL')}</dt><dd>{app.privacy_url}</dd></div>}
        {app.tos_url && <div><dt>{t('Terms of use URL')}</dt><dd>{app.tos_url}</dd></div>}
        {app.client_type && <div><dt>{t('App type')}</dt><dd>{app.client_type === 'confidential' ? t('Server app') : t('Browser or mobile app')}</dd></div>}
        {app.device_flow && <div><dt>{t('Device sign-in')}</dt><dd>{t('Yes')}</dd></div>}
        {app.hosting && <div><dt>{t('Hosting requested')}</dt><dd>{app.subdomain || t('Yes')}</dd></div>}
        <div><dt>{app.client_id ? t('Client ID') : t('App ID')}</dt><dd>{app.client_id || app.id}</dd></div>
      </dl>
      {addresses.length > 1 && <p className="muted">{t('21ID adds the addresses of the hosted mini-app to the callbacks by itself.')}</p>}
      {!!app.scopes?.length && <div className="app-scopes">{app.scopes.map(scope => <span className="chip wrap" key={scope}>{scope}</span>)}</div>}
    </Panel>
    {active && <Panel title={t('App directory')}>
      <ul className="item-list"><Row icon={ListChecks} title={t('Show in the app directory')} detail={app.directory_hidden
        ? t('Hidden from 21app.uz. The app itself still works.')
        : app.status === 'approved' ? t('Anyone can see it on 21app.uz, also without signing in.') : t('It appears on 21app.uz after approval. Anyone can see it there, also without signing in.')}>
        <Switch label={t('Show in the app directory')} on={!app.directory_hidden} disabled={busy} change={on => { void save(`${path}/directory`, 'PATCH', { hidden: !on }) }} />
      </Row></ul>
    </Panel>}
    {app.status === 'approved' && app.client_id && app.redirect_uri && <Integration app={app} />}
    {active && app.test_client_id && <Sandbox app={app} account={account} save={save} busy={busy} error={error} />}
    {!secretFirst && secrets}
    {active && <>
      <AppActions key={`actions-${account}`} appId={app.id} account={account} />
      <ApiKeys key={`keys-${account}`} appId={app.id} account={account} />
    </>}
    {app.status === 'approved' && <AppNotificationSettings key={`notifications-${account}`} appId={app.id} account={account} />}
  </>
}

function AppRow({ app }: { app: DeveloperApp }) {
  const t = useT()
  const { mini } = app
  return <li className="list-row app-row">
    <AppIcon url={app.icon_url} />
    <div className="row-copy"><strong><a href={appHref(app.id)}>{app.name}</a></strong>
      <span>{mini ? [mini.slug, t('Mini-app: {status}', { status: t(mini.hidden ? 'Hidden' : miniNames[mini.status] ?? mini.status) })].join(' · ') : app.domain}</span></div>
    <div className="row-actions"><Status status={app.status} />
      {!mini && !inactive(app) && <a className="button secondary" href={appHref(app.id, 'mini')}><Plus size={16} aria-hidden />{t('Add a mini-app')}</a>}</div>
  </li>
}

function AppList({ apps }: { apps: DeveloperApp[] }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const statuses = [...new Set(apps.flatMap(item => item.status ?? []))]
  const wanted = query.trim().toLowerCase()
  const found = apps.filter(item => (!status || item.status === status) && `${item.name} ${item.domain ?? ''} ${item.mini?.slug ?? ''}`.toLowerCase().includes(wanted))
  const groups = [['With a mini-app', found.filter(item => item.mini)], ['Without a mini-app', found.filter(item => !item.mini)]] as const
  return <div className="settings">
    <Heading title={t('Developer console')} subtitle={t('Your own projects: register them, get keys and publish mini-apps. To open apps, go to Apps.')} action={<a className="button primary" href="/apps/new"><Plus size={18} aria-hidden />{t('New app request')}</a>} />
    {!apps.length ? <Panel><Empty icon={Code2} title={t('No registered apps yet')}>{t('Create a request to add 21ID sign-in to your project.')}</Empty></Panel> : <>
      <div className="table-tools">
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={t('Search apps')} aria-label={t('Search apps')} />
        {statuses.length > 1 && <select value={status} onChange={event => setStatus(event.target.value)} aria-label={t('Status')}>
          <option value="">{t('All')}</option>
          {statuses.map(value => <option key={value} value={value}>{statusNames[value] ? t(statusNames[value]) : value}</option>)}
        </select>}
      </div>
      <div className="settings-sections">
        {groups.map(([title, items]) => items.length > 0 && <Panel key={title} title={t(title)}>
          <ul className="item-list">{items.map(item => <AppRow key={item.id} app={item} />)}</ul>
        </Panel>)}
        {!found.length && <p className="muted" role="status">{t('No apps match your search')}</p>}
      </div>
    </>}
  </div>
}
