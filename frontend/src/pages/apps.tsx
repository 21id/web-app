import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { AppWindow, ArrowLeft, BookOpen, Code2, Copy, ImagePlus, KeyRound, Pencil, Plus, Send } from 'lucide-react'
import { api, nicknamePattern } from '../api'
import type { Application, Save } from '../api'
import type { DeveloperApp } from '../api-platform'
import { integrationSnippet } from '../applications'
import { Button, Empty, ErrorMessage, Heading, Panel } from '../components/ui'
import { AppNotificationSettings } from './app-notification-settings'
import { AppActions } from './developer-actions'
import { ApplicationForm } from './developer-form'
import { ApiKeys, ClientSecrets } from './developer-keys'
import { MiniOwner } from '../mini/owner'
import { CopyButton } from './developer-ui'
import { useT } from '../i18n'
import '../table.css'
import signInButton from '../assets/button-1.svg'
import signInButtonShort from '../assets/button-2.svg'

const statusNames: Record<string, string> = { pending: 'Pending review', approving: 'Approving', editing: 'Saving changes', approved: 'Approved', rejected: 'Rejected', suspended: 'Suspended' }

function Status({ status }: { status?: string }) {
  const t = useT()
  return <span className={`chip ${status === 'approved' ? 'verified' : status === 'rejected' || status === 'suspended' ? 'danger-chip' : ''}`}>{status ? (statusNames[status] ? t(statusNames[status]) : status) : t('Registered')}</span>
}

function StatusNotice({ app }: { app: DeveloperApp }) {
  const t = useT()
  if (app.status !== 'rejected' && app.status !== 'suspended') return null
  const reason = app.review_reason || t('No reason given.')
  return <div className="notice" role="status">
    <strong>{app.status === 'rejected' ? t('This app was rejected: {reason}', { reason }) : t('This app is suspended: {reason}', { reason })}</strong>
    <p>{app.status === 'rejected' ? t('Fix the problem and send a new request.') : t('Students cannot sign in with it until an administrator restores it.')}</p>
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
  const upload = useRef<HTMLInputElement>(null)
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  async function change(file?: File) {
    if (!file) return
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024) {
      setError(t('Choose a JPEG, PNG or WebP image up to 5 MiB.'))
      return
    }
    setError('')
    const form = new FormData()
    form.append('file', file)
    if (await save(`/apps/${encodeURIComponent(app.id)}/icon`, 'POST', form)) setRevision(Date.now())
  }
  return <div className="app-icon-upload">
    <AppIcon url={app.icon_url && (revision ? `${app.icon_url}?v=${revision}` : app.icon_url)} />
    <Button icon={ImagePlus} disabled={busy} onClick={() => upload.current?.click()}>{app.icon_url ? t('Replace icon') : t('Upload icon')}</Button>
    <input type="file" accept="image/jpeg,image/png,image/webp" hidden ref={upload} onChange={event => {
      const file = event.currentTarget.files?.[0]
      event.currentTarget.value = ''
      void change(file)
    }} />
    <ErrorMessage>{error}</ErrorMessage>
  </div>
}

type Overview = Pick<Application,'name'|'domain'|'description'|'icon_url'> & {accounts:{id:string;nickname:string}[]}

function PublishedApp({path,account,save,busy,error}:{path:string;account:string;save:Save;busy:boolean;error:string}) {
  const t = useT()
  const [info,setInfo]=useState<Overview|null>()
  useEffect(()=>{
    const id=/^\/apps\/([a-f0-9-]{36})(?:\/edit)?$/i.exec(path)?.[1]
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
  },[path,account])
  if(info===undefined)return <p role="status">{t('Loading application…')}</p>
  return <><Heading title={info?.name || t('Application unavailable')} subtitle={info?.description}/>
    <Panel><div className="stack">
      {info&&<><AppIcon url={info.icon_url}/><strong>{info.domain}</strong></>}
      <p className="muted">{t('To manage this app, switch to its owner or an assigned manager account.')}</p>
      {info?.accounts.map(a=><Button key={a.id} disabled={busy} onClick={()=>void save('/accounts/'+a.id+'/main','POST',{})}>{t('Switch to {nickname}', { nickname: a.nickname })}</Button>)}
      <a className="button secondary" href="/accounts">{t('Change account')}</a>
      <ErrorMessage>{error}</ErrorMessage>
    </div></Panel></>
}

