import { useCallback, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, RequestError } from '../api'
import type { Blocker, BlockerItem, Deletion } from '../api-deletion'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { LoadState, useResource } from '../pages/developer-ui'
import { EmailCode, hasSchoolEmail } from './email-code'
import { Button, Dialog, ErrorMessage } from './ui'
import { useConfirm } from './use-confirm'

const lines: Record<Blocker['code'], string> = {
  card_order_late_payment: 'A cancelled order can still receive a payment. You can delete your account after {date}.',
  card_order_open: 'A card order is unfinished or waits for a refund. Cancel the unpaid order, or wait until it is handed over or refunded; ask support if it is stuck.',
  community_owner: 'You own communities. Transfer ownership in Telegram, or give up ownership here.',
  app_published: 'You have published apps. Withdraw each one, or hand it to one of its managers.',
  global_admin: 'This is a global administrator account. Ask the operator to remove the role first.',
}

const links: Partial<Record<Blocker['code'], [string, string]>> = {
  card_order_open: ['/physical', 'Open card orders'],
  card_order_late_payment: ['/physical', 'Open card orders'],
  community_owner: ['/communities/manage', 'My communities'],
}

type Act = (path: string, body?: unknown) => Promise<void>

function PublishedApp({ app, act, busy }: { app: BlockerItem; act: Act; busy: boolean }) {
  const t = useT()
  const [manager, setManager] = useState('')
  const [withdrawing, setWithdrawing] = useState(false)
  const [name, setName] = useState('')
  const chosen = manager || app.managers?.[0] || ''
  const path = `/me/deletion/apps/${encodeURIComponent(app.id)}`
  return <li className="blocker-item">
    <strong>{app.name}</strong>
    {app.offered_to && <p className="muted" role="status">{t('Waiting for {nickname} to accept.', { nickname: app.offered_to })}</p>}
    {app.managers?.length ? <div className="blocker-offer">
      <label>{t('Hand over to a manager')}<select value={chosen} onChange={event => setManager(event.target.value)}>{app.managers.map(value => <option key={value}>{value}</option>)}</select></label>
      <Button disabled={busy} onClick={() => { void act(`${path}/handover`, { manager: chosen }) }}>{t('Offer the app')}</Button>
    </div> : <p className="muted">{t('Add a manager to the app first.')} <a href={`/apps/manage/${encodeURIComponent(app.id)}`}>{t('Open')}</a></p>}
    {!withdrawing ? <div><Button variant="danger" disabled={busy} onClick={() => setWithdrawing(true)}>{t('Withdraw app')}</Button></div>
      : <form className="form" onSubmit={event => { event.preventDefault(); void act(`${path}/withdraw`, { confirm: name }) }}>
        <p>{t('Withdraw {name}? Sign-ins stop and its tokens are revoked. Its mini-app and widgets disappear and its data here is erased. The short name stays reserved. This cannot be undone.', { name: app.name })}</p>
        {app.hosted && <p>{t('Data stored on the app host is erased too; this can take a few minutes.')}</p>}
        <label>{t('Type the app name to confirm')}<input value={name} autoComplete="off" spellCheck={false} onChange={event => setName(event.target.value)} /></label>
        <div className="dialog-actions">
          <Button onClick={() => setWithdrawing(false)}>{t('Cancel')}</Button>
          <Button type="submit" variant="danger" disabled={busy || name.trim().toLowerCase() !== app.name.trim().toLowerCase()}>{t('Withdraw app')}</Button>
        </div>
      </form>}
  </li>
}

