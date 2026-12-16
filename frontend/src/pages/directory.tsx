import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import { useT } from '../i18n'
import { Search, X } from 'lucide-react'
import { Button, Checkbox, ErrorMessage, Heading, Panel } from '../components/ui'
import { AppInvitationPreference } from './app-notification-settings'
import './directory.css'

type PublicField = 'tribe' | 'campus' | 'wave' | 'intensive' | 'level' | 'xp' | 'projects'
interface Visibility { visible: boolean; fields: PublicField[] }
interface Project { id: number; name: string | null; status: string | null; final_percentage: number | null }
interface Student { nickname: string; tribe: string | null; campus: string | null; wave: string | null; intensive: string | null; level: number | null; xp: number | null; projects: Project[] | null }
interface Page { items: Student[]; limit: number; offset: number; has_more: boolean }
const fields: { key: PublicField; label: string }[] = [{ key: 'campus', label: 'Campus' }, { key: 'tribe', label: 'Coalition' }, { key: 'wave', label: 'Wave' }, { key: 'intensive', label: 'Intensive' }, { key: 'level', label: 'Level' }, { key: 'xp', label: 'XP' }, { key: 'projects', label: 'Projects' }]
interface CampusOption { id: string; name: string }
const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
// Authoritative lists come from /school/campuses and /school/campuses/{id}/coalitions (shortName / name match directory values).
// Upstream rows are untrusted: each field is narrowed at runtime and malformed rows are dropped.
// If School 21 is unreachable the selectors degrade to free-text entry; options are never derived from the loaded page.
const campusOptions = (raw: unknown): CampusOption[] => {
  const rows: unknown = isRecord(raw) ? raw.campuses : undefined
  return Array.isArray(rows) ? rows.flatMap((row: unknown) => isRecord(row) && typeof row.id === 'string' && typeof row.shortName === 'string' ? [{ id: row.id, name: row.shortName }] : []).sort((a, b) => a.name.localeCompare(b.name)) : []
}
const coalitionNames = (raw: unknown): string[] => {
  const rows: unknown = isRecord(raw) ? raw.coalitions : undefined
  return Array.isArray(rows) ? rows.flatMap((row: unknown) => isRecord(row) && typeof row.name === 'string' ? [row.name] : []).sort((a, b) => a.localeCompare(b)) : []
}
function Combobox({ label, value, options, onChange, placeholder, disabled, hint }: { label: string; value: string; options?: string[]; onChange: (value: string) => void; placeholder: string; disabled?: boolean; hint?: string }) {
  const t = useT()
  const id = useId()
  const [text, setText] = useState(value)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  useEffect(() => setText(value), [value])
  const needle = text.trim().toLowerCase()
  const shown = (options ?? []).filter(option => option.toLowerCase().includes(needle)).slice(0, 50)
  const listId = `${id}-list`
  const commit = (next: string) => { setOpen(false); setText(next); onChange(next) }
  const expanded = Boolean(options) && open
  return <div className="directory-combo"><label htmlFor={id}>{label}</label>
    <input id={id} value={text} disabled={disabled} placeholder={placeholder} maxLength={120} autoComplete="off" role={options ? 'combobox' : undefined} aria-expanded={options ? open : undefined} aria-autocomplete={options ? 'list' : undefined} aria-controls={expanded ? listId : undefined} aria-activedescendant={expanded && shown[active] ? `${id}-opt-${active}` : undefined} aria-describedby={hint ? `${id}-hint` : undefined}
      onChange={event => { setText(event.target.value); setActive(0); setOpen(true); if (!options) onChange(event.target.value.trim()) }}
      onFocus={() => setOpen(true)}
      onBlur={() => { setOpen(false); if (options) setText(value) }}
      onKeyDown={event => {
        if (!options) return
        if (event.key === 'Escape') { if (open) event.stopPropagation(); setOpen(false); setText(value) }
        else if (event.key === 'ArrowDown') { event.preventDefault(); if (!open) setOpen(true); else setActive(index => Math.min(index + 1, shown.length - 1)) }
        else if (event.key === 'ArrowUp') { event.preventDefault(); setActive(index => Math.max(index - 1, 0)) }
        else if (event.key === 'Enter' && open) { event.preventDefault(); if (shown[active]) commit(shown[active]) }
      }} />
    {hint && <small id={`${id}-hint`} className="muted">{hint}</small>}
    {expanded && <ul id={listId} className="directory-options" role="listbox" aria-label={label}>{shown.length ? shown.map((option, index) => <li key={option} id={`${id}-opt-${index}`} role="option" aria-selected={index === active} data-active={index === active || undefined} onMouseDown={event => event.preventDefault()} onClick={() => commit(option)}>{option}</li>) : <li className="muted" aria-disabled>{t('No match')}</li>}</ul>}
  </div>
}
const message = (error: unknown) => error instanceof Error ? error.message : 'Request failed. Please try again.'