export function Applications({ apps, account, path, save, busy, error }: { apps: Application[]; account: string; path: string; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const app: DeveloperApp | undefined = apps.find(item => path === `/apps/${encodeURIComponent(item.id)}` || path === `/apps/${encodeURIComponent(item.id)}/edit`)
  const back = <a className="back-link" href="/apps"><ArrowLeft size={17} aria-hidden />{t('Developer console')}</a>
  const miniId = /^\/apps\/([^/]+)\/mini$/.exec(path)?.[1]
  const miniApp = miniId ? apps.find(item => encodeURIComponent(item.id) === miniId) : undefined
  if (miniApp) return <><a className="back-link" href={`/apps/${miniId}`}><ArrowLeft size={17} aria-hidden />{miniApp.name}</a><MiniOwner key={miniApp.id} id={miniApp.id} name={miniApp.name} account={account} /></>
  if (path === '/apps/new' || (app?.status === 'pending' && path.endsWith('/edit'))) {
    return <>{back}<Heading title={app ? t('Edit app request') : t('New app request')} subtitle={t('Register your project to offer sign-in with 21ID.')} /><ApplicationForm key={app?.id ?? 'new'} app={app} account={account} save={save} busy={busy} error={error} /></>
  }
  if (app) {
    const active = app.status !== 'rejected' && app.status !== 'suspended'
    return <>{back}<Heading title={app.name} subtitle={app.description} action={<Status status={app.status} />} />
      <div className="stack"><StatusNotice app={app} />
        <Panel title={t('Application details')} action={app.status === 'pending' && <a className="button secondary" href={`/apps/${encodeURIComponent(app.id)}/edit`}><Pencil size={16} aria-hidden />{t('Edit request')}</a>}>
          <IconUpload app={app} save={save} busy={busy} />
          <dl className="facts">
            {app.url && <div><dt>{t('Website')}</dt><dd>{app.url}</dd></div>}
            {app.domain && <div><dt>{t('Domain')}</dt><dd>{app.domain}</dd></div>}
            {app.redirect_uri && <div><dt>{t('Callback URL')}</dt><dd>{app.redirect_uri}</dd></div>}
            {app.privacy_url && <div><dt>{t('Privacy policy URL')}</dt><dd>{app.privacy_url}</dd></div>}
            {app.tos_url && <div><dt>{t('Terms of use URL')}</dt><dd>{app.tos_url}</dd></div>}
            {app.client_type && <div><dt>{t('App type')}</dt><dd>{app.client_type === 'confidential' ? t('Server app') : t('Browser or mobile app')}</dd></div>}
            {app.device_flow && <div><dt>{t('Device sign-in')}</dt><dd>{t('Yes')}</dd></div>}
            {typeof app.hosting === 'boolean' && <div><dt>{t('Hosting requested')}</dt><dd>{app.hosting ? t('Yes') : t('No')}</dd></div>}
            {app.subdomain && <div><dt>{t('Requested subdomain')}</dt><dd>{app.subdomain}</dd></div>}
            <div><dt>{app.client_id ? t('Client ID') : t('App ID')}</dt><dd>{app.client_id || app.id}</dd></div>
          </dl>
          {!!app.scopes?.length && <div className="app-scopes">{app.scopes.map(scope => <span className="chip wrap" key={scope}>{scope}</span>)}</div>}
        </Panel>
        {active && <Panel title={t('Mini-app')} action={<a className="button primary" href={`/apps/${encodeURIComponent(app.id)}/mini`}>{t('Set up mini-app')}</a>}>
          <p className="muted">{t('Put your app inside 21ID: hosting, permissions, domains and review.')}</p>
        </Panel>}
        {app.status === 'approved' && app.client_id && app.redirect_uri && <Integration app={app} />}
        {active && <>
          {app.test_client_id && <Sandbox key={app.id} app={app} account={account} save={save} busy={busy} error={error} />}
          {app.client_type === 'confidential' && <ClientSecrets key={`secret-${app.id}`} app={app} account={account} />}
          <AppActions key={`actions-${account}-${app.id}`} appId={app.id} account={account} />
          <ApiKeys key={`keys-${account}-${app.id}`} appId={app.id} account={account} />
        </>}
        {app.status === 'approved' && <AppNotificationSettings key={`notifications-${account}-${app.id}`} appId={app.id} account={account} />}
      </div>
    </>
  }
  if (path !== '/apps') return <>{back}<PublishedApp path={path} account={account} save={save} busy={busy} error={error}/></>
  return <><Heading title={t('Developer console')} subtitle={t('Your own projects: register them, get keys and publish mini-apps. To open apps, go to Apps.')} action={<a className="button primary" href="/apps/new"><Plus size={18} aria-hidden />{t('New app request')}</a>} />
    <ProjectTable apps={apps} />
  </>
}

function ProjectTable({ apps }: { apps: DeveloperApp[] }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  if (!apps.length) return <Panel><Empty icon={Code2} title={t('No registered apps yet')}>{t('Create a request to add 21ID sign-in to your project.')}</Empty></Panel>
  const statuses = [...new Set(apps.flatMap(item => item.status ?? []))]
  const wanted = query.trim().toLowerCase()
  const found = apps.filter(item => (!status || item.status === status) && `${item.name} ${item.domain ?? ''}`.toLowerCase().includes(wanted))
  return <>
    <div className="table-tools">
      <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={t('Search apps')} aria-label={t('Search apps')} />
      {statuses.length > 1 && <select value={status} onChange={event => setStatus(event.target.value)} aria-label={t('Status')}>
        <option value="">{t('All')}</option>
        {statuses.map(value => <option key={value} value={value}>{statusNames[value] ? t(statusNames[value]) : value}</option>)}
      </select>}
    </div>
    {found.length ? <div className="table-wrap"><table className="data-table">
      <thead><tr><th>{t('App name')}</th><th>{t('Domain')}</th><th>{t('Status')}</th></tr></thead>
      <tbody>{found.map(item => <tr key={item.id}>
        <td><a className="row-link" href={`/apps/${encodeURIComponent(item.id)}`}><AppIcon url={item.icon_url} /><span>{item.name}<small>{item.description}</small></span></a></td>
        <td className="mono">{item.domain}</td>
        <td><Status status={item.status} /></td>
      </tr>)}</tbody>
    </table></div> : <p className="muted" role="status">{t('No apps match your search')}</p>}
  </>
}
