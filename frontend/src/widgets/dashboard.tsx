import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowDown, ArrowUp, Check, GripVertical, LayoutGrid, Pencil, Plus, RotateCcw, Trash2 } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { errorText } from '../api-platform'
import { ErrorBoundary } from '../components/error-boundary'
import { Skeleton } from '../components/skeleton'
import { Button, Dialog, ErrorMessage, Heading } from '../components/ui'
import { useLocale, useT } from '../i18n'
import type { ConsentAccount } from '../mini/consent'
import { AppGlyph, useAppColour } from '../mini/glyph'
import { scopesToAsk } from './api'
import type { MarketWidget } from './api'
import { WidgetConsent } from './consent'
import type { Asking } from './consent'
import { isFull, move } from './layout'
import type { Item, Size, WidgetCard } from './layout'
import { LiveWidget, RemovedWidget } from './live-widget'
import { WidgetPicker } from './picker'
import { SizeChoice } from './size-choice'
import { useDrag } from './use-drag'
import { useScreen } from './use-screen'
import './widgets.css'

/** A block of the portal itself. */
export interface Block { ref: string; title: string; detail: string; icon: LucideIcon; sizes: Size[]; view: (size: Size) => ReactNode }

function AppIcon({ widget }: { widget: WidgetCard }) {
  return <AppGlyph app={widget.app} style={useAppColour(widget.app)} />
}

