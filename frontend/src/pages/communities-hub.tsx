import { useCallback, useEffect, useMemo, useState } from 'react'
import { ExternalLink, MessageCircle, RefreshCw, Search, Settings } from 'lucide-react'
import { api } from '../api'
import { ErrorMessage } from '../components/ui'
import { useLocale, useT } from '../i18n'
import type { Locale } from '../i18n'
import './communities-hub.css'

interface Chat { id: string; title: string; joined_at?: string | null; url?: string | null; campuses?: string[] | null }
interface Category { category: string; chats: Chat[]; group_id?: string | null; names?: Partial<Record<Locale, string>> | null; kind?: string | null }
const categoryId = (group: Category) => group.group_id ? `group:${group.group_id}` : `category:${group.category}`
type Tab = 'catalog' | 'mine'
const campusesOf = (chat: Chat) => chat.campuses ?? []
const safeUrl = (url?: string | null) => !!url && /^https:\/\/t\.me\/[A-Za-z][A-Za-z0-9_]{4,31}$/.test(url) && url.slice(url.lastIndexOf('/') + 1).toLowerCase() !== 'joinchat'
const matches = (chat: Chat, q: string, campus: string) => (!q || chat.title.toLowerCase().includes(q)) && (!campus || campusesOf(chat).includes(campus))

function Row({ chat }: { chat: Chat }) {
  const t = useT()
  const tags = campusesOf(chat)
  return <li className="hub-row"><span className="hub-icon"><MessageCircle size={18} aria-hidden /></span><span className="hub-text"><strong className="hub-title">{chat.title}</strong>{tags.length > 0 && <small>{tags.join(', ')}</small>}</span>
    {safeUrl(chat.url) && <a className="hub-open" href={chat.url!} target="_blank" rel="noopener noreferrer" aria-label={t('Open {title}', { title: chat.title })}>{t('Open')} <ExternalLink size={13} aria-hidden /></a>}</li>
}

export function CommunitiesHub({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const categoryLabel = (group: Category) => group.names?.[locale]?.trim() || (group.kind === 'other' || group.category === 'Other communities' ? t('Other communities') : group.category)
  const [tab, setTab] = useState<Tab>('catalog')
  const [categories, setCategories] = useState<Category[]>()
  const [mine, setMine] = useState<Chat[]>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [query, setQuery] = useState('')
  const [campus, setCampus] = useState('')
  const [category, setCategory] = useState('')
  const load = useCallback(async (which: 'both' | 'mine' = 'both') => {
    setError(''); setLoading(true)
    try {
      if (which === 'both') {
        const [useful, chats] = await Promise.all([api<Category[]>('/peers/useful', 'GET', undefined, account), api<Chat[]>('/peers/chats', 'GET', undefined, account)])
        setCategories(useful); setMine(chats)
      } else setMine(await api<Chat[]>('/peers/chats', 'GET', undefined, account))
    } catch (e) { setError(e instanceof Error ? e.message : t('Request failed. Please try again.')) }
    finally { setLoading(false) }
  }, [account, t])
  useEffect(() => { void load() }, [load])
  const q = query.trim().toLowerCase()
  const campuses = useMemo(() => [...new Set([...(categories ?? []).flatMap(g => g.chats), ...(mine ?? [])].flatMap(campusesOf))].sort(), [categories, mine])
  const catalogCount = categories ? new Set(categories.flatMap(g => g.chats.map(c => c.id))).size : undefined
  const groups = (categories ?? []).filter(g => !category || categoryId(g) === category).map(g => ({ ...g, chats: g.chats.filter(c => matches(c, q, campus)) })).filter(g => g.chats.length)
  const shown = new Set(groups.flatMap(g => g.chats.map(c => c.id))).size
  const myRows = (mine ?? []).filter(c => !q || c.title.toLowerCase().includes(q))
  const ready = tab === 'catalog' ? !!categories : !!mine
  return <section className="hub">
    <div className="hub-tabs" role="tablist" aria-label={t('Communities')}>
      <button role="tab" type="button" aria-selected={tab === 'catalog'} onClick={() => setTab('catalog')}>{t('Catalog')} <span>{catalogCount ?? '–'}</span></button>
      <button role="tab" type="button" aria-selected={tab === 'mine'} onClick={() => setTab('mine')}>{t('My chats')} <span>{mine?.length ?? '–'}</span></button>
    </div>
    <div className="hub-tools">
      <label className="hub-search"><Search size={16} aria-hidden /><input type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder={t('Search chats')} aria-label={t('Search chats')} /></label>
      <a className="hub-open" href="/communities/manage"><Settings size={13} aria-hidden /> {t('Manage')}</a>
      {tab === 'mine' && <button type="button" className="hub-refresh" onClick={() => void load('mine')} disabled={loading}><RefreshCw size={15} aria-hidden /> {loading ? t('Refreshing…') : t('Refresh')}</button>}
    </div>
    {tab === 'catalog' && <div className="hub-filters">
      {campuses.length > 0 && <label className="hub-campus"><span>{t('Campus')}</span><select data-testid="campus-select" value={campus} onChange={e => setCampus(e.target.value)}><option value="">{t('All campuses')}</option>{campuses.map(c => <option key={c} value={c}>{c}</option>)}</select></label>}
      {(categories?.length ?? 0) > 0 && <div className="hub-chips" role="group" aria-label={t('Category')}><button type="button" aria-pressed={!category} onClick={() => setCategory('')}>{t('All')}</button>{categories!.map(g => <button type="button" key={categoryId(g)} aria-pressed={category === categoryId(g)} onClick={() => setCategory(categoryId(g))}>{categoryLabel(g)}</button>)}</div>}
    </div>}
    <h2 className="hub-heading">{tab === 'catalog' ? t('Catalog') : t('My chats')} <span>{ready ? (tab === 'catalog' ? shown : myRows.length) : '–'}</span></h2>
    <ErrorMessage>{error}</ErrorMessage>
    {error && <button type="button" className="hub-refresh" onClick={() => void load()}>{t('Retry')}</button>}
    {!ready && !error && <p role="status" className="hub-empty">{t('Loading…')}</p>}
    {ready && tab === 'catalog' && (groups.length ? groups.map(g => <div className="hub-group" key={categoryId(g)}><h3>{categoryLabel(g)}</h3><ul>{g.chats.map(c => <Row key={c.id} chat={c} />)}</ul></div>) : <p className="hub-empty">{q || campus || category ? t('No chats match.') : t('No useful chats available yet.')}</p>)}
    {ready && tab === 'mine' && (myRows.length ? <div className="hub-group"><ul>{myRows.map(c => <Row key={c.id} chat={c} />)}</ul></div> : <p className="hub-empty">{q ? t('No chats match.') : t('No chats to display.')}</p>)}
  </section>
}
