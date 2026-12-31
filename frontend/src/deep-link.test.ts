import { describe, expect, it, vi } from 'vitest'
import { RequestError } from './api'
import { openSession, startPath, studentNickname } from './deep-link'

describe('student deep links', () => {
  it('turns a startapp launch into the student address', () => {
    expect(startPath('/', '', 'student_Sample')).toBe('/students/sample')
    expect(startPath('/', '?tgWebAppStartParam=student_sample')).toBe('/students/sample')
    expect(studentNickname('/students/sample')).toBe('sample')
  })

  it('ignores malformed parameters and keeps explicit addresses', () => {
    expect(startPath('/', '', 'student_../admin')).toBe('/')
    expect(startPath('/', '', 'student_toolongname')).toBe('/')
    expect(startPath('/card', '', 'student_sample')).toBe('/card')
    expect(startPath('/signin', '')).toBe('/')
    expect(startPath('/signin', '?challenge=abc')).toBe('/signin')
    expect(studentNickname('/students/sample/extra')).toBeUndefined()
  })

  it('uses an existing session without signing in again', async () => {
    const telegram = vi.fn()
    await openSession(async () => undefined, telegram)
    expect(telegram).not.toHaveBeenCalled()
  })

  it('falls back to Telegram data only without a session', async () => {
    const telegram = vi.fn(async () => undefined)
    await openSession(async () => { throw new RequestError(401, 'Sign in') }, telegram)
    expect(telegram).toHaveBeenCalledOnce()
    telegram.mockClear()
    await expect(openSession(async () => { throw new RequestError(500, 'Down') }, telegram)).rejects.toThrow('Down')
    expect(telegram).not.toHaveBeenCalled()
  })
})
