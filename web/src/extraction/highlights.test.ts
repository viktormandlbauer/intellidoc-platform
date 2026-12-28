import { describe, expect, it } from 'vitest'
import { findMarks, renderTextItem } from './highlights'

const classes = { mark: 'm', active: 'a' }

describe('findMarks', () => {
  it('marks a value within one text item', () => {
    const marks = findMarks([{ str: 'Gesamtbetrag 1.190,00 €' }], [{ key: 'total', label: 'Total', text: '1.190,00 €' }])

    expect(marks.get(0)).toEqual([{ start: 13, end: 23, key: 'total', label: 'Total' }])
  })

  it('marks a value split over items, ignoring whitespace and case', () => {
    const items = [{ str: 'Vom 1. ' }, { type: 'beginMarkedContent' }, { str: 'MÄRZ' }, { str: '2024, fällig' }]

    const marks = findMarks(items, [{ key: 'issued', label: 'Issued', text: '1. März  2024' }])

    expect(marks.get(0)).toEqual([{ start: 4, end: 6, key: 'issued', label: 'Issued' }])
    expect(marks.has(1)).toBe(false)
    expect(marks.get(2)).toEqual([{ start: 0, end: 4, key: 'issued', label: 'Issued' }])
    expect(marks.get(3)).toEqual([{ start: 0, end: 4, key: 'issued', label: 'Issued' }])
  })

  it('marks every occurrence, and the first highlight wins where they overlap', () => {
    const items = [{ str: 'Netto 100 EUR, Brutto 100 EUR' }]

    const marks = findMarks(items, [
      { key: 'net', label: 'Net', text: '100 EUR' },
      { key: 'currency', label: 'Currency', text: 'EUR' },
    ])

    expect(marks.get(0)?.map((m) => [m.key, m.start, m.end])).toEqual([
      ['net', 6, 13],
      ['net', 22, 29],
    ])
  })

  it('finds nothing for text that is not on the page', () => {
    expect(findMarks([{ str: 'Rechnung' }], [{ key: 'x', label: 'X', text: 'Gutschrift' }]).size).toBe(0)
    expect(findMarks([{ str: 'Rechnung' }], [{ key: 'x', label: 'X', text: '  ' }]).size).toBe(0)
  })
})

describe('renderTextItem', () => {
  it('escapes text without marks', () => {
    expect(renderTextItem('a < b & "c"', undefined, null, classes)).toBe('a &lt; b &amp; &quot;c&quot;')
  })

  it('wraps marks with the label as title and flags the active field', () => {
    const html = renderTextItem(
      'Total: <1.190>',
      [
        { start: 0, end: 5, key: 'label', label: 'Label "x"' },
        { start: 7, end: 14, key: 'total', label: 'Total' },
      ],
      'total',
      classes,
    )

    expect(html).toBe(
      '<mark class="m" title="Label &quot;x&quot;">Total</mark>: ' +
        '<mark class="m a" title="Total" data-active="">&lt;1.190&gt;</mark>',
    )
  })
})
