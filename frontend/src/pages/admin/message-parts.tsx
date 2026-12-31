import { AppWindow, ArrowUpRight, Sticker } from 'lucide-react'
import { pickText, chooseCampus, toggle } from '../../api-admin'
import type { Audience, MessageButton, MessageLang, Parallel, StudentFacets, Texts } from '../../api-admin'
import { CampusEmblem } from '../../components/campus-emblem'
import { Checkbox } from '../../components/ui'
import { useT } from '../../i18n'

export function useAudienceSummary() {
  const t = useT()
  return (audience: Audience) => [
    audience.campuses.length ? audience.campuses.join(', ') : t('All campuses'),
    audience.waves.length ? audience.waves.join(', ') : t('All waves'),
    audience.parallels.length ? audience.parallels.map(value => t(value === 'core' ? 'Core program' : 'Intensive')).join(', ') : '',
  ].filter(Boolean).join(' · ')
}

export function AudiencePicker({ audience, facets, disabled, change }: { audience: Audience; facets?: StudentFacets; disabled?: boolean; change: (audience: Audience) => void }) {
  const t = useT()
  const all = facets?.waves ?? []
  const campuses = [...new Set([...facets?.campuses.map(row => row.value) ?? [], ...audience.campuses])]
  const offered = all.filter(row => !audience.campuses.length || audience.campuses.includes(row.campus))
  const waves = new Map<string, number>()
  for (const row of offered) waves.set(row.value, (waves.get(row.value) ?? 0) + row.count)
  for (const wave of audience.waves) if (!waves.has(wave)) waves.set(wave, 0)
  const count = (campus: string) => facets?.campuses.find(row => row.value === campus)?.count
  return <div className="audience">
    <fieldset disabled={disabled}>
      <legend>{t('Campus')}</legend>
      <p className="muted">{audience.campuses.length ? t('Only the chosen campuses.') : t('All campuses. Choose some to narrow.')}</p>
      <div className="choice-grid">{campuses.map(campus => <Checkbox key={campus} name="campus" value={campus} checked={audience.campuses.includes(campus)} onChange={() => change(chooseCampus(audience, campus, all))}>
        <span className="choice"><CampusEmblem campus={campus} /><span>{campus}</span>{count(campus) !== undefined && <small>{count(campus)}</small>}</span>
      </Checkbox>)}</div>
    </fieldset>
    <fieldset disabled={disabled}>
      <legend>{t('Wave')}</legend>
      <p className="muted">{audience.waves.length ? t('Only the chosen waves.') : t('All waves. Choose some to narrow.')}</p>
      <div className="choice-grid waves">{[...waves].map(([wave, total]) => <Checkbox key={wave} name="wave" value={wave} checked={audience.waves.includes(wave)} onChange={() => change({ ...audience, waves: toggle(audience.waves, wave) })}>
        <span className="choice"><span className="mono">{wave}</span><small>{total}</small></span>
      </Checkbox>)}</div>
    </fieldset>
    <fieldset disabled={disabled}>
      <legend>{t('Program')}</legend>
      <div className="choice-grid">{(['core', 'intensive'] as Parallel[]).map(value => <Checkbox key={value} name="parallel" value={value} checked={audience.parallels.includes(value)} onChange={() => change({ ...audience, parallels: toggle(audience.parallels, value) })}>
        {t(value === 'core' ? 'Core program' : 'Intensive')}
      </Checkbox>)}</div>
    </fieldset>
  </div>
}

/** How the bot's message will look in the chat. */
export function TelegramPreview({ image, texts, buttons, lang }: { image?: string; texts: Texts; buttons: MessageButton[][]; lang: MessageLang }) {
  const t = useT()
  const text = pickText(texts, lang)
  return <div className="telegram" aria-label={t('Preview')}>
    <div className="telegram-bar">21ID<small>{t('bot')}</small></div>
    <div className="telegram-chat">
      {text || image ? <div className="telegram-bubble" data-image={image ? true : undefined}>{image && <img src={encodeURI(image)} alt={t('Image')} />}{text && <p>{text}</p>}<time aria-hidden>12:00</time></div>
        : <p className="telegram-empty">{t('Write a message to see it here.')}</p>}
      {(text || image) && buttons.map((row, index) => <div key={index} className="telegram-row">{row.map((button, column) => {
        const Kind = button.type === 'web_app' ? AppWindow : ArrowUpRight
        return <span key={column} className="telegram-button" data-style={button.style}>
          {button.icon_custom_emoji_id && <Sticker size={14} aria-label={t('Custom emoji')} />}
          <span>{pickText(button.labels, lang) || t('Button label')}</span>
          <Kind className="telegram-kind" size={11} aria-hidden />
        </span>
      })}</div>)}
    </div>
    {text && !texts[lang] && <p className="muted">{t('No text in this language. Students see the text shown here.')}</p>}
  </div>
}
