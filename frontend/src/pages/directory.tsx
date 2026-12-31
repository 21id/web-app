import { useEffect, useState } from 'react'
import { ChevronRight, Search, UsersRound } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import { Avatar, Button, Empty, ErrorMessage, Heading } from '../components/ui'
import { useCursorList, useDebounced } from '../use-cursor-list'
import { FilterSelect as Select } from '../components/filter-select'
import { CommunitiesHub } from './communities-hub'
import './directory.css'

export interface StudentRow { nickname: string; photo_url: string | null; campus: string | null; wave: string | null; parallel: string | null; tribe: string | null }
type Facet = { value: string; count: number }
interface Facets { campuses: Facet[]; waves: Facet[]; tribes: Facet[] }

const filterKeys = ['q', 'campus', 'wave', 'tribe', 'parallel'] as const
export type Filters = Record<typeof filterKeys[number], string>
export const parallelNames: Record<string, string> = { intensive: 'Intensive', core: 'Core program' }

export function readFilters(search: string): Filters {
  const params = new URLSearchParams(search)
  return Object.fromEntries(filterKeys.map(key => [key, params.get(key) ?? ''])) as Filters
}

export function filterQuery(filters: Filters, after?: string): string {
  const params = new URLSearchParams()
  for (const key of filterKeys) if (filters[key].trim()) params.set(key, filters[key].trim())
  if (after) params.set('after', after)
  return params.toString()
}

export function StudentRows({ students }: { students: StudentRow[] }) {
  const t = useT()
  return <ul className="student-rows">{students.map(student => <li key={student.nickname}>
    <a href={`/students/${encodeURIComponent(student.nickname)}`}>
      <Avatar url={student.photo_url ?? undefined} nickname={student.nickname} />
      <span><strong>{student.nickname}</strong><small>{[student.campus, student.wave, student.tribe, student.parallel && t(parallelNames[student.parallel] ?? student.parallel)].filter(Boolean).join(' · ')}</small></span>
      <ChevronRight size={18} aria-hidden />
    </a>
  </li>)}</ul>
}

function Students({ account }: { account: string }) {
  const t = useT()
  const [filters, setFilters] = useState(() => readFilters(location.search))
  const [facets, setFacets] = useState<Facets>()
  const query = filterQuery(filters)
  const settled = useDebounced(filters.q)
  const request = filterQuery({ ...filters, q: settled })
  const list = useCursorList<StudentRow>('/directory', `${request}${request ? '&' : ''}limit=20`, account)

  useEffect(() => {
    let active = true
    // Filters still work from the address bar when the lists are unavailable.
    void api<Facets>('/directory/facets', 'GET', undefined, account).then(value => { if (active) setFacets(value) }).catch(() => undefined)
    return () => { active = false }
  }, [account])

  useEffect(() => {
    history.replaceState(null, '', `${location.pathname}${query ? `?${query}` : ''}${location.hash}`)
  }, [query])

  const set = (key: keyof Filters) => (value: string) => setFilters(previous => ({ ...previous, [key]: value }))
  const options = (rows?: Facet[]) => (rows ?? []).map(row => ({ value: row.value, label: `${row.value} (${row.count})` }))
  return <>
    <form className="directory-search" role="search" onSubmit={event => event.preventDefault()}>
      <div className="directory-searchbar"><Search size={18} aria-hidden /><input type="search" aria-label={t('Nickname, @username or Telegram ID')} placeholder={t('Nickname, @username or Telegram ID')} value={filters.q} onChange={event => set('q')(event.target.value)} maxLength={32} autoCapitalize="none" autoComplete="off" spellCheck={false} /></div>
      <div className="directory-filters">
        <Select label={t('Campus')} all={t('All')} value={filters.campus} options={options(facets?.campuses)} onChange={set('campus')} />
        <Select label={t('Wave')} all={t('All')} value={filters.wave} options={options(facets?.waves)} onChange={set('wave')} />
        <Select label={t('Tribe')} all={t('All')} value={filters.tribe} options={options(facets?.tribes)} onChange={set('tribe')} />
        <Select label={t('Program')} all={t('All')} value={filters.parallel} options={Object.entries(parallelNames).map(([value, label]) => ({ value, label: t(label) }))} onChange={set('parallel')} />
      </div>
      {query && <button type="button" className="text-button" onClick={() => setFilters(readFilters(''))}>{t('Reset filters')}</button>}
    </form>
    <ErrorMessage>{t(list.error)}</ErrorMessage>
    {list.error ? <Button onClick={list.retry}>{t('Retry')}</Button> : !list.items && <p role="status" className="muted">{t('Searching…')}</p>}
    {list.items && (list.items.length ? <StudentRows students={list.items} /> : <Empty icon={UsersRound} title={t('No students found')}>{t('Try another nickname or reset the filters.')}</Empty>)}
    {list.next && <Button className="directory-more" disabled={list.loadingMore} onClick={list.more}>{t('Show more')}</Button>}
  </>
}

export function SearchPage({ account, communities = false }: { account: string; communities?: boolean }) {
  const t = useT()
  const [tab, setTab] = useState<'students' | 'communities'>(() => communities || new URLSearchParams(location.search).get('tab') === 'communities' ? 'communities' : 'students')
  function open(next: typeof tab) {
    if (next === tab) return
    history.replaceState(null, '', `${next === 'communities' ? '/communities' : '/search'}${location.hash}`)
    setTab(next)
  }
  return <div className="search-page">
    <Heading title={t('Search')} />
    <div className="search-tabs" role="group" aria-label={t('Search')}>
      <button type="button" aria-pressed={tab === 'students'} onClick={() => open('students')}>{t('Students')}</button>
      <button type="button" aria-pressed={tab === 'communities'} onClick={() => open('communities')}>{t('Communities')}</button>
    </div>
    {tab === 'students' ? <Students account={account} /> : <CommunitiesHub account={account} />}
  </div>
}
