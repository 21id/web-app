import { useT } from '../i18n'
import type { Size } from './layout'

const sizeNames: Record<Size, string> = { small: 'Small', wide: 'Wide', large: 'Large' }

export function SizeChoice({ sizes, size, choose, label }: { sizes: Size[]; size: Size; choose: (size: Size) => void; label: string }) {
  const t = useT()
  return <div className="size-choice" role="group" aria-label={label}>
    {sizes.map(value => <button type="button" key={value} aria-pressed={value === size} onClick={() => choose(value)}>{t(sizeNames[value])}</button>)}
  </div>
}
