import { useState } from 'react'
import { adminAppAi, aiModels, saveAi, usd } from '../../api-ai'
import type { AiAppData, AiModelName, AiSettingsData } from '../../api-ai'
import { AiUsage } from '../../components/ai-usage'
import { Button, Checkbox, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, ReasonDialog, useAction, useResource } from './shared'

const number = (form: FormData, name: string) => Number(form.get(name))
/** An empty field follows the value for all apps. */
const optional = (form: FormData, name: string) => String(form.get(name) ?? '').trim() === '' ? null : number(form, name)

const thinking = [['off', 'Off'], ['low', 'Low: for models that always think'], ['default', 'As the model decides']] as const

/** AI for every mini-app: on or off, money, and which provider model each of our names means. */
export function AiSettings({ account }: { account: string }) {
  const t = useT()
  const resource = useResource<AiSettingsData>('/admin/ai', account)
  const state = useAction()
  const [change, setChange] = useState<object>()
  // A new form once the saved values are back.
  const [saved, setSaved] = useState(0)
  function read(form: FormData) {
    setChange({
      enabled: form.has('enabled'), cap_usd: number(form, 'cap_usd'), app_budget_usd: number(form, 'app_budget_usd'), student_day: number(form, 'student_day'),
      models: Object.fromEntries(aiModels.map(name => [name, {
        provider_id: String(form.get(`${name} provider_id`)).trim(), input_usd: number(form, `${name} input_usd`), output_usd: number(form, `${name} output_usd`),
        sampling: form.has(`${name} sampling`), forced_tools: form.has(`${name} forced_tools`), thinking: form.get(`${name} thinking`),
      }])),
    })
  }
  return <>
    {state.notice}
    <Loaded resource={resource}>{data => <>
      {!data.configured && <p className="notice">{t('The server has no Anthropic key, so AI answers “unavailable”. An operator sets ANTHROPIC_API_KEY.')}</p>}
      <Panel title={t('AI this month')}>
        <dl className="facts">
          <div><dt>{t('Spent by all apps')}</dt><dd>{t('{spent} of {budget}', { spent: usd(data.usage.spent_usd), budget: usd(data.cap_usd) })}</dd></div>
          <div><dt>{t('Requests')}</dt><dd>{data.usage.requests}</dd></div>
          <div><dt>{t('Tokens in')}</dt><dd>{data.usage.input_tokens}</dd></div>
          <div><dt>{t('Tokens out')}</dt><dd>{data.usage.output_tokens}</dd></div>
        </dl>
      </Panel>
      <Form key={saved} submit={read}>
        <Panel title={t('Limits')}>
          <p className="muted">{t('Only numbers are kept about each request, never what was asked or answered.')}</p>
          <div className="form">
            <Checkbox name="enabled" defaultChecked={data.enabled}>{t('Mini-apps may use AI')}</Checkbox>
            <label>{t('All apps together, US dollars a month')}<input name="cap_usd" type="number" min={0} max={10000} step="0.01" required defaultValue={data.cap_usd} /></label>
            <label>{t('One app, US dollars a month')}<input name="app_budget_usd" type="number" min={0} max={10000} step="0.01" required defaultValue={data.app_budget_usd} /></label>
            <label>{t('One student in one app, requests a day')}<input name="student_day" type="number" min={0} max={10000} step={1} required defaultValue={data.student_day} /></label>
          </div>
        </Panel>
        {aiModels.map(name => <Panel key={name} title={name}>
          <p className="muted">{t(name === '21id-fast' ? 'Every new app may use this model.' : 'An app may use this model only after you allow it on its page.')}</p>
          <div className="form">
            <label>{t('Anthropic model')}<input name={`${name} provider_id`} required maxLength={87} pattern="claude-[a-z0-9.\-]+" autoCapitalize="none" spellCheck={false} defaultValue={data.models[name].provider_id} /></label>
            <label>{t('Input, US dollars per million tokens')}<input name={`${name} input_usd`} type="number" min={0.001} max={1000} step="0.001" required defaultValue={data.models[name].input_usd} /></label>
            <label>{t('Output, US dollars per million tokens')}<input name={`${name} output_usd`} type="number" min={0.001} max={1000} step="0.001" required defaultValue={data.models[name].output_usd} /></label>
            <label>{t('Hidden reasoning, paid as output')}<select name={`${name} thinking`} defaultValue={data.models[name].thinking}>{thinking.map(([value, title]) => <option key={value} value={value}>{t(title)}</option>)}</select></label>
            <Checkbox name={`${name} forced_tools`} defaultChecked={data.models[name].forced_tools}>{t('Can be made to call a tool')}</Checkbox>
            <Checkbox name={`${name} sampling`} defaultChecked={data.models[name].sampling}>{t('Accepts temperature')}</Checkbox>
          </div>
        </Panel>)}
        <p className="muted">{t('Check the id, prices and abilities of a model before you change it.')} <a href="https://platform.claude.com/docs/en/about-claude/pricing" target="_blank" rel="noopener noreferrer">{t('Anthropic prices')}</a></p>
        <div><Button type="submit" variant="primary" disabled={state.busy}>{t('Save')}</Button></div>
      </Form>
    </>}</Loaded>
    {change && <ReasonDialog title={t('Change the AI settings?')} confirm={t('Save')} close={() => setChange(undefined)} submit={reason => {
      const body = { ...change, reason }
      setChange(undefined)
      void state.run(() => saveAi('/admin/ai', body, account)).then(done => { if (done) { resource.reload(); setSaved(value => value + 1) } })
    }} />}
  </>
}

