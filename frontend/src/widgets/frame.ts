import { frameOrigin } from '../mini/protocol'
import type { Size } from './layout'
import { openPath } from './open-path'

/** The portal's side of one widget frame. The widget is not trusted: it runs without an origin,
    hears only what is sent here, and may only ask for new data or for its app to be opened. */
export interface View { size: Size; theme: 'light' | 'dark'; lang: string }
export interface Connection {
  update: (view: View) => void
  data: (data: unknown, at: string) => void
  error: (code: string) => void
  stop: () => void
}

/** An app's address that may be framed; never the portal itself. */
export const frameAddress = (url: string) => frameOrigin(url, location) !== null

/** With `demo` the frame gets that and nothing else. `gone` comes once, and the connection is over. */
export function connectFrame(frame: HTMLIFrameElement, view: View, demo: { data?: unknown } | undefined,
  on: { ready: () => void; gone: () => void; unsupported: () => void; refresh: () => void; open: (path?: string) => void }, wait = 10_000): Connection {
  let port: MessagePort | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  const init = () => port?.postMessage({ type: '21id:widget-init', ...view, demo: demo !== undefined })
  const data = (value: unknown, at: string) => port?.postMessage({ type: '21id:widget-data', data: value, at })
  function stop() {
    clearTimeout(timer)
    window.removeEventListener('message', receive)
    frame.removeEventListener('load', loaded)
    port?.close()
    port = undefined
  }
  function gone() {
    stop()
    on.gone()
  }
  // Counted from the load: a frame below the screen has not started yet.
  function loaded() {
    if (!port) timer = setTimeout(gone, wait)
  }
  function receive(event: MessageEvent) {
    if (event.source !== frame.contentWindow || event.origin !== 'null') return
    // The host page found that this browser cannot contain a widget; it starts nothing.
    if (event.data?.type === '21id:widget-unsupported') { stop(); on.unsupported(); return }
    if (event.data?.type === '21id:widget-gone') { gone(); return }
    if (event.data?.type !== '21id:widget-ready' || port) return
    clearTimeout(timer)
    const channel = new MessageChannel()
    port = channel.port1
    port.onmessage = ({ data: message }) => {
      if (message?.type === '21id:widget-refresh') on.refresh()
      else if (message?.type === '21id:widget-open') {
        const path = openPath(message.path, frame.src)
        if (message.path === undefined || path) on.open(path)
      }
    }
    // '*' is needed: the frame has no origin to name.
    frame.contentWindow!.postMessage({ type: '21id:widget-port' }, '*', [channel.port2])
    init()
    if (demo && 'data' in demo) data(demo.data, new Date().toISOString())
    on.ready()
  }
  window.addEventListener('message', receive)
  frame.addEventListener('load', loaded)
  return {
    update(next) { view = next; init() },
    data,
    error: code => port?.postMessage({ type: '21id:widget-error', code }),
    stop,
  }
}
