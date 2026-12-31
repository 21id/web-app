/** The browser parts jsdom lacks: camera, canvas, image decoding and passkeys. */
import { vi } from 'vitest'

export class FakeStream {
  stopped = false
  getTracks() { return [{ stop: () => { this.stopped = true } }] }
}

export function fakeCamera(open: () => Promise<FakeStream> = async () => new FakeStream()) {
  const getUserMedia = vi.fn(open)
  vi.stubGlobal('MediaStream', FakeStream)
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } })
  return getUserMedia
}

export const noCamera = () => Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined })

/** A canvas that "draws" and encodes, and a video that has a picture. */
export function fakeCanvas() {
  const context = { drawImage: vi.fn(), fillRect: vi.fn(), fillStyle: '', getImageData: (_x: number, _y: number, width: number, height: number) => ({ data: new Uint8ClampedArray(4), width, height }) }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as unknown as CanvasRenderingContext2D & GPUCanvasContext)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(new Blob(['jpeg'], { type: 'image/jpeg' })))
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
  for (const [name, value] of [['videoWidth', 640], ['videoHeight', 480]] as const) vi.spyOn(HTMLVideoElement.prototype, name, 'get').mockReturnValue(value)
  vi.spyOn(HTMLMediaElement.prototype, 'readyState', 'get').mockReturnValue(4)
  return context
}

export function fakeImages(width: number, height: number, decode: () => Promise<void> = async () => undefined) {
  Object.assign(URL, { createObjectURL: () => 'blob:image', revokeObjectURL: () => undefined })
  HTMLImageElement.prototype.decode = decode
  vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(width)
  vi.spyOn(HTMLImageElement.prototype, 'naturalHeight', 'get').mockReturnValue(height)
}

export function fakePasskeys() {
  class Credential { toJSON() { return { id: 'credential' } } }
  const make = vi.fn(async (): Promise<unknown> => new Credential())
  vi.stubGlobal('PublicKeyCredential', Object.assign(Credential, {
    parseRequestOptionsFromJSON: (value: unknown) => value,
    parseCreationOptionsFromJSON: (value: unknown) => value,
  }))
  Object.defineProperty(navigator, 'credentials', { configurable: true, value: { create: make, get: make } })
  return make
}

/** Picks files in a file input the way the browser does. */
export function choose(input: HTMLInputElement, file: File) {
  Object.defineProperty(input, 'files', { configurable: true, value: [file] })
  return new Event('change', { bubbles: true })
}
