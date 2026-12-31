import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import { ContactsFields, contactsPayload } from '../components/contacts-form'
import type { Contacts } from '../components/contacts-form'
import { CardIssueState, issueCard } from './card'
import { CardPortrait } from './card-front'
import { CardSummary } from './onboarding'
import { EndSessionsDialog } from './profile-security'

const buttons = vi.hoisted(() => new Map<string, () => unknown>())
vi.mock('../components/ui', async importOriginal => {
  const actual = await importOriginal<typeof import('../components/ui')>()
  return { ...actual, Button: (props: Parameters<typeof actual.Button>[0]) => {
    buttons.set(String(props.children), props.onClick as unknown as () => unknown)
    return actual.Button(props)
  } }
})
afterEach(() => { vi.unstubAllGlobals(); buttons.clear() })

const student = { id: 'student-id', nickname: 'sample', photo_url: '', card: null } as Student
const contacts: Contacts = { telegram: 'sample', phone: null, other: [], sharing: { telegram: 'students', phone: 'nobody', other: 'nobody' } }
const respond = (body: unknown) => vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body))))

describe('card without a photo', () => {
  it('shows the issued card with initials', () => {
    expect(renderToStaticMarkup(<svg><CardPortrait id="portrait" student={student} /></svg>)).toContain('>SA<')
    expect(renderToStaticMarkup(<CardSummary student={student} />)).toContain('It shows your initials until you add a photo.')
  })
})

describe('hiding Telegram', () => {
  it('keeps the private choice in the saved contacts', () => {
    const hidden: Contacts = { ...contacts, sharing: { ...contacts.sharing, telegram: 'nobody' } }
    expect(contactsPayload(hidden).sharing).toEqual({ telegram: 'nobody', phone: 'nobody', other: 'nobody' })
    const html = renderToStaticMarkup(<ContactsFields contacts={hidden} change={vi.fn()} />)
    expect(html.match(/<button[^>]*role="switch"[^>]*>/)?.[0]).toContain('aria-checked="false"')
  })
})

describe('no Telegram username', () => {
  it('offers no switch for what does not exist', () => {
    const html = renderToStaticMarkup(<ContactsFields contacts={{ ...contacts, telegram: null }} change={vi.fn()} />)
    expect(html).not.toContain('Who can see Telegram')
    expect(html).toContain('Who can see your phone')
  })
})

describe('card error', () => {
  it('explains a missing campus or wave setup and does not reload', async () => {
    respond({ steps: [], card_error: 'card_not_configured' })
    const reload = vi.fn()
    const error = await issueCard('student-id', reload)
    expect(reload).not.toHaveBeenCalled()
    const html = renderToStaticMarkup(<CardIssueState error={error} retry={vi.fn()} />)
    expect(html).toContain('Your campus or wave is not set up for cards yet.')
    expect(html).toContain('role="alert"')
  })
})

describe('ending sessions', () => {
  it('asks the server to end every session and closes only on success', async () => {
    const save = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    const close = vi.fn()
    renderToStaticMarkup(<EndSessionsDialog save={save} busy={false} error="" close={close} />)
    await buttons.get('End all sessions')!()
    expect(close).not.toHaveBeenCalled()
    await buttons.get('End all sessions')!()
    expect(save).toHaveBeenLastCalledWith('/me/sessions/end', 'POST')
    expect(close).toHaveBeenCalledOnce()
  })
})
