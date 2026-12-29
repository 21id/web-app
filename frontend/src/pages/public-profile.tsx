import { useEffect, useRef, useState } from 'react'
import type { FormEvent, PointerEvent } from 'react'
import { ArrowDown, ArrowUp, ArrowUpRight, BadgeCheck, BriefcaseBusiness, CircleUserRound, ExternalLink, FileText, GripVertical, Link2, LockKeyhole, MapPin, Plus, Trash2 } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import type { Student } from '../api'
import { Avatar, Brand, Button, Checkbox, ErrorMessage, Panel, Row, useTitle } from '../components/ui'
import './public-profile.css'

type Link = { title: string; url: string }
type PortfolioItem = Link & { description: string }
export type Module = { type: 'social'; entries: Link[] } | { type: 'portfolio'; entries: PortfolioItem[] } | { type: 'resume'; summary: string; link: Link | null } | { type: 'stats' }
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

export function PublicModule({ module, stats, preview }: { module: Module; stats?: Stats; preview: boolean }) {
  const t = useT()
  const { label: sourceLabel, icon: Icon } = moduleTypes[module.type]
  const label = t(sourceLabel)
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
      {stats.campus && <div><dt>{t('Campus')}</dt><dd>{stats.campus}</dd></div>}
      {stats.wave && <div><dt>{t('Wave')}</dt><dd>{stats.wave}</dd></div>}
      <div><dt>{t('Approved 21ID apps')}</dt><dd>{stats.projects}</dd></div>
    </dl>}
  </section>
}

function ProfileContent({ profile, preview = false }: { profile: PublicData; preview?: boolean }) {
  const t = useT()
  const Title = preview ? 'h3' : 'h1'
  return <article className="public-profile">
    <header className="public-identity">
      <span className="public-brand"><Brand /></span>
      <Avatar url={profile.photo_url} nickname={profile.nickname} />
      <Title>{profile.name?.trim() || profile.nickname}</Title>
      {profile.name?.trim() && <p>@{profile.nickname}</p>}
      <span className="chip verified"><BadgeCheck size={15} aria-hidden />{t('Verified School 21 student')}</span>
    </header>
    {profile.modules?.map(module => <PublicModule key={module.type} module={module} stats={profile.stats} preview={preview} />)}
  </article>
}

export function PublicProfile({ id }: { id: string }) {
  const t = useT()
  const [profile, setProfile] = useState<PublicData>()
  const [error, setError] = useState(id ? '' : t('This profile link is invalid.'))
  useTitle(profile ? profile.name?.trim() || profile.nickname : error ? t('Profile unavailable') : '')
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
    {error ? <><h1>{t('Profile unavailable')}</h1><ErrorMessage>{t(error)}</ErrorMessage></> : <p role="status">{t('Loading profile…')}</p>}
  </div></main>
}

function LinkFields({ link, label, placeholder, required = true, onChange }: { link: Link; label: string; placeholder?: string; required?: boolean; onChange: (link: Link) => void }) {
  const t = useT()
  return <div className="field-grid public-link-fields">
    <label>{label}<input value={link.title} maxLength={80} placeholder={placeholder} onChange={event => onChange({ ...link, title: event.target.value })} /></label>
    <label>{t('HTTPS URL')}<input type="url" value={link.url} maxLength={2083} placeholder="https://example.org" required={required} onChange={event => onChange({ ...link, url: event.target.value })} /></label>
  </div>
}

