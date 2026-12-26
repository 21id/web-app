/** Light and dark follow the system unless this device picked one. */
export const themes = ['system', 'light', 'dark'] as const
export type Theme = typeof themes[number]
const key = '21id:theme'

export function savedTheme(): Theme {
  try {
    const value = localStorage.getItem(key)
    return value === 'light' || value === 'dark' ? value : 'system'
  } catch {
    return 'system'
  }
}

export function effectiveTheme(): 'light' | 'dark' {
  const chosen = document.documentElement.dataset.theme
  if (chosen === 'light' || chosen === 'dark') return chosen
  return matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
}

export const themeChanged = '21id:themechange'

export function applyTheme(theme: Theme) {
  if (theme === 'system') delete document.documentElement.dataset.theme
  else document.documentElement.dataset.theme = theme
  try {
    if (theme === 'system') localStorage.removeItem(key)
    else localStorage.setItem(key, theme)
  } catch {
    // The choice still holds until the page is left.
  }
  window.dispatchEvent(new Event(themeChanged))
}
