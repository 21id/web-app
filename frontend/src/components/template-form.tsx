import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useT } from '../i18n'
import { Button, ErrorMessage } from './ui'

type ScalarType = 'string' | 'integer' | 'number' | 'boolean'
export type Scalar = { type: ScalarType; max_length: number; minimum: number; maximum: number }
export type TemplateContent = { text: string; fields: Record<string, Scalar> }
const defaults = (): Scalar => ({ type: 'string', max_length: 200, minimum: -1000000, maximum: 1000000 })
const hasControlCharacters = (text: string) => {
  for (const character of text) {
    const codePoint = character.codePointAt(0)!
    if (codePoint < 32 && codePoint !== 10) return true
  }
  return false
}

/** Writes a message text with typed fields. `submit` answers whether it was saved; only then is the form emptied. */
export function TemplateForm({ start, busy, label, children, submit }: {
  start?: TemplateContent; busy: boolean; label: string; children?: ReactNode; submit: (content: TemplateContent, form: FormData) => Promise<boolean>
}) {
  const t = useT()
  const [text, setText] = useState(start?.text ?? '')
  const [fields, setFields] = useState<Record<string, Scalar>>(start?.fields ?? {})
  const [samples, setSamples] = useState<Record<string, string>>({})
  const names = [...new Set(Array.from(text.matchAll(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g), match => match[1]))]
  const invalid = /[{}]/.test(text.replace(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g, '')) || hasControlCharacters(text) || names.length > 30
  function update(name: string, patch: Partial<Scalar>) {
    setFields(previous => ({ ...previous, [name]: { ...(previous[name] ?? defaults()), ...patch } }))
  }
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (invalid || busy) return
    const form = event.currentTarget
    const saved = await submit({ text, fields: Object.fromEntries(names.map(name => [name, fields[name] ?? defaults()])) }, new FormData(form))
    if (!saved) return
    form.reset()
    setText('')
    setFields({})
    setSamples({})
  }
  return <form className="form" onSubmit={event => { void send(event) }}>
    <label>{t('Message template')}<textarea required maxLength={3000} rows={5} autoFocus={start !== undefined} value={text} onChange={event => setText(event.target.value)} /></label>
    {names.map(name => {
      const field = fields[name] ?? defaults()
      return <fieldset key={name}><legend>{name}</legend><div className="field-grid">
        <label>{t('Value type')}<select value={field.type} onChange={event => update(name, { type: event.target.value as ScalarType })}>
          <option value="string">{t('Text')}</option><option value="integer">{t('Whole number')}</option><option value="number">{t('Number')}</option><option value="boolean">{t('Yes or no')}</option></select></label>
        {field.type === 'string' && <label>{t('Maximum characters')}<input required type="number" min={1} max={1000} value={field.max_length} onChange={event => update(name, { max_length: event.target.valueAsNumber })} /></label>}
        {(field.type === 'integer' || field.type === 'number') && <><label>{t('Minimum')}<input required type="number" step="any" min={-1000000} max={field.maximum} value={field.minimum} onChange={event => update(name, { minimum: event.target.valueAsNumber })} /></label><label>{t('Maximum')}<input required type="number" step="any" min={field.minimum} max={1000000} value={field.maximum} onChange={event => update(name, { maximum: event.target.valueAsNumber })} /></label></>}
        <label>{t('Preview value')}{field.type === 'boolean' ? <select value={samples[name] ?? 'false'} onChange={event => setSamples(previous => ({ ...previous, [name]: event.target.value }))}><option>false</option><option>true</option></select> : <input type={field.type === 'string' ? 'text' : 'number'} step={field.type === 'integer' ? 1 : 'any'} maxLength={field.type === 'string' ? field.max_length : undefined} min={field.minimum} max={field.maximum} value={samples[name] ?? ''} onChange={event => setSamples(previous => ({ ...previous, [name]: event.target.value }))} />}</label>
      </div></fieldset>
    })}
    {text && <div><strong>{t('Plain-text preview')}</strong><pre tabIndex={0} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{text.replace(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g, (_, name: string) => samples[name] ?? (fields[name]?.type === 'boolean' ? 'false' : `[${name}]`))}</pre></div>}
    {invalid && <ErrorMessage>{t('Use only literal {placeholder} placeholders, no other braces or control characters, and at most 30 fields.', { placeholder: '{{identifier}}' })}</ErrorMessage>}
    {children}
    <Button type="submit" variant="primary" disabled={busy || invalid}>{busy ? t('Submitting…') : label}</Button>
  </form>
}
