import { describe, expect, it } from 'vitest'
import { keyFromLabel, toApiConditions, type ConditionDraft } from './fields'

describe('keyFromLabel', () => {
  it('derives a valid key', () => {
    expect(keyFromLabel('Invoice number')).toBe('invoice_number')
    expect(keyFromLabel('Größe (netto)')).toBe('grosse_netto')
    expect(keyFromLabel('1. Betrag')).toBe('betrag')
    expect(keyFromLabel('€')).toBe('')
  })
})

describe('toApiConditions', () => {
  const draft = (changes: Partial<ConditionDraft>): ConditionDraft => ({
    id: 1,
    templateId: 't',
    key: 'total',
    operator: 'at_least',
    values: ['1000'],
    ...changes,
  })

  it('sends complete conditions only', () => {
    expect(
      toApiConditions([
        draft({}),
        draft({ key: '' }),
        draft({ values: ['  '] }),
        draft({ operator: 'has_value', values: [] }),
        draft({ operator: 'any_of', values: ['A', ' B ', ''] }),
        draft({ operator: 'equals', values: ['x', 'y'] }),
      ]),
    ).toEqual([
      { template_id: 't', key: 'total', operator: 'at_least', values: ['1000'] },
      { template_id: 't', key: 'total', operator: 'has_value', values: [] },
      { template_id: 't', key: 'total', operator: 'any_of', values: ['A', 'B'] },
      { template_id: 't', key: 'total', operator: 'equals', values: ['x'] },
    ])
  })
})
