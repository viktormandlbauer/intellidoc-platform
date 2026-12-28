import { describe, expect, it } from 'vitest'
import { fitToBox, formatSimilarity, nearestWithin, verdict } from './geometry'

describe('fitToBox', () => {
  it('keeps the aspect ratio and centres the points', () => {
    const fit = fitToBox(
      [
        { x: 0, y: 0 },
        { x: 10, y: 5 },
      ],
      220,
      220,
      10,
    )
    // 200 px for 10 units in x limits the scale to 20 px per unit; y spans 100 px, centred.
    expect(fit.x(0)).toBe(10)
    expect(fit.x(10)).toBe(210)
    expect(fit.y(0)).toBe(160)
    expect(fit.y(5)).toBe(60)
  })

  it('puts a single point in the centre', () => {
    const fit = fitToBox([{ x: 3, y: 4 }], 100, 50, 10)
    expect([fit.x(3), fit.y(4)]).toEqual([50, 25])
  })

  it('handles no points', () => {
    const fit = fitToBox([], 100, 50, 10)
    expect([fit.x(1), fit.y(1)]).toEqual([50, 25])
  })
})

describe('nearestWithin', () => {
  const points = [
    { x: 0, y: 0 },
    { x: 10, y: 0 },
  ]

  it('finds the closest point inside the radius', () => {
    expect(nearestWithin(points, 8, 1, 5)).toBe(1)
  })

  it('finds nothing outside the radius', () => {
    expect(nearestWithin(points, 5, 9, 5)).toBeNull()
  })
})

describe('verdict', () => {
  const thresholds = { search: 0.5, answer: 0.55 }

  it.each([
    [0.55, 'answer'],
    [0.549, 'search'],
    [0.5, 'search'],
    [0.499, 'below'],
  ] as const)('%s is %s', (similarity, expected) => {
    expect(verdict(similarity, thresholds)).toBe(expected)
  })
})

describe('formatSimilarity', () => {
  it('shows three decimals, rounded down', () => {
    expect(formatSimilarity(0.5496)).toBe('0.549')
    expect(formatSimilarity(0.55)).toBe('0.550')
    expect(formatSimilarity(0.6)).toBe('0.600')
    expect(formatSimilarity(0.57)).toBe('0.570')
  })
})
