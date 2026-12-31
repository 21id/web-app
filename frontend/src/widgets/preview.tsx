import { useMemo, useState } from 'react'
import { SizeChoice } from './size-choice'
import { useT } from '../i18n'
import type { WidgetCard } from './layout'
import { WidgetFrame } from './widget-frame'
import './widgets.css'

/** A widget with its demo data, in every size it has. */
export function WidgetPreview({ widget, demo, reload }: { widget: WidgetCard; demo: unknown; reload?: () => void }) {
  const t = useT()
  const [size, setSize] = useState(widget.sizes[0])
  const current = widget.sizes.includes(size) ? size : widget.sizes[0]
  const data = useMemo(() => ({ data: demo }), [demo])
  return <div className="widget-preview">
    <div className="widget-stage" data-size={current}><div className="widget-body"><WidgetFrame widget={widget} size={current} demo={data} reload={reload} /></div></div>
    {widget.sizes.length > 1 && <SizeChoice sizes={widget.sizes} size={current} choose={setSize} label={t('Size of {name}', { name: widget.title })} />}
  </div>
}
