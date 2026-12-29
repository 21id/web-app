import { useEffect, useState } from 'react'
import { Ban, Camera, CreditCard, LogIn, MapPin, SearchX } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, RequestError } from '../api'
import { linkedSeries, price } from '../card-orders'
import type { PublicSeries } from '../card-orders'
import { Brand, Button, ErrorMessage, useTitle } from '../components/ui'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { returnTo, startSignIn } from '../signin-return'
import './card-order.css'

export type SeriesProblem = 'full' | 'closed' | 'unknown'
const problems: Record<SeriesProblem, [LucideIcon, string, string]> = {
  full: [CreditCard, 'No cards are left', 'Every card of this series is taken. A place can become free when somebody does not pay, so you can look again later.'],
  closed: [Ban, 'Ordering is closed', 'This series takes no new orders. Orders that were made before are still printed and handed over.'],
  unknown: [SearchX, 'This link does not work', 'The link may be incomplete, or ordering has not opened yet. Check it with the person who sent it.'],
}

/** Loads the series behind a link; an unknown one is an answer, not an error. */
export function useSeries(search: string, account?: string) {
  const { id, broken } = linkedSeries(search)
  const [state, setState] = useState<{ series?: PublicSeries; unknown?: boolean; error?: string }>({})
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!id) return
    let active = true
    void api<PublicSeries>(`/issuance/series/${id}`, 'GET', undefined, account).then(series => { if (active) setState({ series }) }, (reason: unknown) => {
      if (active) setState(reason instanceof RequestError && reason.status === 404 ? { unknown: true } : { error: reason instanceof Error ? reason.message : 'Request failed. Please try again.' })
    })
    return () => { active = false }
  }, [id, account, attempt])
  const { series } = state
  const problem: SeriesProblem | undefined = broken || state.unknown ? 'unknown' : series?.state === 'full' ? 'full' : series && series.state !== 'open' ? 'closed' : undefined
  return { linked: Boolean(id) || Boolean(broken), series, problem, error: state.error ?? '', reload: () => { setState(previous => ({ series: previous.series })); setAttempt(value => value + 1) } }
}

export function SeriesUnavailable({ problem, series }: { problem: SeriesProblem; series?: PublicSeries }) {
  const t = useT()
  const [Icon, title, text] = problems[problem]
  return <div className="series-problem"><span className="tile-icon"><Icon size={22} aria-hidden /></span>
    <h2>{t(title)}</h2>{series && <strong>{series.name}</strong>}<p className="muted">{t(text)}</p></div>
}

/** Price, places and dates: the same block before and after signing in. */
export function SeriesFacts({ series }: { series: PublicSeries }) {
  const t = useT()
  const { locale } = useLocale()
  return <div className="series-facts">
    <p className="series-price">{price(series.price_tiyin, locale)}</p>
    <dl>
      <div><dt>{t('Places left')}</dt><dd>{series.left}</dd></div>
      <div><dt>{t('Order before')}</dt><dd>{formatDate(series.details_deadline, locale, { dateStyle: 'medium', timeStyle: 'short' })}</dd></div>
      <div><dt>{t('Pickup')}</dt><dd>{series.pickup_campuses.join(', ')}</dd></div>
    </dl>
  </div>
}

export function OfferLink({ url, version }: { url: string; version: string }) {
  const t = useT()
  return <a className="offer-link" href={url} target="_blank" rel="noopener noreferrer">{t('Read the public offer (version {version})', { version })}</a>
}

/** The shared link without a session: what is offered, then sign-in, then back to this address. */
export function SeriesLanding({ search }: { search: string }) {
  const t = useT()
  const { series, problem, error, reload } = useSeries(search)
  useTitle(series?.name ?? t('Physical card'))
  return <main className="standalone"><div className="standalone-card series-landing">
    <Brand />
    {error ? <><ErrorMessage>{error}</ErrorMessage><Button onClick={reload}>{t('Try again')}</Button></>
      : problem ? <SeriesUnavailable problem={problem} series={series} />
        : !series ? <p role="status">{t('Loading…')}</p> : <>
          <div className="series-title"><p className="muted">{t('Physical student card')}</p><h1>{series.name}</h1></div>
          <SeriesFacts series={series} />
          <ol className="series-steps">
            <li><Camera size={18} aria-hidden />{t('Add a photo and check the card')}</li>
            <li><CreditCard size={18} aria-hidden />{t('Accept the offer and pay online')}</li>
            <li><MapPin size={18} aria-hidden />{t('Pick the card up at your campus')}</li>
          </ol>
          <a className="button primary" href={startSignIn} onClick={() => returnTo(`/physical${search}`)}><LogIn size={17} aria-hidden />{t('Sign in to order')}</a>
          <OfferLink url={series.offer_url} version={series.offer_version} />
        </>}
    {(problem || error) && <a className="button secondary" href={startSignIn}>{t('Sign in with 21ID')}</a>}
  </div></main>
}
