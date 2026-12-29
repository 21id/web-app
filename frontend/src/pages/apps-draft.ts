import type { ApplicationInput } from '../applications'

/** An unfinished request stays in this tab only, one per account and app, and holds nothing but the form's fields. */
export const draftKey = (account: string, app = 'new') => `21id:app-draft:${account}:${app}`

function storage() {
  try {
    return globalThis.sessionStorage as Storage | undefined
  } catch {
    // The form still works without a copy when the browser blocks storage.
    return undefined
  }
}

/** `initial` is what the form starts from: a draft of an app that has changed since is dropped. */
export function readDraft(key: string, initial: ApplicationInput): ApplicationInput | undefined {
  try {
    const saved = JSON.parse(storage()?.getItem(key) ?? 'null') as { from: string; input: ApplicationInput } | null
    if (saved?.from === JSON.stringify(initial)) return { ...initial, ...saved.input }
  } catch {
    // An unreadable draft is no draft.
  }
  return undefined
}

export function writeDraft(key: string, initial: ApplicationInput, input: ApplicationInput) {
  const from = JSON.stringify(initial)
  if (JSON.stringify(input) === from) return clearDraft(key)
  const fields = Object.fromEntries(Object.keys(initial).map(field => [field, input[field as keyof ApplicationInput]]))
  try {
    storage()?.setItem(key, JSON.stringify({ from, input: fields }))
  } catch {
    // A full storage must not stop the form.
  }
}

export function clearDraft(key: string) {
  storage()?.removeItem(key)
}
