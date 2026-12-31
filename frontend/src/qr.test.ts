import { describe, expect, it } from 'vitest'
import { qrToken, scanToken } from './qr'

const origin = 'http://127.0.0.1:8765'
const token = 'aB01_-'.repeat(7) + 'Z'

describe('21ID sign-in QR links', () => {
  it('accepts an exact portal link or a link from the current origin', () => {
    expect(scanToken(`https://app.21id.uz/scan#${token}`, origin)).toBe(token)
    expect(scanToken(`  ${origin}/scan#${token}  `, origin)).toBe(token)
    expect(qrToken(`#${token}`)).toBe(token)
  })

  it('accepts terminal UUID links only on the auth /auth/scan route', () => {
    const id = '3f2b8c1e-5d4a-4b7e-9a10-1c2d3e4f5a6b'
    expect(scanToken(`https://auth.21id.uz/auth/scan#${id}`, origin)).toBe(id)
    expect(scanToken(`https://app.21id.uz/scan#${id}`, origin)).toBe(id)
    expect(scanToken(`https://auth.21id.uz/auth/scan#${token}`, origin)).toBe('')
    expect(scanToken(`https://auth.21id.uz/scan#${id}`, origin)).toBe('')
    expect(scanToken(`https://auth.21id.uz/auth/scan#${id.toUpperCase()}`, origin)).toBe('')
    expect(scanToken(`${origin}/auth/scan#${id}`, origin)).toBe(id)
    expect(scanToken(`${origin}/auth/scan#${token}`, origin)).toBe('')
    expect(scanToken(`https://example.org/auth/scan#${id}`, origin)).toBe('')
  })

  it('rejects foreign origins, user info, unexpected routes, queries and invalid fragments', () => {
    for (const url of [
      `https://example.org/scan#${token}`,
      `https://app.21id.uz.example.org/scan#${token}`,
      `https://student@app.21id.uz/scan#${token}`,
      `https://app.21id.uz/p/scan#${token}`,
      `https://app.21id.uz/scan?token=${token}`,
      `https://app.21id.uz/scan?view=1#${token}`,
      `https://app.21id.uz/scan#${token}.`,
    ]) expect(scanToken(url, origin)).toBe('')
    expect(qrToken(`#${token.slice(1)}`)).toBe('')
    expect(qrToken(token)).toBe('')
  })
})
