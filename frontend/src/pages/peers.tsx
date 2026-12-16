import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { MessageCircle, Search, Users } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import { Button, Checkbox, ErrorMessage, Heading, Panel } from '../components/ui'
import './peers.css'

interface Peer { nickname: string; profile_url: string | null }
interface Chat { id: string; title: string; joined_at?: string | null; url?: string | null }
interface Category { category: string; chats: Chat[] }
interface Visibility { visible: boolean }
const message = (error: unknown) => error instanceof Error ? error.message : 'Request failed. Please try again.'

export function PeerResults({ peers }: { peers: Peer[] }) {
  const t = useT()
  return peers.length ? <ul className="item-list">{peers.map(peer => <li className="list-row" key={peer.nickname}><span className="tile-icon"><Users size={18} aria-hidden /></span><span className="row-copy"><strong>{peer.nickname}</strong></span>{peer.profile_url && /^\/(?:@[a-z]{1,8}|p\/[a-f0-9]{24})$/i.test(peer.profile_url) && <a className="button" href={peer.profile_url}>{t('Profile')}</a>}</li>)}</ul> : <p className="muted">{t('No discoverable peer matches that exact username or login.')}</p>
}

export function UsefulChats({ chats }: { chats: Chat[] }) {
  const t = useT()
  return <ul className="item-list">{chats.map(chat => <li className="list-row" key={chat.id}><span className="tile-icon"><MessageCircle size={18} aria-hidden /></span><span className="row-copy"><strong>{chat.title}</strong></span>{chat.url && /^https:\/\//i.test(chat.url) && <a className="button" href={chat.url} target="_blank" rel="noopener noreferrer">{t('Open')}</a>}</li>)}</ul>
}

export function PeerProfile({ account }: { account: string }) {
  const t = useT()
  const [chats, setChats] = useState<Chat[]>()
  const [visibility, setVisibility] = useState<Visibility>()
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const operation = useRef(false)
  useEffect(() => {
    let active = true
    setError('')
    void Promise.all([api<Chat[]>('/peers/chats', 'GET', undefined, account), api<Visibility>('/peers/visibility', 'GET', undefined, account)]).then(([rows, preference]) => {
      if (active) { setChats(rows); setVisibility(preference) }
    }).catch(error => { if (active) setError(message(error)) })
    return () => { active = false }
  }, [account, attempt])
  async function toggle(visible: boolean) {
    if (operation.current) return
    operation.current = true
    setSaving(true)
    setError('')
    try { setVisibility(await api<Visibility>('/peers/visibility', 'PATCH', { visible }, account)) }
    catch (error) { setError(message(error)) }
    finally { operation.current = false; setSaving(false) }
  }
  return <Panel title={t('My chats')} className="peer-profile">
    <p className="muted">{t('Your chat memberships are private and are never shown in peer search.')}</p>
    <ErrorMessage>{error}</ErrorMessage>
    {error && <Button onClick={() => setAttempt(value => value + 1)} disabled={saving}>{t('Retry loading')}</Button>}
    {!chats && !error && <p role="status" className="muted">{t('Loading your chats…')}</p>}
    {chats && (chats.length ? <ul className="item-list">{chats.map(chat => <li className="list-row" key={chat.id}><MessageCircle size={18} aria-hidden /><span className="row-copy"><strong>{chat.title}</strong></span></li>)}</ul> : <p className="muted">{t('No chats to display.')}</p>)}
    <div className="peer-visibility"><Checkbox checked={visibility?.visible ?? false} disabled={!visibility || saving} onChange={event => { void toggle(event.currentTarget.checked) }}>{t('Allow peers to find me')}</Checkbox><p className="muted">{t('Opt in to exact username or school login searches. Your chat memberships stay private.')}</p>{saving && <p role="status">{t('Saving preference…')}</p>}</div>
  </Panel>
}

export function Peers({ account }: { account: string }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const [history, setHistory] = useState<string[]>([])
  const [results, setResults] = useState<Peer[]>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [categories, setCategories] = useState<Category[]>()
  const [usefulError, setUsefulError] = useState('')
  const [category, setCategory] = useState('')
  const [attempt, setAttempt] = useState(0)
  const operation = useRef(false)
  useEffect(() => {
    let active = true
    setUsefulError('')
    void api<Category[]>('/peers/useful', 'GET', undefined, account).then(value => { if (active) setCategories(value) }).catch(error => { if (active) setUsefulError(message(error)) })
    return () => { active = false }
  }, [account, attempt])
  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const exact = query.trim()
    if (!exact || operation.current) return
    operation.current = true
    setBusy(true)
    setError('')
    setResults(undefined)
    try {
      const rows = await api<Peer[]>(`/peers?q=${encodeURIComponent(exact)}`, 'GET', undefined, account)
      setResults(rows)
      setHistory(previous => [exact, ...previous.filter(value => value !== exact)].slice(0, 5))
    } catch (error) { setError(message(error)) }
    finally { operation.current = false; setBusy(false) }
  }
  return <>
    <Heading title={t('Peers')} subtitle={t('Find your peers and explore useful community chats.')} />
    <div className="peers-layout">
      <Panel title={t('Exact peer lookup')}>
        <form className="peer-search" onSubmit={search}><label htmlFor="peer-query">{t('Exact @username or school login')}</label><div><input id="peer-query" value={query} onChange={event => setQuery(event.target.value)} maxLength={33} required autoComplete="off" autoCapitalize="none" spellCheck={false} placeholder={t('@username or login')} /><Button type="submit" icon={Search} variant="primary" disabled={busy}>{busy ? t('Searching…') : t('Search')}</Button></div></form>
        <p className="muted peer-hint">{t('Only peers who opted in can be found. No chat memberships are shared.')} <a href="/directory">{t('Browse the student directory')}</a></p>
        <ErrorMessage>{error}</ErrorMessage>
        {results && <div aria-live="polite"><PeerResults peers={results} /></div>}
        {history.length > 0 && <div className="peer-history"><div><strong>{t('Recent searches')}</strong><button type="button" className="button" onClick={() => setHistory([])}>{t('Clear')}</button></div><div className="peer-chips">{history.map(value => <button type="button" className="chip" key={value} onClick={() => setQuery(value)}>{value}</button>)}</div><small>{t('Kept only while this page is open.')}</small></div>}
      </Panel>
      <Panel title={t('Useful links')}>
        <ErrorMessage>{usefulError}</ErrorMessage>
        {usefulError && <Button onClick={() => setAttempt(value => value + 1)}>{t('Retry')}</Button>}
        {!categories && !usefulError && <p role="status" className="muted">{t('Loading useful chats…')}</p>}
        {categories && <><div className="peer-chips" aria-label={t('Chat categories')}><button className="chip" type="button" aria-pressed={!category} onClick={() => setCategory('')}>{t('All')}</button>{categories.map(group => <button className="chip" type="button" key={group.category} aria-pressed={category === group.category} onClick={() => setCategory(group.category)}>{group.category}</button>)}</div>{!categories.length && <p className="muted">{t('No useful chats available yet.')}</p>}{categories.filter(group => !category || category === group.category).map(group => <section className="peer-group" key={group.category}><h3>{group.category}</h3><UsefulChats chats={group.chats} /></section>)}</>}
      </Panel>
    </div>
  </>
}
