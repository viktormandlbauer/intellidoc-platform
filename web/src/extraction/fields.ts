import type { ExtractionStatus, FieldCondition, FieldOperator, FieldType, Template } from '../api/client'

export const FIELD_TYPE_LABELS: Record<FieldType, string> = {
  text: 'Text',
  number: 'Number',
  date: 'Date',
  choice: 'Choice',
}

export const OPERATOR_LABELS: Record<FieldOperator, string> = {
  equals: 'is',
  contains: 'contains',
  at_least: 'is at least',
  below: 'is below',
  any_of: 'is one of',
  has_value: 'has a value',
}

/** The operators of each field type, as the API accepts them (REQ-SRCH-10). */
export const OPERATORS: Record<FieldType, readonly FieldOperator[]> = {
  text: ['contains', 'equals', 'has_value'],
  number: ['at_least', 'below', 'equals', 'has_value'],
  date: ['at_least', 'below', 'equals', 'has_value'],
  choice: ['any_of', 'equals', 'has_value'],
}

export const EXTRACTION_STATUS_LABELS: Record<ExtractionStatus, string> = {
  pending: 'Waiting',
  extracting: 'Extracting',
  extracted: 'Extracted',
  failed: 'Failed',
}

/** Up to 3 text and choice fields can be counted per value (REQ-SRCH-11). */
export const FIELD_FACETS_MAX = 3

/** A field key: a lowercase letter, then up to 39 lowercase letters, digits or underscores. */
export const FIELD_KEY_PATTERN = /^[a-z][a-z0-9_]{0,39}$/

/** A key derived from a label, e.g. "Invoice number" → "invoice_number"; empty if none fits. */
export function keyFromLabel(label: string): string {
  const key = label
    .replace(/ß/g, 'ss')
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^[^a-z]+/, '')
    .replace(/_+$/, '')
    .slice(0, 40)
  return FIELD_KEY_PATTERN.test(key) ? key : ''
}

/** A condition being edited: values as typed, one for most operators, several for `any_of`. */
export interface ConditionDraft {
  id: number
  templateId: string
  key: string
  operator: FieldOperator
  values: string[]
}

/** The conditions the API can use; incomplete drafts are left out. */
export function toApiConditions(drafts: readonly ConditionDraft[]): FieldCondition[] {
  return drafts.flatMap((draft): FieldCondition[] => {
    if (draft.templateId === '' || draft.key === '') return []
    const values = draft.values.map((value) => value.trim()).filter((value) => value !== '')
    if (draft.operator === 'has_value') {
      return [{ template_id: draft.templateId, key: draft.key, operator: draft.operator, values: [] }]
    }
    if (values.length === 0) return []
    const sent = draft.operator === 'any_of' ? values : values.slice(0, 1)
    return [{ template_id: draft.templateId, key: draft.key, operator: draft.operator, values: sent }]
  })
}

/** "Invoice · Total is at least 1000", for a condition shown as a chip. */
export function describeCondition(condition: FieldCondition, templates: readonly Template[]): string {
  const template = templates.find((t) => t.id === condition.template_id)
  const field = template?.fields.find((f) => f.key === condition.key)
  const name = `${template?.name ?? 'Template'} · ${field?.label ?? condition.key}`
  const operator = OPERATOR_LABELS[condition.operator]
  const values = condition.values ?? []
  return values.length === 0 ? `${name} ${operator}` : `${name} ${operator} ${values.join(', ')}`
}