export function DeleteAccount({ account, changed, close }: { account: string; changed: (deletion: Deletion) => void; close: () => void }) {
  const t = useT()
  const state = useResource(useCallback(async () => {
    const row = await api<Deletion>('/me/deletion', 'GET', undefined, account)
    if (row.state !== 'none') changed(row)
    return row
  }, [account, changed]))
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const confirm = useConfirm()
  const { locale } = useLocale()
  // Deleting at once also needs a code from the school email.
  const [mailing, setMailing] = useState(false)
  const result = useRef<Deletion>(undefined)
  const deletion = state.data
  const staff = Boolean(deletion) && !hasSchoolEmail(deletion!.nickname)
  const matches = Boolean(deletion) && typed.trim().toLowerCase() === deletion!.nickname.toLowerCase()

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (problem) {
      setError((problem as Error).message)
      if (problem instanceof RequestError && problem.code === 'deletion_blocked') state.reload()
    } finally {
      setBusy(false)
    }
  }
  const act: Act = (path, body) => run(async () => {
    await api(path, 'POST', body, account)
    state.reload()
  })
  const done = (value: Deletion) => {
    changed(value)
    // The page behind shows the request now; a dialog left open would cover it.
    close()
  }
  const schedule = () => run(async () => { done(await api<Deletion>('/me/deletion', 'POST', { confirm: typed.trim(), immediately: false }, account)) })

  return <Dialog title={t('Delete account')} className="delete-account" close={close}>
    <p>{staff ? t('Deletes your 21ID account and the data you gave 21ID.') : t('Deletes your 21ID account and the data you gave 21ID. Your School 21 record (nickname, campus, wave) stays, because it is open data.')}</p>
    <p>{t('Face ID is erased and apps and terminals are locked at once. Everything else is erased after 7 days; until then you can sign in and cancel.')}</p>
    <p className="muted">{t('Records of card orders and payments (amounts, dates and payment numbers) are kept without your name; how long is not set.')}</p>
    <p className="muted">{t('Data already given to apps you connected stays with them; ask each app to delete it.')}</p>
    <ErrorMessage>{error}</ErrorMessage>
    {!deletion ? <LoadState error={state.error} loading={t('Loading…')} retry={state.reload} />
      : deletion.blockers?.length ? <>
        <p className="notice">{t('Finish the steps below, then delete your account.')}</p>
        <ul className="blockers">{deletion.blockers.map(blocker => {
          const link = links[blocker.code]
          return <li key={blocker.code}>
            <p>{t(lines[blocker.code], { date: formatDate(blocker.until ?? '', locale, { dateStyle: 'long', timeStyle: 'short' }) })}</p>
            {blocker.code === 'app_published' ? <ul className="blockers">{blocker.items?.map(app => <PublishedApp key={app.id} app={app} act={act} busy={busy} />)}</ul>
              : blocker.code === 'community_owner' ? <ul className="blockers">{blocker.items?.map(item => <li key={item.id} className="blocker-community">
                <strong>{item.name}</strong>
                <Button disabled={busy} onClick={() => confirm.ask(t('You will no longer own {name}. The community stays; its Telegram owner can connect it again.', { name: item.name }), () => { void act(`/me/deletion/communities/${encodeURIComponent(item.id)}/release`) })}>{t('Give up ownership')}</Button>
              </li>)}</ul>
              : blocker.names.length > 0 && <p>{blocker.names.join(', ')}</p>}
            {link && <a className="button secondary" href={link[0]}>{t(link[1])}</a>}
          </li>
        })}</ul>
        <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button><Button variant="primary" disabled={busy} onClick={state.reload}>{t('Check again')}</Button></div>
      </>
      : mailing ? <>
        <EmailCode auto nickname={deletion.nickname} action={t('Delete now')}
          start={() => api<{ id: string; demo_code?: string }>('/me/deletion/code', 'POST', undefined, account)}
          verify={async (codeId, code) => { result.current = await api<Deletion>('/me/deletion', 'POST', { confirm: typed.trim(), immediately: true, code_id: codeId, code }, account) }}
          complete={() => done(result.current!)} />
        <Button onClick={() => setMailing(false)}>{t('Cancel')}</Button>
      </>
      : <form className="form" onSubmit={(event: FormEvent) => { event.preventDefault(); if (matches) void schedule() }}>
        <label>{t('Type your nickname {nickname} to confirm', { nickname: deletion.nickname })}<input value={typed} autoComplete="off" autoCapitalize="none" spellCheck={false} onChange={event => setTyped(event.target.value)} /></label>
        <div className="dialog-actions">
          <Button onClick={close}>{t('Cancel')}</Button>
          {!staff && <Button variant="danger" disabled={busy || !matches} onClick={() => confirm.ask(t('Delete now cannot be undone.'), () => setMailing(true))}>{t('Delete now')}</Button>}
          <Button type="submit" variant="danger" disabled={busy || !matches}>{t('Delete in 7 days')}</Button>
        </div>
      </form>}
    {confirm.dialog}
  </Dialog>
}
