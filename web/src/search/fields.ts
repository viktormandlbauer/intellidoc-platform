import type { FieldCondition, Schemas, Template } from '../api/client'
import { FIELD_FACETS_MAX, toApiConditions, type ConditionDraft } from '../extraction/fields'

/** What the field panel edits: one template's conditions and an order (US-23). */
export interface FieldState {
  templateId: string | null
  conditions: ConditionDraft[]
  order: { key: string; descending: boolean } | null
}

export const DEFAULT_FIELDS: FieldState = { templateId: null, conditions: [], order: null }

type SearchRequest = Schemas['SearchRequest']

/** The `fields`, `field_facets` and `order` of a search request; facets for the template's first
 * text and choice fields (REQ-SRCH-10..12). */
export function toApiFields(
  state: FieldState,
  template: Template | undefined,
): Pick<SearchRequest, 'fields' | 'field_facets' | 'order'> {
  if (template === undefined) return {}
  const conditions: FieldCondition[] = toApiConditions(state.conditions)
  const facets = template.fields
    .filter((f) => f.type === 'text' || f.type === 'choice')
    .slice(0, FIELD_FACETS_MAX)
    .map((f) => ({ template_id: template.id, key: f.key }))
  return {
    fields: conditions.length > 0 ? conditions : undefined,
    field_facets: facets.length > 0 ? facets : undefined,
    order: state.order === null ? undefined : { template_id: template.id, ...state.order },
  }
}

export function activeFieldCount(state: FieldState): number {
  return toApiConditions(state.conditions).length + (state.order === null ? 0 : 1)
}
