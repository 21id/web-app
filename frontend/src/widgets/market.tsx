import { useCallback, useState } from 'react'
import { Check, LayoutGrid, Plus, Search } from 'lucide-react'
import { errorText } from '../api-platform'
import { Button, Empty, ErrorMessage, Heading, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import type { ConsentAccount } from '../mini/consent'
import { AppGlyph, useAppColour } from '../mini/glyph'
import { LoadState, useResource } from '../pages/developer-ui'
import { addWidget, listWidgets, readScreen, scopesToAsk } from './api'
import type { MarketWidget } from './api'
import { WidgetConsent } from './consent'
import type { Asking } from './consent'
import { WidgetPreview } from './preview'
import './widgets.css'

function Card({ widget, account, student, added, hidden, changed }: { widget: MarketWidget; hidden: boolean; account: string; student: ConsentAccount; added: boolean; changed: (ids: string[]) => void }) {
  const t = useT()
  const { locale } = useLocale()
  const colour = useAppColour(widget.app)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [asking, setAsking] = useState<Asking>()

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (failure) {
      setError(errorText(failure))
    } finally {
      setBusy(false)
    }
  }
  const put = async () => changed((await addWidget(widget, locale, account)).items.map(item => item.id))
  const add = () => run(async () => {
    const scopes = await scopesToAsk(widget, locale, account)
    if (scopes) setAsking({ widget, scopes, needed: widget.scopes.map(scope => scope.id) })
    else await put()
  })

  return <li className="widget-card" hidden={hidden}>
    <div className="widget-card-head"><h2>{widget.title}</h2><span className="chip">{t('Demo data')}</span></div>
    <p className="muted">{widget.description}</p>
    <WidgetPreview widget={widget} demo={widget.demo} />
    {widget.scopes.length > 0 && <details className="widget-scopes"><summary>{t('Permissions')}: {widget.scopes.map(scope => scope.title).join(', ')}</summary>
      <ul>{widget.scopes.map(scope => <li key={scope.id}><strong>{scope.title}</strong>{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}<small>{scope.description}</small></li>)}</ul></details>}
    <ErrorMessage>{error}</ErrorMessage>
    <div className="widget-card-foot">
      <a href={`/mini/${widget.app.slug}`}><AppGlyph app={widget.app} style={colour} /><span>{widget.app.name}</span></a>
      {added ? <span className="chip verified" role="status"><Check size={14} aria-hidden />{t('On your home screen')}</span>
        : <Button variant="primary" icon={Plus} disabled={busy} aria-label={t('Add {name}', { name: widget.title })} onClick={() => { void add() }}>{t('Add')}</Button>}
    </div>
    {asking && <WidgetConsent asking={asking} account={account} student={student} close={() => setAsking(undefined)} granted={() => { setAsking(undefined); void run(put) }} />}
  </li>
}

/** Every approved widget with invented data. No widget is asked for real data here. */
export function WidgetMarket({ account, student }: { account: string; student: ConsentAccount }) {
  const t = useT()
  const { locale } = useLocale()
  const widgets = useResource(useCallback(() => listWidgets(locale), [locale]))
  const screen = useResource(useCallback(() => readScreen(locale, account).then(result => result.items.map(item => item.id)), [locale, account]))
  const [query, setQuery] = useState('')
  const wanted = query.trim().toLowerCase().split(/\s+/)
  const matches = (widget: MarketWidget) => {
    const text = `${widget.title} ${widget.description} ${widget.app.name}`.toLowerCase()
    return wanted.every(word => text.includes(word))
  }
  const found = widgets.data?.filter(matches) ?? []
  return <>
    <Heading title={t('Widgets')} subtitle={t('Parts of student apps for your home screen. Everything here is shown with demo data.')}
      action={<a className="button secondary" href="/">{t('Go to Home')}</a>} />
    {!widgets.data ? <Panel><LoadState error={widgets.error} loading={t('Loading…')} retry={widgets.reload} /></Panel>
      : !widgets.data.length ? <Panel><Empty icon={LayoutGrid} title={t('No widgets yet')}>{t('Widgets appear here after an administrator approves them.')}</Empty></Panel>
        : <>
          <div className="launcher-tools"><label className="mini-search"><Search size={18} aria-hidden />
            <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder={t('Search widgets')} aria-label={t('Search widgets')} /></label></div>
          {/* Hidden, not removed: typing must not load the frames again. */}
          <ul className="widget-cards">{widgets.data.map(widget => <Card key={widget.id} hidden={!found.includes(widget)}
            widget={widget} account={account} student={student} added={Boolean(screen.data?.includes('app:' + widget.id))} changed={screen.setData} />)}</ul>
          {!found.length && <Panel><Empty icon={Search} title={t('No widgets match your search')} /></Panel>}
        </>}
  </>
}
