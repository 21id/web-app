import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import { Button, Checkbox, ErrorMessage, Heading, Panel } from '../components/ui'
import { AppInvitationPreference } from './app-notification-settings'
import './directory.css'

type PublicField = 'tribe' | 'campus' | 'wave' | 'intensive' | 'level' | 'xp' | 'projects'
interface Visibility { visible: boolean; fields: PublicField[] }
interface Project { id: number; name: string | null; status: string | null; final_percentage: number | null }
interface Student { nickname: string; tribe: string | null; campus: string | null; wave: string | null; intensive: string | null; level: number | null; xp: number | null; projects: Project[] | null }
interface Page { items: Student[]; limit: number; offset: number; has_more: boolean }
const fields: { key: PublicField; label: string }[] = [{ key: 'campus', label: 'Campus' }, { key: 'tribe', label: 'Coalition' }, { key: 'wave', label: 'Wave' }, { key: 'intensive', label: 'Intensive' }, { key: 'level', label: 'Level' }, { key: 'xp', label: 'XP' }, { key: 'projects', label: 'Projects' }]
const unavailable = 'Unavailable'
const message = (error: unknown) => error instanceof Error ? error.message : 'Request failed. Please try again.'

export function Directory({ account }: { account: string }) {
  const [visibility, setVisibility] = useState<Visibility>()
  const [page, setPage] = useState<Page>()
  const [query, setQuery] = useState('')
  const [campus, setCampus] = useState('')
  const [tribe, setTribe] = useState('')
  const [request, setRequest] = useState({ q: '', campus: '', tribe: '', descending: false, offset: 0 })
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState('')
  const [preferenceError, setPreferenceError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const operation = useRef(false)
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
    setRequest(previous => ({ ...previous, q: query.trim(), campus: campus.trim(), tribe: tribe.trim(), offset: 0 }))
  }
  return <>
    <Heading title="Directory" subtitle="Browse students who opted in and manage what you share." />
    <Panel title="Student directory" className="directory-panel">
    <p className="muted">Browse students who explicitly opted in. Missing or private information is shown as unavailable; chat memberships are never shared.</p>
    <form className="directory-search" onSubmit={search}>
      <label>School login prefix<input value={query} onChange={event => setQuery(event.target.value)} maxLength={8} pattern="[A-Za-z]{1,8}" autoCapitalize="none" autoComplete="off" spellCheck={false} placeholder="Login" /></label>
      <label>Campus<input value={campus} onChange={event => setCampus(event.target.value)} maxLength={120} placeholder="All campuses" /></label>
      <label>Coalition<input value={tribe} onChange={event => setTribe(event.target.value)} maxLength={120} placeholder="All coalitions" /></label>
      <Button type="submit" disabled={loading}>Search directory</Button>
    </form>
    <ErrorMessage>{error}</ErrorMessage>
    {error && <Button onClick={() => setAttempt(value => value + 1)}>Retry directory</Button>}
    {loading && <p role="status">Loading directory…</p>}
    {page && <><p className="muted" role="status">{page.items.length ? `Showing ${page.offset + 1}–${page.offset + page.items.length} opted-in students` : 'No opted-in students match these filters.'}</p>
      <div className="directory-scroll" role="region" aria-label="Student directory table" tabIndex={0}><table className="directory-table"><caption>Opt-in student directory</caption><thead><tr><th scope="col" aria-sort={request.descending ? 'descending' : 'ascending'}><button type="button" className="button" onClick={() => setRequest(previous => ({ ...previous, descending: !previous.descending, offset: 0 }))}>Login {request.descending ? '↓' : '↑'}</button></th>{fields.map(field => <th scope="col" key={field.key}>{field.label}</th>)}</tr></thead><tbody>{page.items.map(student => <tr key={student.nickname}><th scope="row">{student.nickname}</th><td>{student.campus ?? unavailable}</td><td>{student.tribe ?? unavailable}</td><td>{student.wave ?? unavailable}</td><td>{student.intensive ?? unavailable}</td><td>{student.level ?? unavailable}</td><td>{student.xp?.toLocaleString() ?? unavailable}</td><td>{student.projects === null ? unavailable : student.projects.length === 0 ? 'No projects' : <details><summary>{student.projects.length} projects</summary><ul>{student.projects.map(project => <li key={project.id}>{project.name ?? `Project ${project.id}`} · {project.status ?? unavailable} · {project.final_percentage === null ? unavailable : `${project.final_percentage}%`}</li>)}</ul></details>}</td></tr>)}</tbody></table></div>
      <nav className="directory-pagination" aria-label="Directory pages"><Button disabled={page.offset === 0} onClick={() => setRequest(previous => ({ ...previous, offset: Math.max(0, previous.offset - 20) }))}>Previous</Button><Button disabled={!page.has_more || page.offset >= 10000} onClick={() => setRequest(previous => ({ ...previous, offset: previous.offset + 20 }))}>Next</Button></nav></>}
    </Panel>
    <Panel title="Your directory settings" className="directory-panel">
    <fieldset className="directory-consent" disabled={!visibility || busy}>
      <legend>Your directory privacy</legend>
      <Checkbox checked={visibility?.visible ?? false} onChange={event => { if (visibility) void save({ ...visibility, visible: event.currentTarget.checked }) }}>I consent to listing my school login in the student directory</Checkbox>
      <p className="muted">This is separate from exact peer lookup. Uncheck to revoke consent and remove your listing. Choose which additional fields to share below.</p>
      <div className="directory-fields">{fields.map(field => <Checkbox key={field.key} checked={visibility?.fields.includes(field.key) ?? false} onChange={event => { if (visibility) void save({ ...visibility, fields: event.currentTarget.checked ? [...visibility.fields, field.key] : visibility.fields.filter(key => key !== field.key) }) }}>{field.label}</Checkbox>)}</div>
      <div className="directory-actions"><Button onClick={() => { void refresh('profile') }}>Refresh profile</Button><Button onClick={() => { void refresh('coalition') }}>Refresh coalition</Button><Button onClick={() => { void refresh('projects') }}>Refresh projects</Button></div>
    </fieldset>
    <ErrorMessage>{preferenceError}</ErrorMessage>
    {busy && <p role="status">Saving directory information…</p>}
    {!visibility && !preferenceError && <p role="status">Loading privacy preferences…</p>}
    {preferenceError && <Button onClick={() => setAttempt(value => value + 1)} disabled={busy}>Retry loading</Button>}
    </Panel>
    <AppInvitationPreference key={account} account={account} />
  </>
}
