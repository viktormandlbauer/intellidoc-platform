/** Pure helpers of the passage map (US-19, ADR-0018): fitting points into a box, thresholds. */

export interface XY {
  x: number
  y: number
}

export interface Projection {
  /** Screen x of a map x. */
  x: (value: number) => number
  /** Screen y of a map y; up in the map is up on screen. */
  y: (value: number) => number
}

/**
 * Scales all points uniformly into a width × height box with `pad` pixels on every side and
 * centres them, so the map keeps its aspect ratio. A single point or no spread lands in the centre.
 */
export function fitToBox(points: readonly XY[], width: number, height: number, pad: number): Projection {
  if (points.length === 0) return { x: () => width / 2, y: () => height / 2 }
  const xs = points.map((p) => p.x)
  const ys = points.map((p) => p.y)
  const x0 = Math.min(...xs)
  const x1 = Math.max(...xs)
  const y0 = Math.min(...ys)
  const y1 = Math.max(...ys)
  const spanX = x1 - x0
  const spanY = y1 - y0
  const innerW = Math.max(0, width - 2 * pad)
  const innerH = Math.max(0, height - 2 * pad)
  const candidates = [spanX > 0 ? innerW / spanX : Infinity, spanY > 0 ? innerH / spanY : Infinity]
  const scale = Math.min(...candidates)
  if (!Number.isFinite(scale)) return { x: () => width / 2, y: () => height / 2 }
  const offsetX = (width - scale * spanX) / 2
  const offsetY = (height - scale * spanY) / 2
  return {
    x: (value) => offsetX + (value - x0) * scale,
    y: (value) => height - (offsetY + (value - y0) * scale),
  }
}

/** Index of the point closest to (x, y) within `radius` pixels, or null. */
export function nearestWithin(points: readonly XY[], x: number, y: number, radius: number): number | null {
  let best: number | null = null
  let bestDistance = radius * radius
  points.forEach((p, index) => {
    const distance = (p.x - x) ** 2 + (p.y - y) ** 2
    if (distance <= bestDistance) {
      bestDistance = distance
      best = index
    }
  })
  return best
}

export interface Thresholds {
  search: number
  answer: number
}

export type Verdict = 'answer' | 'search' | 'below'

/** What a passage with this similarity is good for: an answer, a semantic search hit, or neither. */
export function verdict(similarity: number, thresholds: Thresholds): Verdict {
  if (similarity >= thresholds.answer) return 'answer'
  if (similarity >= thresholds.search) return 'search'
  return 'below'
}

export const VERDICT_TEXT: Record<Verdict, string> = {
  answer: 'Can be used for an answer',
  search: 'Found by meaning search, too weak for an answer',
  below: 'Below the search threshold',
}

/**
 * Three decimals, rounded down: a value shows at or above a threshold (two or three decimals)
 * only if it is, so 0.5496 reads 0.549 next to the 0.55 answer threshold, not 0.550.
 */
export function formatSimilarity(similarity: number): string {
  // The tolerance keeps values like 0.57 (569.999… after scaling) from dropping a step.
  return (Math.floor(similarity * 1000 + 1e-9) / 1000).toFixed(3)
}