export function Directory({ account }: { account: string }) {
  const t = useT()
  const unavailable = t('Unavailable')
  const [visibility, setVisibility] = useState<Visibility>()
  const [page, setPage] = useState<Page>()
  const [query, setQuery] = useState('')
  const [request, setRequest] = useState({ q: '', campus: '', tribe: '', descending: false, offset: 0 })
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState('')
  const [preferenceError, setPreferenceError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [campuses, setCampuses] = useState<CampusOption[]>()
  const [coalitions, setCoalitions] = useState<string[]>()
  const [coalitionsFailed, setCoalitionsFailed] = useState(false)
  const [draft, setDraft] = useState({ campus: '', tribe: '' })
  const operation = useRef(false)
  useEffect(() => {
    let active = true
    void api<unknown>('/school/campuses', 'GET', undefined, account).then(value => { if (active) setCampuses(campusOptions(value)) }).catch(() => { if (active) setCampuses(undefined) })
    return () => { active = false }
  }, [account])
  const campusId = campuses?.find(option => option.name === draft.campus)?.id
  useEffect(() => {
    let active = true
    setCoalitions(undefined)
    setCoalitionsFailed(false)
    if (campusId) void api<unknown>(`/school/campuses/${campusId}/coalitions?limit=100`, 'GET', undefined, account).then(value => { if (active) setCoalitions(coalitionNames(value)) }).catch(() => { if (active) setCoalitionsFailed(true) })
    return () => { active = false }
  }, [account, campusId])
  useEffect(() => {
    let active = true
    setVisibility(undefined)
    setPreferenceError('')
    void api<Visibility>('/directory/visibility', 'GET', undefined, account).then(value => { if (active) setVisibility(value) }).catch(error => { if (active) setPreferenceError(message(error)) })
    return () => { active = false }
  }, [account, attempt])
  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    setPage(undefined)
    const params = new URLSearchParams({ q: request.q, sort: request.descending ? '-nickname' : 'nickname', limit: '20', offset: String(request.offset) })
    if (request.campus) params.set('campus', request.campus)
    if (request.tribe) params.set('tribe', request.tribe)
    void api<Page>(`/directory?${params}`, 'GET', undefined, account).then(value => { if (active) setPage(value) }).catch(error => { if (active) setError(message(error)) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [account, request, attempt])
  async function save(next: Visibility) {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setPreferenceError('')
    try {
      setVisibility(await api<Visibility>('/directory/visibility', 'PATCH', next, account))
      setRequest(previous => ({ ...previous, offset: 0 }))
    } catch (error) { setPreferenceError(message(error)) }
    finally { operation.current = false; setBusy(false) }
  }
  async function refresh(resource: 'profile' | 'projects' | 'coalition') {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setPreferenceError('')
    try {
      await api<Student>(`/directory/refresh?resource=${resource}`, 'POST', undefined, account)
      setRequest(previous => ({ ...previous, offset: 0 }))
    } catch (error) { setPreferenceError(message(error)) }
    finally { operation.current = false; setBusy(false) }
  }
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setRequest(previous => ({ ...previous, q: query.trim(), campus: draft.campus.trim(), tribe: draft.tribe.trim(), offset: 0 }))
  }
  function clear(patch: Partial<typeof request>) {
    const next = { ...request, ...patch, offset: 0 }
    setRequest(next); setQuery(next.q); setDraft({ campus: next.campus, tribe: next.tribe })
  }
  return <>
    <Heading title={t('Directory')} subtitle={t('Browse students who opted in and manage what you share.')} />
    <Panel title={t('Student directory')} className="directory-panel">
    <p className="muted">{t('Browse students who explicitly opted in. Missing or private information is shown as unavailable; chat memberships are never shared.')}</p>
    <p className="muted">{t('Need one exact @username or school login?')} <a href="/peers">{t('Use exact peer lookup')}</a></p>
    <form className="directory-search" role="search" onSubmit={search}>
      <div className="directory-searchbar"><Search size={18} aria-hidden /><input aria-label={t('School login prefix')} value={query} onChange={event => setQuery(event.target.value)} maxLength={8} pattern="[A-Za-z]{1,8}" autoCapitalize="none" autoComplete="off" spellCheck={false} placeholder={t('Search by login prefix')} /><Button type="submit" variant="primary" disabled={loading}>{t('Find')}</Button></div>
      <div className="directory-filters">
        <Combobox label={t('Campus')} value={draft.campus} options={campuses?.map(option => option.name)} placeholder={t('All campuses')} onChange={value => setDraft(previous => previous.campus === value ? previous : { campus: value, tribe: '' })} />
        <Combobox label={t('Coalition')} value={draft.tribe} options={campusId && !coalitionsFailed ? coalitions : undefined} disabled={Boolean(campusId) && !coalitions && !coalitionsFailed} hint={campusId && coalitionsFailed ? t('Coalition list unavailable; type the name instead.') : undefined} placeholder={campusId ? t('All coalitions') : t('Coalition name')} onChange={value => setDraft(previous => ({ ...previous, tribe: value }))} />
      </div>
      {(request.q || request.campus || request.tribe) && <div className="directory-active peer-chips" aria-label={t('Active filters')}>{([['q', 'Login', request.q], ['campus', 'Campus', request.campus], ['tribe', 'Coalition', request.tribe]] as const).filter(item => item[2]).map(([key, name, value]) => <button type="button" className="chip" key={key} aria-label={t('Remove {name} filter {value}', { name: t(name), value })} onClick={() => clear({ [key]: '', ...(key === 'campus' ? { tribe: '' } : {}) })}>{t(name)}: {value} <X size={12} aria-hidden /></button>)}<button type="button" className="button" onClick={() => clear({ q: '', campus: '', tribe: '' })}>{t('Reset filters')}</button></div>}
    </form>
    <ErrorMessage>{error}</ErrorMessage>
    {error && <Button onClick={() => setAttempt(value => value + 1)}>{t('Retry directory')}</Button>}
    {loading && <p role="status">{t('Loading directory…')}</p>}
    {page && <><p className="muted" role="status">{page.items.length ? t('Showing {from}–{to} opted-in students', { from: page.offset + 1, to: page.offset + page.items.length }) : request.q || request.campus || request.tribe ? t('No opted-in students match these filters. Try a shorter login prefix or reset the filters.') : t('No students have opted in yet.')}</p>
      <div className="directory-scroll" role="region" aria-label={t('Student directory table')} tabIndex={0}><table className="directory-table"><caption>{t('Opt-in student directory')}</caption><thead><tr><th scope="col" aria-sort={request.descending ? 'descending' : 'ascending'}><button type="button" className="button" onClick={() => setRequest(previous => ({ ...previous, descending: !previous.descending, offset: 0 }))}>{t('Login')} {request.descending ? '↓' : '↑'}</button></th>{fields.map(field => <th scope="col" key={field.key}>{t(field.label)}</th>)}</tr></thead><tbody>{page.items.map(student => <tr key={student.nickname}><th scope="row">{student.nickname}</th><td>{student.campus ?? unavailable}</td><td>{student.tribe ?? unavailable}</td><td>{student.wave ?? unavailable}</td><td>{student.intensive ?? unavailable}</td><td>{student.level ?? unavailable}</td><td>{student.xp?.toLocaleString() ?? unavailable}</td><td>{student.projects === null ? unavailable : student.projects.length === 0 ? t('No projects') : <details><summary>{t('{count} projects', { count: student.projects.length })}</summary><ul>{student.projects.map(project => <li key={project.id}>{project.name ?? t('Project {id}', { id: project.id })} · {project.status ?? unavailable} · {project.final_percentage === null ? unavailable : `${project.final_percentage}%`}</li>)}</ul></details>}</td></tr>)}</tbody></table></div>
      <nav className="directory-pagination" aria-label={t('Directory pages')}><Button disabled={page.offset === 0} onClick={() => setRequest(previous => ({ ...previous, offset: Math.max(0, previous.offset - 20) }))}>{t('Previous')}</Button><Button disabled={!page.has_more || page.offset >= 10000} onClick={() => setRequest(previous => ({ ...previous, offset: previous.offset + 20 }))}>{t('Next')}</Button></nav></>}
    </Panel>
    <Panel title={t('Your directory settings')} className="directory-panel">
    <fieldset className="directory-consent" disabled={!visibility || busy}>
      <legend>{t('Your directory privacy')}</legend>
      <Checkbox checked={visibility?.visible ?? false} onChange={event => { if (visibility) void save({ ...visibility, visible: event.currentTarget.checked }) }}>{t('I consent to listing my school login in the student directory')}</Checkbox>
      <p className="muted">{t('This is separate from exact peer lookup. Uncheck to revoke consent and remove your listing. Choose which additional fields to share below.')}</p>
      <div className="directory-fields">{fields.map(field => <Checkbox key={field.key} checked={visibility?.fields.includes(field.key) ?? false} onChange={event => { if (visibility) void save({ ...visibility, fields: event.currentTarget.checked ? [...visibility.fields, field.key] : visibility.fields.filter(key => key !== field.key) }) }}>{t(field.label)}</Checkbox>)}</div>
      <div className="directory-actions"><Button onClick={() => { void refresh('profile') }}>{t('Refresh profile')}</Button><Button onClick={() => { void refresh('coalition') }}>{t('Refresh coalition')}</Button><Button onClick={() => { void refresh('projects') }}>{t('Refresh projects')}</Button></div>
    </fieldset>
    <ErrorMessage>{preferenceError}</ErrorMessage>
    {busy && <p role="status">{t('Saving directory information…')}</p>}
    {!visibility && !preferenceError && <p role="status">{t('Loading privacy preferences…')}</p>}
    {preferenceError && <Button onClick={() => setAttempt(value => value + 1)} disabled={busy}>{t('Retry loading')}</Button>}
    </Panel>
    <AppInvitationPreference key={account} account={account} />
  </>
}
