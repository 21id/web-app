import { useEffect, useRef, useState } from 'react'
import type { FormEvent, PointerEvent } from 'react'
import { ArrowDown, ArrowUp, ArrowUpRight, BadgeCheck, BriefcaseBusiness, ChevronRight, CircleUserRound, ExternalLink, FileText, GripVertical, Link2, MapPin, Plus, Trash2 } from 'lucide-react'
import { api } from '../api'
import type { Student } from '../api'
import { Avatar, Brand, Button, Checkbox, ErrorMessage, Heading, Panel } from '../components/ui'
import './public-profile.css'

type Link = { title: string; url: string }
type PortfolioItem = Link & { description: string }
type Module = { type: 'social'; entries: Link[] } | { type: 'portfolio'; entries: PortfolioItem[] } | { type: 'resume'; summary: string; link: Link | null } | { type: 'stats' }
type ModuleType = Module['type']
type ProfileSettings = { enabled: boolean; show_name: boolean; show_photo: boolean; modules: Module[] }
type Stats = { campus: string; wave: string; projects: number }
type PublicData = { nickname: string; name?: string; photo_url?: string; modules?: Module[]; stats?: Stats }
type ManagerData = { settings: ProfileSettings; stats: Stats }

const moduleTypes = {
  social: { label: 'Social links', icon: Link2, create: (): Module => ({ type: 'social', entries: [] }) },
  portfolio: { label: 'Portfolio', icon: BriefcaseBusiness, create: (): Module => ({ type: 'portfolio', entries: [] }) },
  resume: { label: 'Résumé', icon: FileText, create: (): Module => ({ type: 'resume', summary: '', link: null }) },
  stats: { label: 'School 21 stats', icon: MapPin, create: (): Module => ({ type: 'stats' }) },
}
const availableTypes = Object.keys(moduleTypes) as ModuleType[]

export function publicProfileUrl(nickname: string) {
  return 'https://21id.uz/' + encodeURIComponent(nickname.toLowerCase())
}

function safeLink(value: string) {
  try {
    const url = new URL(value)
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href
  } catch {
    // An unfinished URL can appear in the live preview.
  }
  return ''
}

function ProfileLink({ link, description }: { link: Link; description?: string }) {
  const url = safeLink(link.url)
  if (!url) return null
  return <a className="public-module-link" href={url} target="_blank" rel="noopener noreferrer">
    <span><strong>{link.title.trim() || new URL(url).hostname}</strong>{description?.trim() && <small>{description}</small>}</span><ArrowUpRight size={19} aria-hidden />
  </a>
}

function PublicModule({ module, stats, preview }: { module: Module; stats?: Stats; preview: boolean }) {
  const { label, icon: Icon } = moduleTypes[module.type]
  const Title = preview ? 'h3' : 'h2'
  if ((module.type === 'social' || module.type === 'portfolio') && !module.entries.some(entry => safeLink(entry.url))) return null
  if (module.type === 'resume' && !module.summary.trim() && !safeLink(module.link?.url ?? '')) return null
  if (module.type === 'stats' && !stats) return null
  return <section className="public-module">
    <Title><Icon size={19} aria-hidden />{label}</Title>
    {module.type === 'social' && module.entries.map((link, index) => <ProfileLink key={index} link={link} />)}
    {module.type === 'portfolio' && module.entries.map((link, index) => <ProfileLink key={index} link={link} description={link.description} />)}
    {module.type === 'resume' && <>{module.summary.trim() && <p className="public-summary">{module.summary.trim()}</p>}{module.link && <ProfileLink link={module.link} />}</>}
    {module.type === 'stats' && stats && <dl className="public-stats">
      {stats.campus && <div><dt>Campus</dt><dd>{stats.campus}</dd></div>}
      {stats.wave && <div><dt>Wave</dt><dd>{stats.wave}</dd></div>}
      <div><dt>Approved 21ID apps</dt><dd>{stats.projects}</dd></div>
    </dl>}
  </section>
}

