import { ArrowDown, ArrowLeftRight, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { buttonStyles, miniAppUrl } from '../../api-admin'
import type { ButtonType, MessageButton, MessageLang } from '../../api-admin'
import { Button } from '../../components/ui'
import { localeNames, useT } from '../../i18n'
import { useResource } from './shared'

const maxRows = 4
const perRow = 2
const styleNames = { primary: 'Blue', success: 'Green', danger: 'Red' } as const
const blank: MessageButton = { type: 'url', labels: {}, url: '' }

type Listed = { slug: string; name: string; test: boolean }

/** Listed mini-apps to point a button at; any other 21ID page is typed by hand. */
function MiniAppPicker({ account, url, disabled, choose }: { account: string; url: string; disabled: boolean; choose: (url: string) => void }) {
  const t = useT()
  const catalogue = useResource<{ items: Listed[] }>('/mini-apps', account)
  const apps = (catalogue.data?.items ?? []).filter(app => !app.test)
  return <label>{t('Mini-app')}
    <select value={apps.some(app => miniAppUrl(app.slug) === url) ? url : ''} disabled={disabled} onChange={event => choose(event.target.value)}>
      <option value="">{t('Typed address')}</option>
      {apps.map(app => <option key={app.slug} value={miniAppUrl(app.slug)}>{app.name}</option>)}
    </select>
  </label>
}

export function ButtonBuilder({ account, rows, lang, disabled, change }: { account: string; rows: MessageButton[][]; lang: MessageLang; disabled: boolean; change: (rows: MessageButton[][]) => void }) {
  const t = useT()
  const update = (row: number, column: number, patch: Partial<MessageButton>) =>
    change(rows.map((buttons, i) => i === row ? buttons.map((button, j) => j === column ? { ...button, ...patch } : button) : buttons))
  const move = (row: number, by: number) => {
    const next = [...rows]
    next.splice(row + by, 0, ...next.splice(row, 1))
    change(next)
  }
  const remove = (row: number, column: number) =>
    change(rows.map((buttons, i) => i === row ? buttons.filter((_, j) => j !== column) : buttons).filter(buttons => buttons.length))
  return <div className="form button-builder">
    <p className="muted">{t('Up to 4 rows of 2 buttons. A mini-app button opens only 21ID addresses.')}</p>
    {rows.map((buttons, row) => <fieldset key={row} disabled={disabled}>
      <legend>{t('Row {number}', { number: row + 1 })}</legend>
      <div className="row-tools">
        <button type="button" className="icon-button" disabled={!row} aria-label={t('Move row {number} up', { number: row + 1 })} onClick={() => move(row, -1)}><ArrowUp size={16} aria-hidden /></button>
        <button type="button" className="icon-button" disabled={row === rows.length - 1} aria-label={t('Move row {number} down', { number: row + 1 })} onClick={() => move(row, 1)}><ArrowDown size={16} aria-hidden /></button>
        {buttons.length > 1 && <button type="button" className="icon-button" aria-label={t('Swap the buttons of row {number}', { number: row + 1 })} onClick={() => change(rows.map((value, i) => i === row ? [...value].reverse() : value))}><ArrowLeftRight size={16} aria-hidden /></button>}
        {buttons.length < perRow && <Button icon={Plus} onClick={() => change(rows.map((value, i) => i === row ? [...value, blank] : value))}>{t('Add beside')}</Button>}
      </div>
      {buttons.map((button, column) => <div key={column} className="button-fields" role="group" aria-label={t('Button {number}', { number: `${row + 1}.${column + 1}` })}>
        <div className="field-grid">
          <label>{t('Type')}
            <select value={button.type} onChange={event => update(row, column, { type: event.target.value as ButtonType })}>
              <option value="url">{t('External link')}</option>
              <option value="web_app">{t('Mini-app')}</option>
            </select>
          </label>
          <label>{t('Style')}
            <select value={button.style ?? ''} onChange={event => update(row, column, { style: (event.target.value || undefined) as MessageButton['style'] })}>
              <option value="">{t('Default')}</option>
              {buttonStyles.map(value => <option key={value} value={value}>{t(styleNames[value])}</option>)}
            </select>
          </label>
          {button.type === 'web_app' && <MiniAppPicker account={account} url={button.url} disabled={disabled} choose={url => update(row, column, { url })} />}
          <label>{t(button.type === 'web_app' ? '21ID address' : 'Link')}<input type="url" placeholder="https://" value={button.url} maxLength={1024} onChange={event => update(row, column, { url: event.target.value })} /></label>
          <label>{t('Button label in {language}', { language: localeNames[lang] })}<input value={button.labels[lang] ?? ''} maxLength={64} onChange={event => update(row, column, { labels: { ...button.labels, [lang]: event.target.value } })} /></label>
          <label>{t('Custom emoji ID (optional)')}<input inputMode="numeric" value={button.icon_custom_emoji_id ?? ''} maxLength={32} onChange={event => update(row, column, { icon_custom_emoji_id: event.target.value })} /></label>
        </div>
        <Button variant="danger" icon={Trash2} onClick={() => remove(row, column)}>{t('Remove button')}</Button>
      </div>)}
    </fieldset>)}
    {rows.length < maxRows && <div><Button icon={Plus} disabled={disabled} onClick={() => change([...rows, [blank]])}>{t('Add button row')}</Button></div>}
  </div>
}
