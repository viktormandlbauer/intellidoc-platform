import { describe, expect, it } from 'vitest'
import type { Template } from '../api/client'
import { DEFAULT_FIELDS, activeFieldCount, toApiFields } from './fields'

const template: Template = {
  id: 't',
  repository_id: null,
  name: 'Invoice',
  description: null,
  version: 1,
  active: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  fields: [
    { key: 'number', label: 'Number', type: 'text', choices: [], instruction: null },
    { key: 'total', label: 'Total', type: 'number', choices: [], instruction: null },
    { key: 'vendor', label: 'Vendor', type: 'choice', choices: ['A'], instruction: null },
  ],
}

describe('toApiFields', () => {
  it('sends nothing without a template', () => {
    expect(toApiFields(DEFAULT_FIELDS, undefined)).toEqual({})
  })

  it('counts text and choice fields and sends conditions and order', () => {
    const state = {
      templateId: 't',
      conditions: [{ id: 1, templateId: 't', key: 'total', operator: 'below' as const, values: ['100'] }],
      order: { key: 'total', descending: true },
    }
    expect(toApiFields(state, template)).toEqual({
      fields: [{ template_id: 't', key: 'total', operator: 'below', values: ['100'] }],
      field_facets: [
        { template_id: 't', key: 'number' },
        { template_id: 't', key: 'vendor' },
      ],
      order: { template_id: 't', key: 'total', descending: true },
    })
    expect(activeFieldCount(state)).toBe(2)
  })
})