export function Dashboard({ title, subtitle, account, student, blocks, children }: {
  title: string; subtitle?: string; account: string; student: ConsentAccount; blocks: Block[]
  /** Between the heading and the tiles. */
  children?: ReactNode
}) {
  const t = useT()
  const { locale } = useLocale()
  const screen = useScreen(account)
  const { draft, change } = screen
  const [picking, setPicking] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [asking, setAsking] = useState<Asking>()
  const [addError, setAddError] = useState('')
  const [adding, setAdding] = useState(false)
  const [announce, setAnnounce] = useState('')
  const grid = useRef<HTMLUListElement>(null)
  const focus = useRef<{ id: string; button: 'up' | 'down' }>(undefined)

  const known = new Map(blocks.map(block => [block.ref, block]))
  const nameOf = (item: Item) => item.kind === 'builtin' ? known.get(item.ref)?.title ?? item.ref : item.widget?.title ?? t('Unavailable widget')
  // Without the saved layout the main blocks still work; only editing waits.
  const fallback: Item[] = blocks.slice(0, 4).map(({ ref }) => ({ id: 'builtin:' + ref, kind: 'builtin', ref, size: 'wide' }))
  const items = screen.items ?? (screen.loadError ? fallback : undefined)

  function reorder(from: number, to: number, button?: 'up' | 'down') {
    if (!draft || to < 0 || to >= draft.length) return
    // At either end the same button does nothing more, so the other one takes the focus.
    if (button) focus.current = { id: draft[from].id, button: to === 0 ? 'down' : to === draft.length - 1 ? 'up' : button }
    setAnnounce(t('{name} moved to position {position}', { name: nameOf(draft[from]), position: to + 1 }))
    change(list => move(list, from, to))
  }
  const { drag, start } = useDrag((id, target) => {
    if (draft) reorder(draft.findIndex(item => item.id === id), draft.findIndex(item => item.id === target))
  })
  // A moved node loses the focus.
  useLayoutEffect(() => {
    const wanted = focus.current
    if (!wanted) return
    focus.current = undefined
    grid.current?.querySelector<HTMLElement>(`[data-item="${CSS.escape(wanted.id)}"] [data-move=${wanted.button}]`)?.focus()
  }, [draft])

  const put = (item: Item) => {
    setPicking(false)
    setAnnounce(t('{name} added', { name: nameOf(item) }))
    change(list => list.some(other => other.id === item.id) || isFull(list, item.kind) ? list : [...list, item])
  }
  const putWidget = (widget: WidgetCard) => put({ id: 'app:' + widget.id, kind: 'app', ref: widget.id, size: widget.sizes[0], widget })
  async function add(widget: MarketWidget) {
    setAdding(true)
    setAddError('')
    try {
      const scopes = await scopesToAsk(widget, locale, account)
      if (scopes) { setPicking(false); setAsking({ widget, scopes, needed: widget.scopes.map(scope => scope.id) }) }
      else putWidget(widget)
    } catch (failure) {
      setAddError(errorText(failure))
    } finally {
      setAdding(false)
    }
  }

  const tile = (item: Item) => item.kind === 'builtin' ? known.get(item.ref)?.view(item.size)
    : item.widget ? <LiveWidget widget={item.widget} size={item.size} account={account} student={student} remove={() => { void screen.remove(item.id) }} />
      : <article className="widget-tile"><RemovedWidget remove={() => { void screen.remove(item.id) }} /></article>

  const editor = (item: Item, index: number, count: number) => {
    const name = nameOf(item)
    const block = item.kind === 'builtin' ? known.get(item.ref) : undefined
    const sizes = block?.sizes ?? item.widget?.sizes ?? []
    return <div className="tile-editor">
      <div className="tile-editor-name">
        <button type="button" className="icon-button tile-grip" aria-hidden tabIndex={-1} onPointerDown={event => start(event, item.id)}><GripVertical size={18} /></button>
        {block ? <span className="tile-icon"><block.icon size={18} aria-hidden /></span> : item.widget && <AppIcon widget={item.widget} />}
        <span><strong>{name}</strong><small>{block?.detail ?? item.widget?.app.name ?? t('This widget is not available now.')}</small></span>
      </div>
      <div className="tile-editor-actions">
        {sizes.length > 1 && <SizeChoice sizes={sizes} size={item.size} label={t('Size of {name}', { name })} choose={size => change(list => list.map(other => other.id === item.id ? { ...other, size } : other))} />}
        <span>
          <button type="button" className="icon-button" data-move="up" aria-disabled={index === 0} aria-label={t('Move {name} up', { name })} onClick={() => reorder(index, index - 1, 'up')}><ArrowUp size={17} aria-hidden /></button>
          <button type="button" className="icon-button" data-move="down" aria-disabled={index === count - 1} aria-label={t('Move {name} down', { name })} onClick={() => reorder(index, index + 1, 'down')}><ArrowDown size={17} aria-hidden /></button>
          <button type="button" className="icon-button" aria-label={t('Remove {name}', { name })} onClick={() => { setAnnounce(t('{name} removed', { name })); change(list => list.filter(other => other.id !== item.id)) }}><Trash2 size={17} aria-hidden /></button>
        </span>
      </div>
    </div>
  }

  return <>
    <Heading title={title} subtitle={subtitle} action={!draft && screen.saved && <Button icon={Pencil} onClick={screen.edit}>{t('Edit screen')}</Button>} />
    {!draft && children}
    <ErrorMessage>{screen.error}</ErrorMessage>
    {screen.loadError && !screen.saved && <div className="screen-notice" role="status"><p>{t('Your own layout could not be loaded, so this is the standard one.')}</p><Button onClick={screen.reload}>{t('Try again')}</Button></div>}
    {draft && <div className="screen-bar" role="group" aria-label={t('Edit screen')}>
      <Button icon={Plus} onClick={() => { setAddError(''); setPicking(true) }}>{t('Add')}</Button>
      <Button icon={RotateCcw} disabled={screen.busy} onClick={() => setResetting(true)}>{t('Reset')}</Button>
      <span />
      <Button disabled={screen.busy} onClick={screen.cancel}>{t('Cancel')}</Button>
      <Button variant="primary" icon={Check} disabled={screen.busy} onClick={() => { void screen.save() }}>{t('Done')}</Button>
    </div>}
    {draft && screen.notice && <div className="screen-notice" role="alert">
      <p>{screen.notice === 'changed' ? t('Your screen was changed in another tab. Your edit is still here.') : t('Some widgets are not available any more and were taken out. Check the screen and save it again.')}</p>
      <Button onClick={screen.cancel}>{t('Use the other version')}</Button>
      <Button variant="primary" disabled={screen.busy} onClick={() => { void screen.save() }}>{t('Save my version')}</Button>
    </div>}
    <p className="visually-hidden" role="status">{announce}</p>
    {!items ? <Skeleton shape="panels" count={3} label={t('Loading…')} />
      : items.length ? <ul className="tiles" ref={grid} data-editing={draft ? '' : undefined}>
        {items.map((item, index) => <li key={item.id} data-item={item.id} data-size={item.size} data-kind={item.kind}
          data-dragged={drag?.id === item.id || undefined} data-over={drag?.over === item.id || undefined}>
          {draft ? editor(item, index, items.length) : <ErrorBoundary>{tile(item)}</ErrorBoundary>}
        </li>)}
      </ul>
        : <div className="empty"><div className="tile-icon"><LayoutGrid size={21} aria-hidden /></div><strong>{t('Your home screen is empty')}</strong><p>{draft ? t('Add blocks and widgets, or reset the screen.') : t('Choose “Edit screen” to add something.')}</p></div>}
    {picking && draft && <WidgetPicker blocks={blocks} items={draft} busy={adding} error={addError} close={() => setPicking(false)}
      addBlock={block => put({ id: 'builtin:' + block.ref, kind: 'builtin', ref: block.ref, size: block.sizes[0] })} addWidget={widget => { void add(widget) }} />}
    {asking && <WidgetConsent asking={asking} account={account} student={student} close={() => setAsking(undefined)}
      granted={() => { setAsking(undefined); putWidget(asking.widget) }} />}
    {resetting && <Dialog title={t('Go back to the standard screen?')} close={() => setResetting(false)}>
      <p>{t('Your widgets and their order are removed from this screen. Access you gave to apps stays.')}</p>
      <div className="dialog-actions"><Button onClick={() => setResetting(false)}>{t('Cancel')}</Button>
        <Button variant="danger" onClick={() => { setResetting(false); void screen.reset() }}>{t('Reset screen')}</Button></div>
    </Dialog>}
  </>
}