function ModuleFields({ module, update, stats }: { module: Module; update: (module: Module) => void; stats: Stats }) {
  const t = useT()
  if (module.type === 'stats') return <p className="muted">{t('Shows your campus, wave and approved 21ID applications.')} {t('{count} approved apps', { count: stats.projects })}.</p>
  if (module.type === 'resume') return <>
    <label>{t('Summary')}<textarea value={module.summary} rows={4} maxLength={500} placeholder={t('Experience, skills or what you’re looking for')} onChange={event => update({ ...module, summary: event.target.value })} /></label>
    <LinkFields link={module.link ?? { title: '', url: '' }} label={t('Résumé link label')} placeholder={t('Read my résumé')} required={false} onChange={link => update({ ...module, link })} />
  </>
  return <>
    {module.entries.map((entry, index) => <div className="public-entry" key={index}>
      <LinkFields link={entry} label={module.type === 'portfolio' ? t('Project title') : t('Link label')} placeholder={module.type === 'portfolio' ? t('My project') : 'GitHub'} onChange={link => {
        if (module.type === 'portfolio') update({ ...module, entries: module.entries.map((item, i) => i === index ? { ...item, ...link } : item) })
        else update({ ...module, entries: module.entries.map((item, i) => i === index ? link : item) })
      }} />
      {module.type === 'portfolio' && <label>{t('Description')}<textarea value={module.entries[index].description} rows={2} maxLength={500} onChange={event => update({ ...module, entries: module.entries.map((item, i) => i === index ? { ...item, description: event.target.value } : item) })} /></label>}
      <Button icon={Trash2} onClick={() => {
        if (module.type === 'portfolio') update({ ...module, entries: module.entries.filter((_, i) => i !== index) })
        else update({ ...module, entries: module.entries.filter((_, i) => i !== index) })
      }}>{module.type === 'portfolio' ? t('Remove project') : t('Remove link')}</Button>
    </div>)}
    <Button icon={Plus} disabled={module.entries.length >= 12} onClick={() => {
      const entry = { title: '', url: '' }
      if (module.type === 'portfolio') update({ ...module, entries: [...module.entries, { ...entry, description: '' }] })
      else update({ ...module, entries: [...module.entries, entry] })
    }}>{module.type === 'portfolio' ? t('Add project') : t('Add link')}</Button>
  </>
}

