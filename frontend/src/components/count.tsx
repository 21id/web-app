import { useEffect, useState } from 'react'

/** Counts up once when the number appears; shows it at once when motion is reduced. */
export function CountUp({ value }: { value: number }) {
  const [shown, setShown] = useState(value)
  useEffect(() => {
    if (!value || typeof matchMedia !== 'function' || matchMedia('(prefers-reduced-motion: reduce)').matches) { setShown(value); return }
    let frame = 0
    const began = performance.now()
    const step = (time: number) => {
      const part = Math.min(1, Math.max(0, time - began) / 700)
      setShown(Math.round(value * (1 - (1 - part) ** 3)))
      if (part < 1) frame = requestAnimationFrame(step)
    }
    setShown(0)
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [value])
  return <>{shown}</>
}
