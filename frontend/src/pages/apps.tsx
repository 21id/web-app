import { useState } from 'react'
import type { FormEvent } from 'react'
import { AppWindow, ArrowLeft, Code2, Copy, ExternalLink, Pencil, Plus } from 'lucide-react'
import type { Application, Save } from '../api'
import { integrationSnippet, scopes, validateApplication } from '../applications'
import type { ApplicationInput } from '../applications'
import { Button, Empty, ErrorMessage, Heading, Panel } from '../components/ui'

const statusNames: Record<string, string> = { pending: 'Pending review', approving: 'Approving', approved: 'Approved', rejected: 'Rejected' }

function Status({ status }: { status: string }) {
  return <span className={`chip ${status === 'approved' ? 'verified' : ''}`}>{statusNames[status] || status}</span>
}

function ApplicationForm({ app, save, busy, error }: { app?: Application; save: Save; busy: boolean; error: string }) {
  const [hosting, setHosting] = useState(app?.hosting ?? false)
  const [formError, setFormError] = useState('')
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const read = (key: string) => String(form.get(key) ?? '').trim()
    const body: ApplicationInput = {
      name: read('name'), description: read('description'), url: read('url'), domain: read('domain').toLowerCase(),
      redirect_uri: read('redirect_uri'), scopes: ['openid', ...form.getAll('scopes').map(String)], hosting,
      subdomain: read('subdomain').toLowerCase(),
    }
    const invalid = validateApplication(body)
    setFormError(invalid)
    if (invalid) return
    if (await save(app ? `/apps/${encodeURIComponent(app.id)}` : '/apps', app ? 'PUT' : 'POST', body)) location.assign('/apps')
  }
  return <Panel className="application-form"><form className="form" onSubmit={submit}>
    <label>App name<input name="name" required maxLength={80} defaultValue={app?.name} /></label>
    <label>Description<textarea name="description" rows={4} required maxLength={2000} defaultValue={app?.description} /></label>
    <label>Website URL<input name="url" type="url" required maxLength={1024} placeholder="https://example.org" defaultValue={app?.url} /></label>
    <div className="field-grid">
      <label>Domain<input name="domain" required maxLength={253} placeholder="example.org" defaultValue={app?.domain} /></label>
      <label>Callback URL<input name="redirect_uri" type="url" required maxLength={1024} placeholder="https://example.org/callback" defaultValue={app?.redirect_uri} /></label>
    </div>
    <fieldset><legend>Requested permissions</legend><div className="scope-list">{scopes.map(([scope, title]) =>
      <label key={scope} className="check-row"><input type="checkbox" name="scopes" value={scope} disabled={scope === 'openid'} defaultChecked={scope === 'openid' || (app ? app.scopes.includes(scope) : scope === 'profile')} /><span>{title}<small>{scope}</small></span></label>
    )}</div></fieldset>
    <label className="check-row"><input type="checkbox" name="hosting" checked={hosting} onChange={event => setHosting(event.target.checked)} />Request hosting</label>
    <label>Requested subdomain <small>Optional</small><input name="subdomain" maxLength={63} placeholder="project-name" defaultValue={app?.subdomain} /></label>
    <ErrorMessage>{formError || error}</ErrorMessage><Button type="submit" variant="primary" disabled={busy}>{busy ? 'Submitting…' : app ? 'Save changes' : 'Submit for review'}</Button>
  </form></Panel>
}

function Integration({ app }: { app: Application }) {
  const [feedback, setFeedback] = useState('')
  const code = integrationSnippet(app)
  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setFeedback('Copied to clipboard.')
    } catch {
      setFeedback('Select the snippet to copy it manually.')
    }
  }
  return <Panel title="21ID sign-in button" action={<Button icon={Copy} onClick={() => { void copy() }}>Copy</Button>}>
    <p className="muted">Place this snippet on both the page that starts sign-in and the page at your callback URL.</p><pre tabIndex={0}>{code}</pre><p className="muted" role="status">{feedback}</p>
  </Panel>
}

export function Applications({ apps, path, save, busy, error }: { apps: Application[]; path: string; save: Save; busy: boolean; error: string }) {
  const app = apps.find(item => path === `/apps/${encodeURIComponent(item.id)}` || path === `/apps/${encodeURIComponent(item.id)}/edit`)
  const back = <a className="back-link" href="/apps"><ArrowLeft size={17} aria-hidden />Student apps</a>
  if (path === '/apps/new' || (app?.status === 'pending' && path.endsWith('/edit'))) {
    return <>{back}<Heading title={app ? 'Edit app request' : 'New app request'} subtitle="Register your project to offer sign-in with 21ID." /><ApplicationForm app={app} save={save} busy={busy} error={error} /></>
  }
  if (app) return <>{back}<Heading title={app.name} subtitle={app.description} action={<Status status={app.status} />} />
    <div className="stack"><Panel title="Application details" action={app.status === 'pending' && <a className="button secondary" href={`/apps/${encodeURIComponent(app.id)}/edit`}><Pencil size={16} aria-hidden />Edit request</a>}>
      <dl className="facts"><div><dt>Website</dt><dd>{app.url}</dd></div><div><dt>Domain</dt><dd>{app.domain}</dd></div><div><dt>Callback URL</dt><dd>{app.redirect_uri}</dd></div><div><dt>Hosting requested</dt><dd>{app.hosting ? 'Yes' : 'No'}</dd></div>{app.subdomain && <div><dt>Requested subdomain</dt><dd>{app.subdomain}</dd></div>}{app.client_id && <div><dt>Client ID</dt><dd>{app.client_id}</dd></div>}</dl>
      <div className="app-scopes">{app.scopes.map(scope => <span className="chip" key={scope}>{scope}</span>)}</div>
    </Panel>{app.status === 'approved' && app.client_id && <Integration app={app} />}</div>
  </>
  if (path !== '/apps') return <>{back}<Heading title="App unavailable" /><Panel><Empty icon={AppWindow} title="This app is unavailable" /></Panel></>
  return <><Heading title="Student apps" subtitle="Register and manage projects that sign in with 21ID." action={<a className="button primary" href="/apps/new"><Plus size={18} aria-hidden />New app request</a>} />
    {apps.length ? <div className="app-grid">{apps.map(item => <Panel key={item.id} className="app-tile">
      <div className="app-tile-top"><div className="tile-icon"><AppWindow size={21} aria-hidden /></div><Status status={item.status} /></div><h2>{item.name}</h2><p>{item.description}</p><span className="muted">{item.domain}</span><a className="button secondary" href={`/apps/${encodeURIComponent(item.id)}`}>View app<ExternalLink size={16} aria-hidden /></a>
    </Panel>)}</div> : <Panel><Empty icon={Code2} title="No registered apps yet">Create a request to add 21ID sign-in to your project.</Empty></Panel>}
  </>
}