function ProfileEditor({ student, data, published }: { student: Student; data: ManagerData; published: (value: boolean) => void }) {
  const t = useT()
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
    name: draft.show_name ? [student.name, student.surname].filter(Boolean).join(' ') : '',
    photo_url: draft.show_photo ? student.photo_url : '',
    modules: draft.modules,
    stats: data.stats,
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
    setStatus(t('{label} moved to position {position}.', { label: t(moduleTypes[module.type].label), position: to + 1 }))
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
      setError(t('Use HTTPS links without usernames or passwords.'))
      return
    }
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const result = await api<ProfileSettings>('/public-profile', 'PATCH', settings, student.id)
      setSaved(result)
      setDraft(result)
      published(result.enabled)
      setStatus(t('Public profile saved.'))
    } catch (error) {
      setError(error instanceof Error ? error.message : t('Could not save your public profile.'))
    } finally {
      setBusy(false)
    }
  }

  return <div className="public-editor-layout">
    <form className="public-editor form" onSubmit={submit}>
      <Panel title={t('Visibility')}>
        <div className="public-visibility">
          <Checkbox checked={draft.enabled} disabled={busy} onChange={event => change({ enabled: event.target.checked })}>{t('Publish my profile')}</Checkbox>
          <p className="muted">{t('While this is off, your link and the QR on your card open nothing. Your layout is kept for later.')}</p>
          {draft.enabled && <div className="public-identity-settings">
            <Checkbox checked={draft.show_name} disabled={busy} onChange={event => change({ show_name: event.target.checked })}>{t('Show my name')}</Checkbox>
            <Checkbox checked={draft.show_photo} disabled={busy} onChange={event => change({ show_photo: event.target.checked })}>{t('Show my profile photo')}</Checkbox>
          </div>}
        </div>
      </Panel>
      {draft.enabled && <Panel title={t('Profile modules')}>
        <p className="muted public-module-help">{t('Drag modules to reorder them, or use the arrow buttons.')}</p>
        <fieldset className="public-module-list" disabled={busy}>
          {draft.modules.map((module, index) => {
            const { label: sourceLabel, icon: Icon } = moduleTypes[module.type]
            const label = t(sourceLabel)
            return <section key={module.type} className="public-module-editor" data-profile-module={index} data-drop-target={dropTarget === index || undefined}>
              <div className="public-module-heading">
                <button type="button" className="icon-button public-drag-handle" aria-label={t('Drag {label} to reorder', { label })} tabIndex={-1}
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
                  <button type="button" className="icon-button" aria-label={t('Move {label} up', { label })} disabled={index === 0} onClick={() => reorder(index, index - 1)}><ArrowUp size={16} aria-hidden /></button>
                  <button type="button" className="icon-button" aria-label={t('Move {label} down', { label })} disabled={index === draft.modules.length - 1} onClick={() => reorder(index, index + 1)}><ArrowDown size={16} aria-hidden /></button>
                  <button type="button" className="icon-button" aria-label={t('Remove {label}', { label })} onClick={() => change({ modules: draft.modules.filter(item => item.type !== module.type) })}><Trash2 size={16} aria-hidden /></button>
                </div>
              </div>
              <ModuleFields module={module} stats={data.stats} update={next => change({ modules: draft.modules.map(item => item.type === next.type ? next : item) })} />
            </section>
          })}
          <div className="public-module-add">
            {availableTypes.filter(type => !draft.modules.some(module => module.type === type)).map(type =>
              <Button key={type} icon={Plus} onClick={() => change({ modules: [...draft.modules, moduleTypes[type].create()] })}>{t(moduleTypes[type].label)}</Button>,
            )}
          </div>
        </fieldset>
      </Panel>}
      <ErrorMessage>{error}</ErrorMessage>
      <div className="public-save"><Button type="submit" variant="primary" disabled={busy || !dirty}>{busy ? t('Saving…') : t('Save changes')}</Button><p className="muted" role="status">{status}</p></div>
    </form>
    <section className="public-live" aria-label={t('Live preview')}><header><h2>{t('Live preview')}</h2><span className="muted">{dirty ? t('Unsaved changes') : saved.enabled ? t('Published') : t('Not published')}</span></header>
      {draft.enabled ? <ProfileContent profile={preview} preview />
        : <div className="public-profile"><div className="public-identity public-closed"><LockKeyhole size={26} aria-hidden /><strong>{t('Nobody can open this page yet.')}</strong><p>{t('People see “Profile not found” until you publish it.')}</p></div></div>}
    </section>
  </div>
}

export function PublicProfileManager({ student }: { student: Student }) {
  const t = useT()
  const [data, setData] = useState<ManagerData>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const url = publicProfileUrl(student.nickname)
  const [published, setPublished] = useState<boolean>()
  useEffect(() => {
    let active = true
    void api<ManagerData>('/public-profile', 'GET', undefined, student.id).then(value => {
      if (active) setData(value)
    }).catch((error: Error) => {
      if (active) setError(error.message)
    })
    return () => { active = false }
  }, [student.id, attempt])
  const isOpen = published ?? data?.settings.enabled ?? false
  return <>
    <Panel><ul className="item-list">
      <Row icon={CircleUserRound} title={t('Public profile')} detail={isOpen ? <a href={url} target="_blank" rel="noopener noreferrer">{url.replace('https://', '')}</a> : url.replace('https://', '')}>
        {isOpen ? <a className="button secondary" href={'/@' + encodeURIComponent(student.nickname)} rel="noopener noreferrer" target="_blank"><ExternalLink size={17} aria-hidden />{t('Open profile')}</a>
          : data && <span className="chip">{t('Not published')}</span>}
      </Row>
    </ul></Panel>
    {data ? <ProfileEditor student={student} data={data} published={setPublished} /> : error ? <Panel><ErrorMessage>{error}</ErrorMessage><Button onClick={() => { setError(''); setAttempt(value => value + 1) }}>{t('Try again')}</Button></Panel> : <p role="status">{t('Loading your public profile…')}</p>}
  </>
}
