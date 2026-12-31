// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RequestError } from '../api'
import { EmailCode } from './email-code'

const host = document.createElement('div')
const start = vi.fn<(nickname: string) => Promise<{ id: string }>>()
const verify = vi.fn<(id: string, code: string) => Promise<void>>()
const complete = vi.fn()
let root: Root

const button = (text: string) => [...host.querySelectorAll('button')].find(node => node.textContent?.startsWith(text))
const input = () => host.querySelector<HTMLInputElement>('input')
const submit = () => act(async () => { host.querySelector('form')!.requestSubmit() })
async function enter(code: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input(), code)
    input()!.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await submit()
}
const wrong = (attempts_left: number) => new RequestError(400, 'x', 'email_code_invalid', { attempts_left })

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.useFakeTimers()
  document.body.append(host)
  start.mockResolvedValue({ id: 'first' })
  root = createRoot(host)
  await act(async () => root.render(<EmailCode nickname="sample" start={start} verify={verify} complete={complete} />))
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

describe('email code', () => {
  it('says how many tries are left and empties the field', async () => {
    await submit()
    verify.mockRejectedValueOnce(wrong(2))
    await enter('111111')
    expect(host.textContent).toContain('Wrong code. Tries left: 2.')
    expect(input()!.value).toBe('')
    expect(complete).not.toHaveBeenCalled()
  })

  it.each([
    ['no tries are left', wrong(0), 'No tries left. Request a new code.'],
    ['the code is too old', new RequestError(410, 'x', 'email_code_expired'), 'This code no longer works. Request a new one.'],
  ])('asks for a new code once %s', async (_case, reason, text) => {
    await submit()
    verify.mockRejectedValueOnce(reason)
    await enter('111111')
    expect(host.textContent).toContain(text)
    expect(input()).toBeNull()
    expect(button('Verify code')).toBeUndefined()

    // The server sends one code a minute; the button counts down instead of failing.
    expect(button('New code in')!.disabled).toBe(true)
    await act(async () => { vi.advanceTimersByTime(61_000) })
    start.mockResolvedValue({ id: 'second' })
    await act(async () => { button('Request a new code')!.click() })
    verify.mockResolvedValueOnce()
    await enter('222222')
    expect(verify).toHaveBeenLastCalledWith('second', '222222', expect.anything())
    expect(complete).toHaveBeenCalledOnce()
  })

  it('counts down the wait the server asks for', async () => {
    start.mockRejectedValueOnce(new RequestError(429, 'Please wait a moment.', 'rate_limited', { retry_after: 42 }))
    await submit()
    expect(button('New code in 0:42')!.disabled).toBe(true)
    await act(async () => { vi.advanceTimersByTime(43_000) })
    expect(button('Send code')!.disabled).toBe(false)
  })
})
