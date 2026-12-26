import { useEffect, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { Search } from 'lucide-react'
import { api } from '../api'
import type { CursorPage, StudentRow } from '../api-admin'
import { useT } from '../i18n'
import { useDebounced } from '../use-cursor-list'
import { Avatar, Dialog } from './ui'

const openSearch = 'id21:admin-search'

export function SearchButton() {
  const t = useT()
  return <button type="button" className="search-button" onClick={() => window.dispatchEvent(new Event(openSearch))}>
    <Search size={17} aria-hidden /><span>{t('Find a student')}</span><kbd aria-hidden>⌘K</kbd>
  </button>
}

const studentHref = (row: StudentRow) => `/admin/students/${encodeURIComponent(row.id)}`

function SearchDialog({ account, close }: { account: string; close: () => void }) {
  const t = useT()
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<{ query: string; rows: StudentRow[]; error?: string }>()
  const [active, setActive] = useState(0)
  const settled = useDebounced(query.trim())
  useEffect(() => {
    if (!settled) return
    let live = true
    void api<CursorPage<StudentRow>>(`/admin/students?${new URLSearchParams({ q: settled, limit: '8' })}`, 'GET', undefined, account)
      .then(page => { if (live) { setResult({ query: settled, rows: page.items }); setActive(0) } })
      .catch((error: Error) => { if (live) setResult({ query: settled, rows: [], error: error.message }) })
    return () => { live = false }
  }, [settled, account])
  const rows = query.trim() && result?.query === settled ? result.rows : []
  const keys = (event: KeyboardEvent) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (rows.length) setActive(value => (value + (event.key === 'ArrowDown' ? 1 : rows.length - 1)) % rows.length)
    } else if (event.key === 'Enter' && rows[active]) location.assign(studentHref(rows[active]))
  }
  return <Dialog title={t('Find a student')} className="search-dialog" close={close}>
    <input autoFocus type="search" role="combobox" aria-expanded={rows.length > 0} aria-controls="admin-search-results" aria-activedescendant={rows[active] ? `found-${rows[active].id}` : undefined}
      aria-label={t('Search students')} placeholder={t('Nickname, name, Telegram username or ID')} value={query} maxLength={64} onChange={event => setQuery(event.target.value)} onKeyDown={keys} />
    <ul id="admin-search-results" role="listbox" aria-label={t('Students')}>
      {rows.map((row, index) => <li key={row.id} id={`found-${row.id}`} role="option" aria-selected={index === active}>
        <a href={studentHref(row)} onMouseEnter={() => setActive(index)}><Avatar nickname={row.nickname} /><span><strong>{row.nickname}</strong><small>{[[row.name, row.surname].filter(Boolean).join(' '), row.campus, row.wave].filter(Boolean).join(' · ')}</small></span></a>
      </li>)}
    </ul>
    {query.trim() && result?.query === settled && !rows.length && <p className="muted" role="status">{t(result.error ?? 'No matching students.')}</p>}
  </Dialog>
}

/** Ctrl or Cmd K finds a student from anywhere; mounted only for administrators. */
export function AdminSearch({ account }: { account: string }) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const show = () => setOpen(true)
    const key = (event: globalThis.KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setOpen(value => !value) }
    }
    window.addEventListener('keydown', key)
    window.addEventListener(openSearch, show)
    return () => { window.removeEventListener('keydown', key); window.removeEventListener(openSearch, show) }
  }, [])
  return open ? <SearchDialog account={account} close={() => setOpen(false)} /> : null
}