function ProfileContent({ profile, preview = false }: { profile: PublicData; preview?: boolean }) {
  const Title = preview ? 'h3' : 'h1'
  return <article className="public-profile">
    <header className="public-identity">
      <span className="public-brand"><Brand /></span>
      <Avatar url={profile.photo_url} nickname={profile.nickname} />
      <Title>{profile.name?.trim() || profile.nickname}</Title>
      {profile.name?.trim() && <p>@{profile.nickname}</p>}
      <span className="chip verified"><BadgeCheck size={15} aria-hidden />Verified School 21 student</span>
    </header>
    {profile.modules?.map(module => <PublicModule key={module.type} module={module} stats={profile.stats} preview={preview} />)}
  </article>
}

export function PublicProfile({ id }: { id: string }) {
  const [profile, setProfile] = useState<PublicData>()
  const [error, setError] = useState(id ? '' : 'This profile link is invalid.')
  useEffect(() => {
    if (!id) return
    let active = true
    void api<PublicData>('/p/' + encodeURIComponent(id)).then(value => {
      if (active) setProfile(value)
    }).catch((error: Error) => {
      if (active) setError(error.message)
    })
    return () => { active = false }
  }, [id])
  if (profile) return <main className="public-standalone"><ProfileContent profile={profile} /></main>
  return <main className="standalone"><div className="standalone-card"><Brand />
    {error ? <><h1>Profile unavailable</h1><ErrorMessage>{error}</ErrorMessage></> : <p role="status">Loading profile…</p>}
  </div></main>
}

function LinkFields({ link, label, placeholder, required = true, onChange }: { link: Link; label: string; placeholder?: string; required?: boolean; onChange: (link: Link) => void }) {
  return <div className="field-grid public-link-fields">
    <label>{label}<input value={link.title} maxLength={80} placeholder={placeholder} onChange={event => onChange({ ...link, title: event.target.value })} /></label>
    <label>HTTPS URL<input type="url" value={link.url} maxLength={2083} placeholder="https://example.org" required={required} onChange={event => onChange({ ...link, url: event.target.value })} /></label>
  </div>
}

function ModuleFields({ module, update, stats }: { module: Module; update: (module: Module) => void; stats: Stats }) {
  if (module.type === 'stats') return <p className="muted">Shows your campus, wave and approved 21ID applications. {stats.projects === 1 ? '1 approved app' : stats.projects + ' approved apps'}.</p>
  if (module.type === 'resume') return <>
    <label>Summary<textarea value={module.summary} rows={4} maxLength={500} placeholder="Experience, skills or what you’re looking for" onChange={event => update({ ...module, summary: event.target.value })} /></label>
    <LinkFields link={module.link ?? { title: '', url: '' }} label="Résumé link label" placeholder="Read my résumé" required={false} onChange={link => update({ ...module, link })} />
  </>
  return <>
    {module.entries.map((entry, index) => <div className="public-entry" key={index}>
      <LinkFields link={entry} label={module.type === 'portfolio' ? 'Project title' : 'Link label'} placeholder={module.type === 'portfolio' ? 'My project' : 'GitHub'} onChange={link => {
        if (module.type === 'portfolio') update({ ...module, entries: module.entries.map((item, i) => i === index ? { ...item, ...link } : item) })
        else update({ ...module, entries: module.entries.map((item, i) => i === index ? link : item) })
      }} />
      {module.type === 'portfolio' && <label>Description<textarea value={module.entries[index].description} rows={2} maxLength={500} onChange={event => update({ ...module, entries: module.entries.map((item, i) => i === index ? { ...item, description: event.target.value } : item) })} /></label>}
      <Button icon={Trash2} onClick={() => {
        if (module.type === 'portfolio') update({ ...module, entries: module.entries.filter((_, i) => i !== index) })
        else update({ ...module, entries: module.entries.filter((_, i) => i !== index) })
      }}>{module.type === 'portfolio' ? 'Remove project' : 'Remove link'}</Button>
    </div>)}
    <Button icon={Plus} disabled={module.entries.length >= 12} onClick={() => {
      const entry = { title: '', url: '' }
      if (module.type === 'portfolio') update({ ...module, entries: [...module.entries, { ...entry, description: '' }] })
      else update({ ...module, entries: [...module.entries, entry] })
    }}>{module.type === 'portfolio' ? 'Add project' : 'Add link'}</Button>
  </>
}

