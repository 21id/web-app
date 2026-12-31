import { useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../../api'
import { termsProblems } from '../../card-orders'
import type { AdminSeries, SeriesTerms } from '../../card-orders'
import { Button, Checkbox, Dialog, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Loaded, useAction, useResource } from './shared'

const blank: SeriesTerms = { name: '', limit: '', price: '', pickup_campuses: [], deadline: '', audience: 'all_verified', offer_url: '', offer_version: '' }

/** Price, offer and campuses usually stay the same, so they come from the last series. */
const termsFrom = (last?: AdminSeries): SeriesTerms => last ? { ...blank, price: String(last.price_tiyin / 100), pickup_campuses: last.pickup_campuses, audience: last.audience, offer_url: last.offer_url, offer_version: last.offer_version } : blank

export function CreateSeries({ account, last, created, cancel }: { account: string; last?: AdminSeries; created: (id: string) => void; cancel: () => void }) {
  const t = useT()
  const campuses = useResource<{ campuses: { name: string }[] }>('/admin/card-settings', account)
  const state = useAction()
  const [terms, setTerms] = useState(() => termsFrom(last))
  const [problems, setProblems] = useState<ReturnType<typeof termsProblems>>([])
  const [checking, setChecking] = useState(false)
  const set = (change: Partial<SeriesTerms>) => {
    setTerms(previous => ({ ...previous, ...change }))
    setProblems(previous => previous.filter(problem => !(problem.field in change)))
  }
  const wrong = (field: keyof SeriesTerms) => {
    const problem = problems.find(item => item.field === field)
    return problem && <span className="field-error" id={`series-${field}`}>{t(problem.message)}</span>
  }
  const text = (field: 'name' | 'limit' | 'price' | 'deadline' | 'offer_version' | 'offer_url', label: string, props: { type?: string; maxLength?: number; inputMode?: 'numeric' | 'decimal' | 'url'; placeholder?: string }, hint?: string) =>
    <label>{label}<input {...props} name={field} value={terms[field]} aria-invalid={problems.some(item => item.field === field) || undefined} aria-describedby={problems.some(item => item.field === field) ? `series-${field}` : undefined} onChange={event => set({ [field]: event.target.value })} />{hint && <small>{hint}</small>}{wrong(field)}</label>

  function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const found = termsProblems(terms)
    setProblems(found)
    if (!found.length) return setChecking(true)
    const field = event.currentTarget.elements.namedItem(found[0].field)
    if (field instanceof HTMLElement) field.focus()
  }
  async function create() {
    setChecking(false)
    await state.run(async () => {
      const row = await api<AdminSeries>('/admin/issuance/series', 'POST', {
        name: terms.name.trim(), limit: Number(terms.limit), price_tiyin: Math.round(Number(terms.price) * 100), pickup_campuses: terms.pickup_campuses,
        details_deadline: new Date(terms.deadline).toISOString(), audience: terms.audience, offer_url: terms.offer_url, offer_version: terms.offer_version,
      }, account)
      created(row.id)
    })
  }

  return <Panel title={t('New series')}>
    <p className="muted">{t('The series starts closed: nobody sees it until you open its link.')}{last && ` ${t('Price, campuses and offer are copied from “{name}”.', { name: last.name })}`}</p>
    <Loaded resource={campuses}>{({ campuses: rows }) => <form className="form" noValidate onSubmit={check}>
      {text('name', t('Name'), { maxLength: 120, placeholder: t('For example, Spring 2027') })}
      <div className="field-grid">
        {text('limit', t('Number of cards'), { inputMode: 'numeric' })}
        {text('price', t('Price · UZS'), { inputMode: 'decimal' })}
      </div>
      {text('deadline', t('Orders and changes until'), { type: 'datetime-local' }, t('After this time nobody can order, and names and photos no longer change. Printing starts then.'))}
      <fieldset className="campus-choice"><legend>{t('Pickup campuses')}</legend>
        {rows.length ? rows.map(({ name }) => <Checkbox key={name} name="pickup_campuses" checked={terms.pickup_campuses.includes(name)} onChange={event => set({ pickup_campuses: event.target.checked ? [...terms.pickup_campuses, name] : terms.pickup_campuses.filter(value => value !== name) })}>{name}</Checkbox>)
          : <p className="muted">{t('No campuses configured.')} <a href="/admin/cards/setup">{t('Setup')}</a></p>}
        {wrong('pickup_campuses')}</fieldset>
      <label>{t('Who gets the announcement')}<select value={terms.audience} onChange={event => set({ audience: event.target.value as SeriesTerms['audience'] })}>
        <option value="all_verified">{t('All verified students')}</option><option value="submitted">{t('Students with submitted applications')}</option></select>
        <small>{t('Only if you announce it. Anyone with the link can order.')}</small></label>
      {text('offer_version', t('Offer version'), { maxLength: 80, placeholder: 'v1' })}
      {text('offer_url', t('Address of the public offer'), { type: 'url', inputMode: 'url', maxLength: 2048, placeholder: 'https://…/v1/offer.pdf' }, t('The approved document. Students accept exactly this version.'))}
      <div className="actions-row"><Button type="submit" variant="primary" disabled={state.busy}>{t('Create series')}</Button><Button onClick={cancel}>{t('Cancel')}</Button></div>
      {state.notice}
    </form>}</Loaded>
    {checking && <Dialog title={t('Create “{name}”?', { name: terms.name.trim() })} close={() => setChecking(false)}>
      <p className="muted">{t('Price, number of cards, dates, campuses and the offer cannot be changed later. Nothing is sent to students.')}</p>
      <div className="dialog-actions"><Button onClick={() => setChecking(false)}>{t('Check again')}</Button><Button variant="primary" onClick={() => { void create() }}>{t('Create series')}</Button></div>
    </Dialog>}
  </Panel>
}
