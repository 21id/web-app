import { useEffect, useState } from 'react'
import { ImagePlus, Send, Trash2, X } from 'lucide-react'
import { api } from '../../api'
import { isMiniAppHost, messageLangs } from '../../api-admin'
import type { Audience, AudienceCount, Broadcast, DeliveryClass, MessageButton, MessageLang, StudentFacets, Texts } from '../../api-admin'
import { Button, Checkbox, Dialog, Panel } from '../../components/ui'
import { localeNames, useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { ButtonBuilder } from './button-builder'
import { AudiencePicker, ClassPicker, Reach, TelegramPreview, className, useAudienceSummary } from './message-parts'
import { MessageStatus } from './messages'
import { Failure, Loaded, useAction, useResource } from './shared'

const textLimit = 3500
/** Telegram's limit for a photo caption, counted like `String.length`. */
const captionLimit = 1024
/** Why everyone must get an essential message, as the server asks for it. */
const reasonLength = 10
const imageTypes = ['image/jpeg', 'image/png', 'image/webp']
const imageBytes = 10 * 1024 * 1024
const tabNames: Record<MessageLang, string> = { en: 'EN', ru: 'RU', uz: 'UZ', uz_new: 'UZ new', tg: 'TG' }
const length = (text: string) => [...text].length

type Draft = { title: string; texts: Texts; buttons: MessageButton[][]; audience: Audience; delivery_class: DeliveryClass }
const empty: Draft = { title: '', texts: {}, buttons: [], audience: { campuses: [], waves: [], parallels: [] }, delivery_class: 'optional' }
const draftOf = (row: Broadcast): Draft => ({ title: row.title, texts: row.texts, buttons: row.buttons, audience: row.audience, delivery_class: row.delivery_class ?? 'optional' })

const filled = (values: Texts) => Object.fromEntries(Object.entries(values).map(([key, value]) => [key, value.trim()]).filter(([, value]) => value)) as Texts
const buttonsOf = (draft: Draft) => draft.buttons.map(row => row.map(({ type, url, labels, style, icon_custom_emoji_id: icon }): MessageButton => (
  { type, url: url.trim(), labels: filled(labels), ...(style ? { style } : {}), ...(icon?.trim() ? { icon_custom_emoji_id: icon.trim() } : {}) })))
const bodyOf = (draft: Draft) => ({ title: draft.title.trim(), texts: filled(draft.texts), buttons: buttonsOf(draft), audience: draft.audience, delivery_class: draft.delivery_class })

const linkPattern = /^https:\/\/[^\s#<>"\\]+$/
const hostOf = (url: string) => { try { return new URL(url).hostname } catch { return '' } }

/** What has to be fixed before the server will accept the draft. */
function problemsOf(draft: Draft, withImage: boolean) {
  const problems: string[] = []
  if (!draft.title.trim()) problems.push('Give the message a title.')
  const texts = Object.values(filled(draft.texts))
  if (!texts.length) problems.push('Write the text in at least one language.')
  if (texts.some(text => length(text) > textLimit)) problems.push('A text is longer than 3500 characters.')
  else if (withImage && texts.some(text => text.length > captionLimit)) problems.push('With an image, a text can be at most 1024 characters.')
  const buttons = buttonsOf(draft).flat()
  if (buttons.some(button => !linkPattern.test(button.url))) problems.push('Every button link must start with https://.')
  if (buttons.some(button => button.type === 'web_app' && linkPattern.test(button.url) && !isMiniAppHost(hostOf(button.url)))) problems.push('A mini-app button must open a 21ID address.')
  if (buttons.some(button => !Object.keys(button.labels).length)) problems.push('Give every button a label.')
  if (buttons.some(button => button.icon_custom_emoji_id && !/^\d+$/.test(button.icon_custom_emoji_id))) problems.push('A custom emoji ID holds digits only.')
  return problems
}

/** Only what differs is sent: a sent message must not receive its unchanged content again. */
function changesOf(row: Broadcast, draft: Draft) {
  const before = bodyOf(draftOf(row))
  const after = bodyOf(draft)
  return Object.fromEntries(Object.entries(after).filter(([key, value]) => JSON.stringify(value) !== JSON.stringify(before[key as keyof typeof before])))
}

function Editor({ account, initial }: { account: string; initial?: Broadcast }) {
  const t = useT()
  const summary = useAudienceSummary()
  const [row, setRow] = useState(initial)
  const [draft, setDraft] = useState<Draft>(initial ? draftOf(initial) : empty)
  const [lang, setLang] = useState<MessageLang>('en')
  /** A newly picked picture, `null` to remove the saved one, `undefined` to keep it. */
  const [picked, setPicked] = useState<{ file: File; url: string } | null>()
  const [pickError, setPickError] = useState<string>()
  const [sendNow, setSendNow] = useState(false)
  const [forNew, setForNew] = useState(initial?.is_default ?? false)
  const [counted, setCounted] = useState<{ key: string; value: AudienceCount }>()
  const [confirm, setConfirm] = useState<{ row: Broadcast; count: AudienceCount }>()
  const [sentToMe, setSentToMe] = useState(false)
  const [reason, setReason] = useState('')
  const action = useAction()
  const facets = useResource<StudentFacets>('/admin/students/facets', account)

  const status = row?.status ?? 'draft'
  // A sent default message can still change for later students.
  const editable = status === 'draft' || Boolean(row?.is_default && status !== 'sending' && status !== 'archived')
  const essential = draft.delivery_class === 'essential'
  // The stored class is counted unless the one on screen may differ from it.
  const audienceKey = JSON.stringify({ audience: draft.audience, ...(essential || row?.delivery_class === 'essential' ? { delivery_class: draft.delivery_class } : {}) })
  const id = row?.id

  useEffect(() => {
    if (!id || status === 'sending') return
    let active = true
    const timer = setTimeout(() => {
      void api<AudienceCount>(`/admin/broadcasts/${id}/audience-count`, 'POST', JSON.parse(audienceKey), account)
        .then(value => { if (active) setCounted({ key: audienceKey, value }) }, () => undefined)
    }, 250)
    return () => { active = false; clearTimeout(timer) }
  }, [id, audienceKey, account, status])

  // Follow the delivery while it runs.
  useEffect(() => {
    if (!id || status !== 'sending') return
    const timer = setInterval(() => {
      void api<Broadcast>(`/admin/broadcasts/${id}`, 'GET', undefined, account).then(setRow, () => undefined)
    }, 3000)
    return () => clearInterval(timer)
  }, [id, status, account])

  const confirmation = useConfirm()
  const image = picked === undefined
    ? row?.image ? `/api/admin/broadcasts/${row.id}/image?v=${row.image.sha256}` : undefined
    : picked?.url
  const problems = problemsOf(draft, Boolean(image))
  const dirty = !row || picked !== undefined || Object.keys(changesOf(row, draft)).length > 0
  const limit = image ? captionLimit : textLimit
  const written = draft.texts[lang] ?? ''
  const count = image ? written.length : length(written)

  useEffect(() => {
    if (!picked) return
    return () => URL.revokeObjectURL(picked.url)
  }, [picked])

  function pick(file?: File | null) {
    if (!file || !editable) return
    const error = !imageTypes.includes(file.type) ? 'Choose a JPEG, PNG or WebP image.' : file.size > imageBytes ? 'Choose an image up to 10 MB.' : undefined
    setPickError(error)
    if (error) return
    setPicked({ file, url: URL.createObjectURL(file) })
    setSentToMe(false)
  }
  const set = (change: Partial<Draft>) => { setDraft(value => ({ ...value, ...change })); setSentToMe(false) }

  async function save(): Promise<Broadcast> {
    if (row && !dirty) return row
    let saved = row
    const keep = (next: Broadcast) => { saved = next; setRow(next) }
    // A removed picture goes first, so that a longer text is accepted.
    if (saved && picked === null) {
      if (saved.image) keep(await api<Broadcast>(`/admin/broadcasts/${saved.id}/image?revision=${saved.revision}`, 'DELETE', undefined, account))
      setPicked(undefined)
    }
    if (!saved) {
      const { delivery_class: kind, ...body } = bodyOf(draft)
      keep(await api<Broadcast>('/admin/broadcasts', 'POST', { ...body, buttons: body.buttons.length ? body.buttons : undefined, ...(kind === 'essential' ? { delivery_class: kind } : {}) }, account))
      history.replaceState(history.state, '', `/admin/messages/${saved!.id}`)
    } else {
      const changes = changesOf(saved, draft)
      if (Object.keys(changes).length) keep(await api<Broadcast>(`/admin/broadcasts/${saved.id}`, 'PATCH', { revision: saved.revision, ...changes }, account))
    }
    if (picked) {
      const form = new FormData()
      form.set('revision', String(saved!.revision))
      form.set('file', picked.file)
      keep(await api<Broadcast>(`/admin/broadcasts/${saved!.id}/image`, 'PUT', form, account))
      setPicked(undefined)
    }
    return saved!
  }

  const setDefault = async (key: string, value: boolean) => setRow(await api<Broadcast>(`/admin/broadcasts/${key}/default`, 'PATCH', { is_default: value }, account))
  const turningOn = forNew && !row?.is_default
  const turningOff = !forNew && Boolean(row?.is_default)

  const review = () => void action.run(async () => {
    const saved = await save()
    if (!sendNow && !turningOn) {
      if (turningOff) await setDefault(saved.id, false)
      return
    }
    const count = await api<AudienceCount>(`/admin/broadcasts/${saved.id}/audience-count`, 'POST', { audience: saved.audience }, account)
    setReason('')
    setConfirm({ row: saved, count })
  })

  const deliver = () => void action.run(async () => {
    const target = confirm!.row
    if (sendNow) {
      setRow(await api<Broadcast>(`/admin/broadcasts/${target.id}/send`, 'POST', { revision: target.revision, ...(essential ? { reason: reason.trim() } : {}) }, account))
      setSendNow(false)
    }
    if (forNew !== target.is_default) await setDefault(target.id, forNew)
    setConfirm(undefined)
  })

  const current = counted?.key === audienceKey ? counted.value : undefined
  const progress = row && row.counts.total ? Math.round((row.counts.total - Math.max(0, row.counts.total - row.counts.delivered - row.counts.failed - row.counts.blocked - (row.counts.emailed ?? 0))) / row.counts.total * 100) : 0

  return <div className="editor">
    <div className="editor-main">
      {row && <div className="page-bar"><MessageStatus row={row} /><small className="mono">{row.created_by}</small></div>}
      {row && status !== 'draft' && <Panel title={t('Delivery')}>
        {status === 'sending' && <div className="progress" role="progressbar" aria-valuenow={progress} aria-valuemin={0} aria-valuemax={100} aria-label={t('Delivery progress')}><i style={{ width: `${progress}%` }} /></div>}
        <dl className="delivery">
          <div><dt>{t('Recipients')}</dt><dd>{row.counts.total}</dd></div>
          <div><dt>{t('Delivered')}</dt><dd>{row.counts.delivered}</dd></div>
          <div><dt>{t('Failed')}</dt><dd>{row.counts.failed}</dd></div>
          <div><dt>{t('Blocked the bot')}</dt><dd>{row.counts.blocked}</dd></div>
          {essential && <div><dt>{t('Emailed')}</dt><dd>{row.counts.emailed ?? 0}</dd></div>}
        </dl>
        {status === 'sending' && <div><Button variant="danger" icon={X} onClick={() => confirmation.ask(t('Cancel sending? Messages already delivered stay; everyone still waiting gets nothing.'), () => { void action.run(async () => setRow(await api<Broadcast>(`/admin/broadcasts/${id}/cancel`, 'POST', undefined, account))) })}>{t('Cancel sending')}</Button></div>}
      </Panel>}
      <Panel title={t('Message')}>
        <div className="form">
          <label>{t('Title (only admins see it)')}<input value={draft.title} maxLength={120} required disabled={status === 'archived'} onChange={event => set({ title: event.target.value })} /></label>
          <div className="lang-tabs" role="tablist" aria-label={t('Language of the text')}>
            {messageLangs.map(value => <button key={value} type="button" role="tab" aria-selected={lang === value} title={localeNames[value]} onClick={() => setLang(value)}>{tabNames[value]}{draft.texts[value]?.trim() && <i aria-label={t('written')} />}</button>)}
          </div>
          <label>{t('Text in {language}', { language: localeNames[lang] })}
            <textarea rows={8} value={written} disabled={!editable} onChange={event => set({ texts: { ...draft.texts, [lang]: event.target.value } })}
              onPaste={event => { const file = event.clipboardData.files[0]; if (file) { event.preventDefault(); pick(file) } }} />
            <small className="char-count" data-over={count > limit || undefined}>{count} / {limit}</small>
          </label>
          <div className="image-drop" role="group" aria-label={t('Image')} tabIndex={editable ? 0 : undefined}
            onDragOver={event => event.preventDefault()}
            onDrop={event => { event.preventDefault(); pick(event.dataTransfer.files[0]) }}
            onPaste={event => pick(event.clipboardData.files[0])}>
            <div className="image-actions">
              <label className="button" aria-disabled={!editable || undefined}>
                <ImagePlus size={16} aria-hidden />{t(image ? 'Replace image' : 'Add image')}
                <input type="file" className="visually-hidden" accept={imageTypes.join(',')} disabled={!editable} onChange={event => { pick(event.target.files?.[0]); event.target.value = '' }} />
              </label>
              {image && <Button icon={Trash2} disabled={!editable} onClick={() => { setPicked(row?.image ? null : undefined); setPickError(undefined); setSentToMe(false) }}>{t('Remove image')}</Button>}
            </div>
            <p className="muted">{t('Choose a file, drop it here or paste it.')}</p>
            {pickError && <p className="problems" role="alert">{t(pickError)}</p>}
          </div>
        </div>
      </Panel>
      <Panel title={t('Buttons')}>
        <ButtonBuilder account={account} rows={draft.buttons} lang={lang} disabled={!editable} change={buttons => set({ buttons })} />
      </Panel>
      <Panel title={t('Audience')}>
        <ClassPicker value={draft.delivery_class} disabled={!editable} welcome={row?.is_default || forNew} change={value => set({ delivery_class: value })} />
        {facets.error !== undefined && <Failure error={facets.error} retry={facets.reload} />}
        <AudiencePicker audience={draft.audience} facets={facets.data} disabled={!editable} change={audience => set({ audience })} />
      </Panel>
    </div>
    <aside className="editor-side">
      <Panel title={t('Preview')}><TelegramPreview image={image} texts={draft.texts} buttons={draft.buttons} lang={lang} /></Panel>
      <Panel title={t('Delivery options')}>
        {status !== 'sending' && <p className="live-count" role="status">{!id ? t('Save the draft to count the recipients.')
          : !current ? t('Counting…') : <><strong>{current.total}</strong> {t('students match now')}</>}</p>}
        {status !== 'sending' && current && <Reach count={current} />}
        <div className="switches">
          <Checkbox role="switch" checked={sendNow} disabled={status !== 'draft'} onChange={event => setSendNow(event.target.checked)}>{t('Send to current students now')}</Checkbox>
          <Checkbox role="switch" checked={forNew} disabled={status === 'archived' || essential} onChange={event => setForNew(event.target.checked)}>{t('Show to new students when they join')}</Checkbox>
        </div>
        {problems.length > 0 && <ul className="problems">{problems.map(text => <li key={text}>{t(text)}</li>)}</ul>}
        <div className="editor-actions">
          <Button variant="primary" icon={Send} disabled={action.busy || status === 'archived' || problems.length > 0 || (!sendNow && !turningOn && !turningOff)} onClick={review}>{t(sendNow || (!turningOn && !turningOff) ? 'Review and send' : turningOff ? 'Turn off for new students' : 'Review and turn on')}</Button>
          <Button disabled={action.busy || status === 'archived' || problems.length > 0} onClick={() => void action.run(async () => {
            const saved = await save()
            await api(`/admin/broadcasts/${saved.id}/test`, 'POST', undefined, account)
            setSentToMe(true)
          })}>{t('Send to me first')}</Button>
          <Button disabled={action.busy || status === 'archived' || problems.length > 0 || !dirty} onClick={() => void action.run(save)}>{t(status === 'draft' ? 'Save draft' : 'Save changes')}</Button>
        </div>
        {sentToMe && <p role="status" className="chip verified">{t('Queued for you. Check Telegram.')}</p>}
        {!confirm && action.notice}
        {row && status !== 'sending' && status !== 'archived' && <div className="editor-end">
          {status === 'draft' && !row.is_default
            ? <Button variant="danger" disabled={action.busy} onClick={() => confirmation.ask(t('Delete this draft?'), () => { void action.run(async () => { await api(`/admin/broadcasts/${row.id}`, 'DELETE', undefined, account); location.assign('/admin/messages') }) })}>{t('Delete draft')}</Button>
            : <Button disabled={action.busy} onClick={() => confirmation.ask(t('Archive this message? New students will no longer get it.'), () => { void action.run(async () => { setRow(await api<Broadcast>(`/admin/broadcasts/${row.id}/archive`, 'POST', undefined, account)); setForNew(false) }) })}>{t('Archive')}</Button>}
        </div>}
      </Panel>
    </aside>
    {confirmation.dialog}
    {confirm && <Dialog title={t(sendNow ? 'Send this message?' : 'Turn on for new students?')} close={() => setConfirm(undefined)}>
      <p className="confirm-title">{confirm.row.title}</p>
      <dl className="management-pairs">
        {sendNow && <div><dt>{t('Recipients now')}</dt><dd><strong>{confirm.count.total}</strong></dd></div>}
        <div><dt>{t('Kind of message')}</dt><dd>{t(className(draft.delivery_class))}</dd></div>
        <div><dt>{t('Audience')}</dt><dd>{summary(confirm.row.audience)}</dd></div>
        <div><dt>{t('Languages')}</dt><dd>{Object.keys(confirm.row.texts).map(key => tabNames[key as MessageLang]).join(', ')}</dd></div>
        <div><dt>{t('New students')}</dt><dd>{t(forNew ? 'Also get it when they join' : 'Do not get it')}</dd></div>
      </dl>
      {sendNow && <Reach count={confirm.count} />}
      {sendNow && essential && <div className="form"><label>{t('Why must everyone get this? At least 10 characters.')}<textarea rows={2} maxLength={240} value={reason} onChange={event => setReason(event.target.value)} /></label></div>}
      <p className="muted">{t('This needs a sign-in from the last few minutes. A sent message cannot be changed or sent again.')}</p>
      {action.error !== undefined && <Failure error={action.error} />}
      <div className="dialog-actions">
        <Button onClick={() => setConfirm(undefined)}>{t('Back')}</Button>
        <Button variant="primary" disabled={action.busy || (sendNow && (!confirm.count.total || (essential && reason.trim().length < reasonLength)))} onClick={deliver}>{sendNow ? t('Send to {count} students', { count: confirm.count.total }) : t('Turn on')}</Button>
      </div>
    </Dialog>}
  </div>
}

function Existing({ account, id }: { account: string; id: string }) {
  const resource = useResource<Broadcast>(`/admin/broadcasts/${encodeURIComponent(id)}`, account)
  return <Loaded resource={resource}>{row => <Editor account={account} initial={row} />}</Loaded>
}

export function MessageEditor({ account, id }: { account: string; id: string }) {
  const t = useT()
  return <>
    <a className="text-button" href="/admin/messages">← {t('Messages')}</a>
    {id === 'new' ? <Editor account={account} /> : <Existing account={account} id={id} />}
  </>
}