/** The AI tab of one app. */
export function AppAi({ id, account, name }: { id: string; account: string; name: string }) {
  const t = useT()
  const path = adminAppAi(id)
  const resource = useResource<AiAppData>(path, account)
  const state = useAction()
  const [change, setChange] = useState<object>()
  const [saved, setSaved] = useState(0)
  return <>
    {state.notice}
    <Loaded resource={resource}>{data => <>
      {!data.declared && <p className="muted">{t('This app does not ask for AI. The limits below apply once its developer adds the permission and it is approved.')}</p>}
      {data.declared && !data.available && <p className="notice">{t('AI is off for all apps.')} <a href="/admin/settings/ai">{t('AI settings')}</a></p>}
      <Panel title={t('AI this month')}><AiUsage data={data} /></Panel>
      <Panel title={t('Limits')}>
        <p className="muted">{t('Empty fields follow the values for all apps.')}</p>
        <Form key={saved} submit={form => setChange({
          enabled: form.has('enabled'), budget_usd: optional(form, 'budget_usd'), student_day: optional(form, 'student_day'),
          models: aiModels.filter((model: AiModelName) => form.has(model)),
        })}>
          <Checkbox name="enabled" defaultChecked={data.enabled}>{t('This app may use AI')}</Checkbox>
          <label>{t('US dollars a month')}<input name="budget_usd" type="number" min={0} max={10000} step="0.01" defaultValue={data.own.budget_usd ?? ''} placeholder={String(data.budget_usd)} /></label>
          <label>{t('Requests per student a day')}<input name="student_day" type="number" min={0} max={10000} step={1} defaultValue={data.own.student_day ?? ''} placeholder={String(data.student_day)} /></label>
          {aiModels.map(model => <Checkbox key={model} name={model} defaultChecked={data.models.includes(model)}>{t('May use {model}', { model })}</Checkbox>)}
          <div><Button type="submit" variant="primary" disabled={state.busy}>{t('Save')}</Button></div>
        </Form>
      </Panel>
    </>}</Loaded>
    {change && <ReasonDialog title={t('Change AI for {name}?', { name })} confirm={t('Save')} close={() => setChange(undefined)} submit={reason => {
      const body = { ...change, reason }
      setChange(undefined)
      void state.run(() => saveAi(path, body, account)).then(done => { if (done) { resource.reload(); setSaved(value => value + 1) } })
    }} />}
  </>
}