function ProfileEditor({ student, data }: { student: Student; data: ManagerData }) {
  const [draft, setDraft] = useState(data.settings)
  const [saved, setSaved] = useState(data.settings)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [dropTarget, setDropTarget] = useState<number>()
  const drag = useRef<{ index: number; pointer: number }>(null)
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved)
  const preview: PublicData = {
    nickname: student.nickname,
    ...(draft.enabled && {
      name: draft.show_name ? [student.name, student.surname].filter(Boolean).join(' ') : '',
      photo_url: draft.show_photo ? student.photo_url : '',
      modules: draft.modules,
      stats: data.stats,
    }),
  }

  function change(update: Partial<ProfileSettings>) {
    setDraft(current => ({ ...current, ...update }))
    setStatus('')
  }

  function reorder(from: number, to: number) {
    if (from === to || to < 0 || to >= draft.modules.length) return
    const modules = [...draft.modules]
    const [module] = modules.splice(from, 1)
    modules.splice(to, 0, module)
    change({ modules })
    setStatus(moduleTypes[module.type].label + ' moved to position ' + (to + 1) + '.')
  }

  function targetAt(event: PointerEvent<HTMLButtonElement>) {
    const item = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-profile-module]')
    return item?.dataset.profileModule === undefined ? undefined : Number(item.dataset.profileModule)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !dirty) return
    const settings: ProfileSettings = draft.enabled ? {
      ...draft,
      modules: draft.modules.map(module => module.type === 'resume' && !module.link?.url.trim() ? { ...module, link: null } : module),
    } : { ...saved, enabled: false }
    if (settings.modules.some(module =>
      (module.type === 'portfolio' || module.type === 'social') ? module.entries.some(entry => !safeLink(entry.url)) : module.type === 'resume' && Boolean(module.link && !safeLink(module.link.url)),
    )) {
      setError('Use HTTPS links without usernames or passwords.')
      return
    }
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const result = await api<ProfileSettings>('/public-profile', 'PATCH', settings, student.id)
      setSaved(result)
      setDraft(result)
      setStatus('Public profile saved.')
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Could not save your public profile.')
    } finally {
      setBusy(false)
    }
  }

  return <div className="public-editor-layout">
    <form className="public-editor form" onSubmit={submit}>
      <Panel title="Visibility">
        <div className="public-visibility">
          <Checkbox checked={draft.enabled} disabled={busy} onChange={event => change({ enabled: event.target.checked })}>Show my full public profile</Checkbox>
          <p className="muted">Turn this off to show only your nickname. Your layout is kept for later.</p>
          {draft.enabled && <div className="public-identity-settings">
            <Checkbox checked={draft.show_name} disabled={busy} onChange={event => change({ show_name: event.target.checked })}>Show my name</Checkbox>
            <Checkbox checked={draft.show_photo} disabled={busy} onChange={event => change({ show_photo: event.target.checked })}>Show my profile photo</Checkbox>
          </div>}
        </div>
      </Panel>
      {draft.enabled && <Panel title="Profile modules">
        <p className="muted public-module-help">Drag modules to reorder them, or use the arrow buttons.</p>
        <fieldset className="public-module-list" disabled={busy}>
          {draft.modules.map((module, index) => {
            const { label, icon: Icon } = moduleTypes[module.type]
            return <section key={module.type} className="public-module-editor" data-profile-module={index} data-drop-target={dropTarget === index || undefined}>
              <div className="public-module-heading">
                <button type="button" className="icon-button public-drag-handle" aria-label={'Drag ' + label + ' to reorder'} tabIndex={-1}
                  onPointerDown={event => {
                    if (!event.isPrimary || event.button !== 0) return
                    drag.current = { index, pointer: event.pointerId }
                    event.currentTarget.setPointerCapture(event.pointerId)
                    setDropTarget(index)
                  }}
                  onPointerMove={event => {
                    if (drag.current?.pointer === event.pointerId) setDropTarget(targetAt(event))
                  }}
                  onPointerUp={event => {
                    const start = drag.current
                    if (start?.pointer !== event.pointerId) return
                    const target = targetAt(event)
                    if (target !== undefined) reorder(start.index, target)
                    drag.current = null
                    setDropTarget(undefined)
                  }}
                  onLostPointerCapture={() => { drag.current = null; setDropTarget(undefined) }}><GripVertical size={18} aria-hidden /></button>
                <h3><Icon size={18} aria-hidden />{label}</h3>
                <div className="public-module-actions">
                  <button type="button" className="icon-button" aria-label={'Move ' + label + ' up'} disabled={index === 0} onClick={() => reorder(index, index - 1)}><ArrowUp size={16} aria-hidden /></button>
                  <button type="button" className="icon-button" aria-label={'Move ' + label + ' down'} disabled={index === draft.modules.length - 1} onClick={() => reorder(index, index + 1)}><ArrowDown size={16} aria-hidden /></button>
                  <button type="button" className="icon-button" aria-label={'Remove ' + label} onClick={() => change({ modules: draft.modules.filter(item => item.type !== module.type) })}><Trash2 size={16} aria-hidden /></button>
                </div>
              </div>
              <ModuleFields module={module} stats={data.stats} update={next => change({ modules: draft.modules.map(item => item.type === next.type ? next : item) })} />
            </section>
          })}
          <div className="public-module-add">
            {availableTypes.filter(type => !draft.modules.some(module => module.type === type)).map(type =>
              <Button key={type} icon={Plus} onClick={() => change({ modules: [...draft.modules, moduleTypes[type].create()] })}>{moduleTypes[type].label}</Button>,
            )}
          </div>
        </fieldset>
      </Panel>}
      <ErrorMessage>{error}</ErrorMessage>
      <div className="public-save"><Button type="submit" variant="primary" disabled={busy || !dirty}>{busy ? 'Saving…' : 'Save changes'}</Button><p className="muted" role="status">{status}</p></div>
    </form>
    <section className="public-live" aria-label="Live preview">
      <header><h2>Live preview</h2><span className="muted">{dirty ? 'Unsaved changes' : 'Published'}</span></header>
      <ProfileContent profile={preview} preview />
    </section>
  </div>
}

