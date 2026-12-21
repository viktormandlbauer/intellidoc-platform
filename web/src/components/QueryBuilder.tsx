import { ActionIcon, Badge, Button, Chip, Group, Paper, SegmentedControl, Stack, Text, TextInput, Tooltip } from '@mantine/core'
import { IconBracketsContain, IconPlus, IconTrash } from '@tabler/icons-react'
import { Fragment } from 'react'
import {
  FILTER_MAX_TERMS,
  TERM_MAX_LENGTH,
  countTermBlocks,
  newGroup,
  newTerm,
  updateBlock,
  type Block,
  type GroupBlock,
  type Operator,
  type TermBlock,
} from '../search/filter'

// One colour per nesting level, so the user sees which blocks belong together.
const LEVEL_COLORS = ['blue', 'teal', 'grape', 'orange', 'cyan', 'pink']

interface BuilderProps {
  value: GroupBlock
  onChange: (value: GroupBlock) => void
}

/**
 * A construction kit for the search filter (REQ-SRCH-6): terms and groups combined with AND or
 * OR, each of which can be excluded with NOT, nested as deep as the API allows.
 */
export function QueryBuilder({ value, onChange }: BuilderProps) {
  const canAddTerm = countTermBlocks(value) < FILTER_MAX_TERMS
  const editor: Editor = {
    canAddTerm,
    update: (id, change) => onChange(updateBlock(value, id, change)),
  }
  return <GroupEditor group={value} level={0} editor={editor} />
}

interface Editor {
  canAddTerm: boolean
  update: (id: string, change: (block: Block) => Block | null) => void
}

const OPERATOR_LABELS: Record<Operator, string> = { and: 'AND', or: 'OR' }

function GroupEditor({ group, level, editor }: { group: GroupBlock; level: number; editor: Editor }) {
  const color = LEVEL_COLORS[level % LEVEL_COLORS.length]
  const root = level === 0
  const change = (patch: Partial<GroupBlock>) =>
    editor.update(group.id, (block) => ({ ...(block as GroupBlock), ...patch }))
  const add = (block: Block) =>
    editor.update(group.id, (current) => ({ ...(current as GroupBlock), blocks: [...(current as GroupBlock).blocks, block] }))
  const opposite: Operator = group.operator === 'and' ? 'or' : 'and'

  return (
    <Paper
      withBorder
      p={{ base: 'xs', xs: 'sm' }}
      radius="md"
      role="group"
      aria-label={root ? 'Filter' : `${OPERATOR_LABELS[group.operator]} group`}
      style={{ borderLeft: `4px solid var(--mantine-color-${color}-filled)` }}
      bg={group.exclude ? 'var(--mantine-color-red-light)' : undefined}
    >
      <Stack gap="xs">
        <Group gap="xs" justify="space-between">
          <Group gap="xs">
            {!root && <ExcludeChip checked={group.exclude} onChange={(exclude) => change({ exclude })} />}
            <SegmentedControl
              size="xs"
              color={color}
              value={group.operator}
              onChange={(operator) => change({ operator: operator as Operator })}
              aria-label="Combine blocks with"
              data={[
                { value: 'and', label: 'All of (AND)' },
                { value: 'or', label: 'Any of (OR)' },
              ]}
            />
          </Group>
          {!root && <RemoveButton label="Remove group" onClick={() => editor.update(group.id, () => null)} />}
        </Group>

        {group.blocks.length === 0 && (
          <Text size="sm" c="dimmed">
            Empty group: add a term or a group.
          </Text>
        )}
        {group.blocks.map((block, index) => (
          <Fragment key={block.id}>
            {index > 0 && (
              <Badge variant="light" color={color} size="sm" style={{ alignSelf: 'flex-start' }}>
                {OPERATOR_LABELS[group.operator]}
              </Badge>
            )}
            {block.kind === 'term' ? (
              <TermEditor term={block} editor={editor} />
            ) : (
              <GroupEditor group={block} level={level + 1} editor={editor} />
            )}
          </Fragment>
        ))}

        <Group gap="xs">
          <Button
            size="compact-sm"
            variant="subtle"
            color={color}
            leftSection={<IconPlus size={14} />}
            disabled={!editor.canAddTerm}
            onClick={() => add(newTerm())}
          >
            Term
          </Button>
          <Tooltip label={`A nested group, its blocks combined with ${OPERATOR_LABELS[opposite]}`}>
            <Button
              size="compact-sm"
              variant="subtle"
              color={color}
              leftSection={<IconBracketsContain size={14} />}
              disabled={!editor.canAddTerm}
              onClick={() => add(newGroup(opposite))}
            >
              Group
            </Button>
          </Tooltip>
        </Group>
      </Stack>
    </Paper>
  )
}

function TermEditor({ term, editor }: { term: TermBlock; editor: Editor }) {
  const change = (patch: Partial<TermBlock>) => editor.update(term.id, (block) => ({ ...(block as TermBlock), ...patch }))
  return (
    <Group gap="xs" wrap="nowrap">
      <ExcludeChip checked={term.exclude} onChange={(exclude) => change({ exclude })} />
      <TextInput
        flex={1}
        miw={0}
        size="sm"
        aria-label="Filter term"
        placeholder="Word, phrase or term such as 2024-117"
        value={term.text}
        maxLength={TERM_MAX_LENGTH}
        // A term is mounted when the user adds it: typing goes straight into the new block.
        autoFocus
        onChange={(event) => change({ text: event.currentTarget.value })}
        styles={term.exclude ? { input: { textDecoration: 'line-through' } } : undefined}
      />
      <RemoveButton label="Remove term" onClick={() => editor.update(term.id, () => null)} />
    </Group>
  )
}

function ExcludeChip({ checked, onChange }: { checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <Tooltip label={checked ? 'Excluded: documents containing this are left out' : 'Exclude (NOT)'}>
      <Chip size="xs" color="red" variant="outline" checked={checked} onChange={onChange}>
        NOT
      </Chip>
    </Tooltip>
  )
}

function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Tooltip label={label}>
      <ActionIcon variant="subtle" color="gray" aria-label={label} onClick={onClick}>
        <IconTrash size={16} />
      </ActionIcon>
    </Tooltip>
  )
}
