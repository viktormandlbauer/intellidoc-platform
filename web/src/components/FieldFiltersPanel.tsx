import { ActionIcon, Button, Chip, Group, Select, SimpleGrid, Stack, TagsInput, Text, TextInput, Tooltip } from '@mantine/core'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import type { FieldFacet, FieldOperator, Template } from '../api/client'
import { OPERATORS, OPERATOR_LABELS, type ConditionDraft } from '../extraction/fields'
import type { FieldState } from '../search/fields'
import classes from './FieldFiltersPanel.module.css'

const RELEVANCE = ''

interface Props {
  value: FieldState
  onChange: (value: FieldState) => void
  templates: readonly Template[]
  /** Hits per value of the template's text and choice fields in the last result (REQ-SRCH-11). */
  facets: readonly FieldFacet[] | undefined
}

let nextId = 1

/** Search by extracted values (US-23): conditions on one template's fields, facets and order. */
export function FieldFiltersPanel({ value, onChange, templates, facets }: Props) {
  const template = templates.find((t) => t.id === value.templateId)
  const set = (changes: Partial<FieldState>) => onChange({ ...value, ...changes })

  function selectTemplate(templateId: string | null) {
    onChange({ templateId, conditions: [], order: null })
  }

  function addCondition(key = '', operator?: FieldOperator, values: string[] = []) {
    if (template === undefined) return
    const field = template.fields.find((f) => f.key === key) ?? template.fields[0]
    const draft: ConditionDraft = {
      id: nextId++,
      templateId: template.id,
      key: field.key,
      operator: operator ?? OPERATORS[field.type][0],
      values,
    }
    set({ conditions: [...value.conditions, draft] })
  }

  function changeCondition(id: number, changes: Partial<ConditionDraft>) {
    set({ conditions: value.conditions.map((c) => (c.id === id ? { ...c, ...changes } : c)) })
  }

  return (
    <Stack gap="sm" className={classes.conditions}>
      <SimpleGrid type="container" cols={{ base: 1, '24rem': 2 }} spacing="sm">
        <Select
          label="Template"
          placeholder="Choose a template"
          data={templates.map((t) => ({ value: t.id, label: t.name }))}
          value={value.templateId}
          onChange={selectTemplate}
          clearable
          searchable
          nothingFoundMessage="No templates"
        />
        {template && (
          <Select
            label="Order"
            data={[
              { value: RELEVANCE, label: 'Relevance' },
              ...template.fields.flatMap((f) => [
                { value: `${f.key}:asc`, label: `${f.label}, ascending` },
                { value: `${f.key}:desc`, label: `${f.label}, descending` },
              ]),
            ]}
            value={value.order === null ? RELEVANCE : `${value.order.key}:${value.order.descending ? 'desc' : 'asc'}`}
            onChange={(selected) => {
              if (selected === null || selected === RELEVANCE) return set({ order: null })
              const [key, direction] = selected.split(':')
              set({ order: { key, descending: direction === 'desc' } })
            }}
            allowDeselect={false}
          />
        )}
      </SimpleGrid>

      {template === undefined && (
        <Text size="sm" c="dimmed">
          Choose a template to find documents by their extracted values, e.g. invoices above an amount.
        </Text>
      )}

      {template &&
        value.conditions.map((condition) => {
          const field = template.fields.find((f) => f.key === condition.key) ?? template.fields[0]
          return (
            <div key={condition.id} className={classes.row}>
              <Select
                className={classes.selector}
                aria-label="Field"
                data={template.fields.map((f) => ({ value: f.key, label: f.label }))}
                value={condition.key}
                onChange={(key) => {
                  const next = template.fields.find((f) => f.key === key)
                  if (next) changeCondition(condition.id, { key: next.key, operator: OPERATORS[next.type][0], values: [] })
                }}
                allowDeselect={false}
              />
              <Select
                className={classes.selector}
                aria-label="Operator"
                data={OPERATORS[field.type].map((op) => ({ value: op, label: OPERATOR_LABELS[op] }))}
                value={condition.operator}
                onChange={(op) => op && changeCondition(condition.id, { operator: op as FieldOperator })}
                allowDeselect={false}
              />
              {condition.operator === 'any_of' && (
                <TagsInput
                  aria-label="Values"
                  data={field.choices}
                  value={condition.values}
                  onChange={(values) => changeCondition(condition.id, { values })}
                />
              )}
              {condition.operator !== 'any_of' && condition.operator !== 'has_value' && field.type === 'choice' && (
                <Select
                  aria-label="Value"
                  data={field.choices}
                  value={condition.values[0] ?? null}
                  onChange={(choice) => changeCondition(condition.id, { values: choice === null ? [] : [choice] })}
                />
              )}
              {condition.operator !== 'any_of' && condition.operator !== 'has_value' && field.type !== 'choice' && (
                <TextInput
                  aria-label="Value"
                  placeholder={field.type === 'date' ? 'YYYY-MM-DD' : field.type === 'number' ? '1000' : undefined}
                  value={condition.values[0] ?? ''}
                  onChange={(event) => changeCondition(condition.id, { values: [event.currentTarget.value] })}
                />
              )}
              {condition.operator === 'has_value' && <div />}
              <Tooltip label="Remove condition">
                <ActionIcon
                  variant="subtle"
                  color="red"
                  size="lg"
                  aria-label="Remove condition"
                  onClick={() => set({ conditions: value.conditions.filter((c) => c.id !== condition.id) })}
                >
                  <IconTrash size={16} />
                </ActionIcon>
              </Tooltip>
            </div>
          )
        })}

      {template && (
        <Group>
          <Button
            size="xs"
            variant="default"
            leftSection={<IconPlus size={14} />}
            disabled={value.conditions.length >= 10}
            onClick={() => addCondition()}
          >
            Add condition
          </Button>
        </Group>
      )}

      {template &&
        facets?.map((facet) => {
          const field = template.fields.find((f) => f.key === facet.key)
          if (field === undefined || facet.template_id !== template.id) return null
          return (
            <Stack key={facet.key} gap={4}>
              <Text size="xs" c="dimmed">
                {field.label}
              </Text>
              <Group gap={6}>
                {facet.values.map((v) => (
                  <Chip
                    key={v.value}
                    size="xs"
                    checked={false}
                    onClick={() => addCondition(field.key, 'equals', [v.value])}
                  >
                    {v.value} ({v.count})
                  </Chip>
                ))}
                {facet.missing > 0 && (
                  <Text size="xs" c="dimmed">
                    no value ({facet.missing})
                  </Text>
                )}
                {facet.values.length === 0 && facet.missing === 0 && (
                  <Text size="xs" c="dimmed">
                    no hits
                  </Text>
                )}
              </Group>
            </Stack>
          )
        })}
    </Stack>
  )
}
