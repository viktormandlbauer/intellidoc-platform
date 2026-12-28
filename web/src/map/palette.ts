/**
 * Language colours of the passage map, in the fixed order of the validated categorical palette
 * (slots 1-3 pass all-pairs checks for colour-vision deficiencies in light and dark mode). The
 * light-mode orange and aqua are below 3:1 against white, so the map always pairs colour with a
 * legend, tooltips and a table view.
 */
export const LANGUAGES = [
  { key: 'english', label: 'English', light: '#257de0', dark: '#338ced' },
  { key: 'german', label: 'German', light: '#f47230', dark: '#e76624' },
  { key: 'simple', label: 'Unknown language', light: '#00b894', dark: '#00a888' },
] as const

export const LANGUAGE_LABEL: Record<string, string> = Object.fromEntries(LANGUAGES.map((l) => [l.key, l.label]))
