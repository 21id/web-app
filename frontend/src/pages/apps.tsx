import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { AppWindow, ArrowLeft, Code2, Copy, ExternalLink, ImagePlus, KeyRound, Pencil, Plus, Send } from 'lucide-react'
import { api, nicknamePattern } from '../api'
import type { Application, Save } from '../api'
import { integrationSnippet, scopes, validateApplication } from '../applications'
import type { ApplicationInput } from '../applications'
import { Button, Checkbox, Empty, ErrorMessage, Heading, Panel } from '../components/ui'
import { AppNotificationSettings } from './app-notification-settings'
import { useT } from '../i18n'

const statusNames: Record<string, string> = { pending: 'Pending review', approving: 'Approving', approved: 'Approved', rejected: 'Rejected' }

function Status({ status }: { status?: string }) {
  const t = useT()
  return <span className={`chip ${status === 'approved' ? 'verified' : ''}`}>{status ? (statusNames[status] ? t(statusNames[status]) : status) : t('Registered')}</span>
}

type Scope = { id: string; label: string; required: boolean }
const fallbackScopes = scopes.map(([id, label]) => ({ id, label, required: id === 'openid' }))

function ApplicationForm({ app, account, save, busy, error }: { app?: Application; account: string; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const [hosting, setHosting] = useState(app?.hosting ?? false)
  const [formError, setFormError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [catalog, setCatalog] = useState<Scope[]>(fallbackScopes)
  useEffect(() => {
    const controller = new AbortController()
    void fetch('/auth/scopes', { cache: 'no-store', signal: controller.signal }).then(async response => {
      if (!response.ok) return
      const data: unknown = await response.json()
      if (Array.isArray(data) && data.length && data.every(item => typeof item?.id === 'string' && typeof item?.label === 'string')) setCatalog(data)
    }).catch(() => undefined)
    return () => controller.abort()
  }, [])
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    const form = new FormData(event.currentTarget)
    const read = (key: string) => String(form.get(key) ?? '').trim()
    const body: ApplicationInput = {
      name: read('name'), description: read('description'), url: read('url'), domain: read('domain').toLowerCase(),
      redirect_uri: read('redirect_uri'), scopes: [...catalog.filter(({ required }) => required).map(({ id }) => id), ...form.getAll('scopes').map(String)], hosting,
      subdomain: read('subdomain').toLowerCase(),
    }
    const invalid = validateApplication(body)
    setFormError(invalid ? t(invalid) : '')
    if (invalid) return
    if (app) {
      if (await save(`/apps/${encodeURIComponent(app.id)}`, 'PUT', body)) location.assign(`/apps/${encodeURIComponent(app.id)}`)
      return
    }
    setSubmitting(true)
    try {
      const created = await api<Application>('/apps', 'POST', body, account)
      location.assign(`/apps/${encodeURIComponent(created.id)}#created`)
    } catch (error) {
      setFormError(error instanceof Error ? error.message : t('Could not create the app.'))
      setSubmitting(false)
    }
  }
  return <Panel className="application-form"><form className="form" onSubmit={submit}>
    <label>{t('App name')}<input name="name" required maxLength={80} defaultValue={app?.name} /></label>
    <label>{t('Description')}<textarea name="description" rows={4} required maxLength={2000} defaultValue={app?.description} /></label>
    <label>{t('Website URL')}<input name="url" type="url" required maxLength={1024} placeholder="https://example.org" defaultValue={app?.url} /></label>
    <div className="field-grid">
      <label>{t('Domain')}<input name="domain" required maxLength={253} placeholder="example.org" defaultValue={app?.domain} /></label>
      <label>{t('Callback URL')}<input name="redirect_uri" type="url" required maxLength={1024} placeholder="https://example.org/callback" defaultValue={app?.redirect_uri} /></label>
    </div>
    <fieldset><legend>{t('Requested permissions')}</legend><div className="scope-list">{catalog.map(({ id, label, required }) =>
      <Checkbox key={id} name="scopes" value={id} disabled={required} defaultChecked={required || (app ? app.scopes?.includes(id) : id === 'profile')}>{t(label)}<small>{id}</small></Checkbox>
    )}</div></fieldset>
    <Checkbox name="hosting" checked={hosting} onChange={event => setHosting(event.target.checked)}>{t('Request hosting')}</Checkbox>
    <label>{t('Requested subdomain')} <small>{t('Optional')}</small><input name="subdomain" maxLength={63} placeholder="project-name" defaultValue={app?.subdomain} /></label>
    <ErrorMessage>{formError || error}</ErrorMessage><Button type="submit" variant="primary" disabled={busy || submitting}>{busy || submitting ? t('Submitting…') : app ? t('Save changes') : t('Submit for review')}</Button>
  </form></Panel>
}

function Integration({ app }: { app: Application }) {
  const t = useT()
  const [feedback, setFeedback] = useState('')
  const code = integrationSnippet(app)
  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setFeedback(t('Copied to clipboard.'))
    } catch {
      setFeedback(t('Select the snippet to copy it manually.'))
    }
  }
  return <Panel title={t('21ID sign-in button')} action={<Button icon={Copy} onClick={() => { void copy() }}>{t('Copy')}</Button>}>
    <p className="muted">{t('Place this snippet on both the page that starts sign-in and the page at your callback URL.')}</p><pre tabIndex={0}>{code}</pre><p className="muted" role="status">{feedback}</p>
  </Panel>
}

