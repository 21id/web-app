import { useEffect, useState } from 'react'
import { ExternalLink, Search, Settings } from 'lucide-react'
import { api } from '../api'
import { Button, ErrorMessage } from '../components/ui'
import { FilterSelect } from '../components/filter-select'
import { useLocale, useT } from '../i18n'
import type { Locale } from '../i18n'
import { useCursorList, useDebounced } from '../use-cursor-list'
import { linkKind, PrivateLink } from './communities-link'
import { CommunityLogo } from './communities-logo'
import { VisibilityChip } from './communities-publication'
import type { Publication } from './communities-publication'
import { SuggestCommunity } from './suggest-community'
import './communities-hub.css'

type Names = Partial<Record<Locale, string>> | null
export interface Community extends Pick<Publication, 'visibility' | 'link' | 'url' | 'logo_url'> { id: string; title: string; description?: string; category?: string | null; names?: Names; campuses?: string[] | null }
/** A row of /peers/useful, the source of the filter options. */
export interface Group { category: string; names?: Names; kind?: string | null; chats: { campuses?: string[] | null }[] }
interface Chat { id: string; title: string }

const communityKeys = ['q', 'category', 'campus'] as const
type CommunityFilters = Record<typeof communityKeys[number], string>

export function readCommunityFilters(search: string): CommunityFilters {
  const params = new URLSearchParams(search)
  return Object.fromEntries(communityKeys.map(key => [key, params.get(key) ?? ''])) as CommunityFilters
}

export function communityQuery(filters: CommunityFilters): string {
  const params = new URLSearchParams()
  for (const key of communityKeys) if (filters[key].trim()) params.set(key, filters[key].trim())
  return params.toString()
}

export function categoryName(category: string, names: Names | undefined, locale: Locale): string {
  return names?.[locale] || (locale === 'uz_new' && names?.uz) || category
}

export function filterOptions(groups: Group[], locale: Locale) {
  // Campus groups filter by campus; the catch-all group has no category the search could match.
  const categories = new Map(groups.filter(group => group.kind !== 'campus' && group.kind !== 'other').map(group => [group.category, categoryName(group.category, group.names, locale)]))
  const campuses = [...new Set(groups.flatMap(group => group.chats.flatMap(chat => chat.campuses ?? [])))].sort()
  return {
    categories: [...categories].map(([value, label]) => ({ value, label })),
    campuses: campuses.map(value => ({ value, label: value })),
  }
}

export function CommunityRows({ communities, mine, account }: { communities: Community[]; mine: ReadonlySet<string>; account: string }) {
  const t = useT()
  const { locale } = useLocale()
  return <ul className="hub-list">{communities.map(chat => {
    const tags = [chat.category && categoryName(chat.category, chat.names, locale), ...(chat.campuses ?? [])].filter(Boolean)
    return <li className="hub-row" key={chat.id}>
      <CommunityLogo title={chat.title} url={chat.logo_url} category={chat.category} />
      <span className="hub-text"><strong>{chat.title}</strong>{chat.description && <span className="hub-description">{chat.description}</span>}{tags.length > 0 && <small>{tags.join(' · ')}</small>}{(mine.has(chat.id) || chat.visibility === 'private') && <span className="hub-chips">{mine.has(chat.id) && <span className="chip hub-mine">{t('Your chat')}</span>}{chat.visibility === 'private' && <VisibilityChip visibility="private" />}</span>}</span>
      {linkKind(chat.url) === 'username' ? <a className="button" href={chat.url!} target="_blank" rel="noopener noreferrer" aria-label={t('Open {title}', { title: chat.title })}>{t('Open')} <ExternalLink size={13} aria-hidden /></a>
        : chat.link === 'open' ? <PrivateLink community={chat.id} title={chat.title} account={account} />
          : chat.link === 'request' && <small className="hub-restricted">{t('Link for members only')}</small>}
    </li>
  })}</ul>
}

export function CommunitiesHub({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const [filters, setFilters] = useState(() => readCommunityFilters(location.search))
  const [groups, setGroups] = useState<Group[]>([])
  const [mine, setMine] = useState<Chat[]>([])
  const query = communityQuery(filters)
  const settled = useDebounced(filters.q)
  const list = useCursorList<Community>('/communities/search', communityQuery({ ...filters, q: settled }), account)

  useEffect(() => {
    let active = true
    // Without these the search still works: only the filter options and the "your chat" marks are missing.
    void api<Group[]>('/peers/useful', 'GET', undefined, account).then(value => { if (active) setGroups(value) }).catch(() => undefined)
    void api<Chat[]>('/peers/chats', 'GET', undefined, account).then(value => { if (active) setMine(value) }).catch(() => undefined)
    return () => { active = false }
  }, [account])

  useEffect(() => {
    history.replaceState(null, '', `${location.pathname}${query ? `?${query}` : ''}${location.hash}`)
  }, [query])

  const set = (key: keyof CommunityFilters) => (value: string) => setFilters(previous => ({ ...previous, [key]: value }))
  const options = filterOptions(groups, locale)
  const own = new Set(mine.map(chat => chat.id))

  return <section className="hub">
    <form className="directory-search" role="search" onSubmit={event => event.preventDefault()}>
      <div className="directory-searchbar"><Search size={18} aria-hidden /><input type="search" aria-label={t('Search chats')} placeholder={t('Search chats')} value={filters.q} onChange={event => set('q')(event.target.value)} maxLength={80} autoComplete="off" /></div>
      <div className="directory-filters hub-filters">
        <FilterSelect label={t('Category')} all={t('All')} value={filters.category} options={options.categories} onChange={set('category')} />
        <FilterSelect label={t('Campus')} all={t('All')} value={filters.campus} options={options.campuses} onChange={set('campus')} />
      </div>
      {query && <button type="button" className="text-button" onClick={() => setFilters(readCommunityFilters(''))}>{t('Reset filters')}</button>}
    </form>
    {mine.length > 0 && <details className="hub-own"><summary>{t('My chats')} ({mine.length})</summary><ul>{mine.map(chat => <li key={chat.id}>{chat.title}</li>)}</ul></details>}
    <ErrorMessage>{t(list.error)}</ErrorMessage>
    {list.error ? <Button onClick={list.retry}>{t('Retry')}</Button> : !list.items && <p role="status" className="muted">{t('Searching…')}</p>}
    {list.items && (list.items.length ? <CommunityRows communities={list.items} mine={own} account={account} /> : <p className="hub-empty">{query ? t('No chats match.') : t('No useful chats available yet.')}</p>)}
    {list.next && <Button className="directory-more" disabled={list.loadingMore} onClick={list.more}>{t('Show more')}</Button>}
    <div className="hub-actions">
      <SuggestCommunity account={account} />
      <a className="button" href="/communities/manage"><Settings size={15} aria-hidden />{t('Manage')}</a>
    </div>
  </section>
}
