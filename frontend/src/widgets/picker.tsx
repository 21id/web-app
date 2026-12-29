import { useCallback } from 'react'
import type { ReactNode } from 'react'
import { Plus } from 'lucide-react'
import { Button, Dialog, ErrorMessage } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { AppGlyph, useAppColour } from '../mini/glyph'
import { LoadState, useResource } from '../pages/developer-ui'
import { fullScreen, listWidgets } from './api'
import type { MarketWidget } from './api'
import type { Block } from './dashboard'
import { isFull } from './layout'
import type { Item, WidgetCard } from './layout'

function Choice({ icon, title, detail, disabled, add }: { icon: ReactNode; title: string; detail: string; disabled: boolean; add: () => void }) {
  const t = useT()
  return <li>{icon}<span><strong>{title}</strong><small>{detail}</small></span>
    <Button icon={Plus} disabled={disabled} aria-label={t('Add {name}', { name: title })} onClick={add}>{t('Add')}</Button></li>
}

function WidgetChoice({ widget, ...rest }: { widget: WidgetCard; disabled: boolean; add: () => void }) {
  return <Choice icon={<AppGlyph app={widget.app} style={useAppColour(widget.app)} />} title={widget.title} detail={`${widget.app.name} · ${widget.description}`} {...rest} />
}

/** What can still be put on the screen. */
export function WidgetPicker({ blocks, items, busy, error, close, addBlock, addWidget }: {
  blocks: Block[]; items: Item[]; busy: boolean; error: string; close: () => void
  addBlock: (block: Block) => void; addWidget: (widget: MarketWidget) => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const widgets = useResource(useCallback(() => listWidgets(locale), [locale]))
  const used = new Set(items.map(item => item.id))
  const free = blocks.filter(block => !used.has('builtin:' + block.ref))
  const offered = widgets.data?.filter(widget => !used.has('app:' + widget.id))
  return <Dialog title={t('Add to home screen')} close={close}>
    <ErrorMessage>{error || (isFull(items, 'app') ? fullScreen : '')}</ErrorMessage>
    {free.length > 0 && <ul className="widget-choices">{free.map(block =>
      <Choice key={block.ref} icon={<span className="tile-icon"><block.icon size={19} aria-hidden /></span>} title={block.title} detail={block.detail} disabled={busy || isFull(items, 'builtin')} add={() => addBlock(block)} />)}</ul>}
    <h3>{t('Widgets of apps')}</h3>
    {!offered ? <LoadState error={widgets.error} loading={t('Loading…')} retry={widgets.reload} />
      : offered.length ? <ul className="widget-choices">{offered.map(widget => <WidgetChoice key={widget.id} widget={widget} disabled={busy || isFull(items, 'app')} add={() => addWidget(widget)} />)}</ul>
        : <p className="muted">{widgets.data?.length ? t('You have added every widget.') : t('No widgets yet')}</p>}
    {!!widgets.data?.length && <a className="panel-link" href="/widgets">{t('See all widgets with demo data')}</a>}
  </Dialog>
}