function AppIcon({ url }: { url?: string }) {
  return <span className="tile-icon app-icon">{url ? <img alt="" src={url} /> : <AppWindow size={21} aria-hidden />}</span>
}

function Sandbox({ app, account, save, busy, error }: { app: Application; account: string; save: Save; busy: boolean; error: string }) {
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
      <form className="form invite-tester" onSubmit={invite}>
        <label>{t('School 21 nickname')}<input name="nickname" required pattern={nicknamePattern} maxLength={8} autoCapitalize="none" spellCheck={false} /></label>
        <Button type="submit" icon={Send} disabled={inviting || busy}>{inviting ? t('Inviting…') : t('Invite tester')}</Button>
      </form>
      <p className="muted" role="status">{feedback}</p>
      {inviting && <ErrorMessage>{error}</ErrorMessage>}
      {app.testers && app.testers.length > 0 && <ul className="item-list">{app.testers.map(tester => <li className="list-row" key={tester.nickname}>
        <strong className="row-copy">{tester.nickname}</strong><span className="chip">{tester.status}</span>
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
  const app = apps.find(item => path === `/apps/${encodeURIComponent(item.id)}` || path === `/apps/${encodeURIComponent(item.id)}/edit`)
  const back = <a className="back-link" href="/apps"><ArrowLeft size={17} aria-hidden />{t('Student apps')}</a>
  if (path === '/apps/new' || (app?.status === 'pending' && path.endsWith('/edit'))) {
    return <>{back}<Heading title={app ? t('Edit app request') : t('New app request')} subtitle={t('Register your project to offer sign-in with 21ID.')} /><ApplicationForm app={app} account={account} save={save} busy={busy} error={error} /></>
  }
  if (app) return <>{back}<Heading title={app.name} subtitle={app.description} action={<Status status={app.status} />} />
    <div className="stack"><Panel title={t('Application details')} action={app.status === 'pending' && <a className="button secondary" href={`/apps/${encodeURIComponent(app.id)}/edit`}><Pencil size={16} aria-hidden />{t('Edit request')}</a>}>
      <IconUpload app={app} save={save} busy={busy} />
      <dl className="facts">
        {app.url && <div><dt>{t('Website')}</dt><dd>{app.url}</dd></div>}
        {app.domain && <div><dt>{t('Domain')}</dt><dd>{app.domain}</dd></div>}
        {app.redirect_uri && <div><dt>{t('Callback URL')}</dt><dd>{app.redirect_uri}</dd></div>}
        {typeof app.hosting === 'boolean' && <div><dt>{t('Hosting requested')}</dt><dd>{app.hosting ? t('Yes') : t('No')}</dd></div>}
        {app.subdomain && <div><dt>{t('Requested subdomain')}</dt><dd>{app.subdomain}</dd></div>}
        <div><dt>{app.client_id ? t('Client ID') : t('App ID')}</dt><dd>{app.client_id || app.id}</dd></div>
      </dl>
      {!!app.scopes?.length && <div className="app-scopes">{app.scopes.map(scope => <span className="chip" key={scope}>{scope}</span>)}</div>}
    </Panel>{app.status === 'approved' && app.client_id && app.redirect_uri && <Integration app={app} />}
    {app.status === 'approved' && <AppNotificationSettings key={`notifications-${account}-${app.id}`} appId={app.id} account={account} />}
    {app.test_client_id && <Sandbox key={app.id} app={app} account={account} save={save} busy={busy} error={error} />}</div>
  </>
  if (path !== '/apps') return <>{back}<PublishedApp path={path} account={account} save={save} busy={busy} error={error}/></>
  return <><Heading title={t('Student apps')} subtitle={t('Register and manage projects that sign in with 21ID.')} action={<a className="button primary" href="/apps/new"><Plus size={18} aria-hidden />{t('New app request')}</a>} />
    {apps.length ? <div className="app-grid">{apps.map(item => <Panel key={item.id} className="app-tile">
      <div className="app-tile-top"><AppIcon url={item.icon_url} /><Status status={item.status} /></div><h2>{item.name}</h2><p>{item.description}</p><span className="muted">{item.domain}</span><a className="button secondary" href={`/apps/${encodeURIComponent(item.id)}`}>{t('View app')}<ExternalLink size={16} aria-hidden /></a>
    </Panel>)}</div> : <Panel><Empty icon={Code2} title={t('No registered apps yet')}>{t('Create a request to add 21ID sign-in to your project.')}</Empty></Panel>}
  </>
}
