import { useRef, useState } from 'react'
import { ImagePlus } from 'lucide-react'
import { Button, ErrorMessage } from './ui'

/** Picks one image, checks what the server would refuse and hands it over as the form field `file`. */
export function ImageUpload({ label, busy, upload }: { label: string; busy: boolean; upload: (form: FormData) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [error, setError] = useState('')
  function choose(file?: File) {
    if (!file) return
    const refused = !['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024
    setError(refused ? 'Choose a JPEG, PNG or WebP image up to 5 MiB.' : '')
    if (refused) return
    const form = new FormData()
    form.append('file', file)
    upload(form)
  }
  return <>
    <Button icon={ImagePlus} disabled={busy} onClick={() => input.current?.click()}>{label}</Button>
    <input ref={input} type="file" accept="image/jpeg,image/png,image/webp" aria-label={label} hidden onChange={event => {
      const file = event.currentTarget.files?.[0]
      event.currentTarget.value = ''
      choose(file)
    }} />
    <ErrorMessage>{error}</ErrorMessage>
  </>
}