export function PublicProfileManager({ student }: { student: Student }) {
  const [data, setData] = useState<ManagerData>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const url = publicProfileUrl(student.nickname)
  useEffect(() => {
    let active = true
    void api<ManagerData>('/public-profile', 'GET', undefined, student.id).then(value => {
      if (active) setData(value)
    }).catch((error: Error) => {
      if (active) setError(error.message)
    })
    return () => { active = false }
  }, [student.id, attempt])
  return <>
    <Heading title="Public profile" subtitle="Choose what people see when you share your 21ID." action={<a className="button secondary" href={'/@' + encodeURIComponent(student.nickname)} rel="noopener noreferrer" target="_blank"><ExternalLink size={17} aria-hidden />Open profile</a>} />
    <Panel className="public-address"><span className="tile-icon"><CircleUserRound size={22} aria-hidden /></span><a href={url} target="_blank" rel="noopener noreferrer">{url.replace('https://', '')}<ChevronRight size={16} aria-hidden /></a></Panel>
    {data ? <ProfileEditor student={student} data={data} /> : error ? <Panel><ErrorMessage>{error}</ErrorMessage><Button onClick={() => { setError(''); setAttempt(value => value + 1) }}>Try again</Button></Panel> : <p role="status">Loading your public profile…</p>}
  </>
}
