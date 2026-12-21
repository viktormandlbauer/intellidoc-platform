import { Button, Chip, Group, MultiSelect, SimpleGrid, Slider, Stack, Text, TextInput, Tooltip } from '@mantine/core'
import type { Facets, Repository } from '../api/client'
import { DEFAULT_FILTERS, MATCH_KINDS, dateRangeError, type FilterState } from '../search/filters'

interface Props {
  value: FilterState
  onChange: (value: FilterState) => void
  repositories: readonly Repository[]
  /** Counts of the last result, shown next to repositories and uploaders (REQ-SRCH-9). */
  facets: Facets | undefined
  /** Uploaders seen in earlier results, so a selected one stays listed when it has no hits. */
  knownUploaders: ReadonlyMap<string, string>
}

function withCount(label: string, count: number | undefined): string {
  return count === undefined ? label : `${label} (${count})`
}

/** The filters of the candidate search (US-17): every set condition must hold. */
export function SearchFiltersPanel({ value, onChange, repositories, facets, knownUploaders }: Props) {
  const set = <K extends keyof FilterState>(key: K, next: FilterState[K]) => onChange({ ...value, [key]: next })
  const repositoryCounts = new Map(facets?.repositories.map((f) => [f.id, f.count]))
  const uploaderCounts = new Map(facets?.uploaders.map((f) => [f.id, f.count]))
  const rangeError = dateRangeError(value)

  return (
    <Stack gap="sm">
      <SimpleGrid type="container" cols={{ base: 1, '24rem': 2 }} spacing="sm">
        <MultiSelect
          label="Repositories"
          placeholder={value.repositoryIds.length === 0 ? 'All my repositories' : undefined}
          data={repositories.map((r) => ({ value: r.id, label: withCount(r.name, repositoryCounts.get(r.id)) }))}
          value={value.repositoryIds}
          onChange={(ids) => set('repositoryIds', ids)}
          clearable
          searchable
        />
        <MultiSelect
          label="Uploaded by"
          placeholder={value.uploaderIds.length === 0 ? 'Anyone' : undefined}
          data={[...knownUploaders].map(([id, name]) => ({ value: id, label: withCount(name, uploaderCounts.get(id)) }))}
          value={value.uploaderIds}
          onChange={(ids) => set('uploaderIds', ids)}
          nothingFoundMessage="Search first: uploaders come from the results"
          clearable
          searchable
        />
      </SimpleGrid>
      <SimpleGrid type="container" cols={{ base: 1, '34rem': 3 }} spacing="sm">
        <TextInput
          label="Document name contains"
          value={value.name}
          onChange={(event) => set('name', event.currentTarget.value)}
          maxLength={255}
        />
        <TextInput
          type="date"
          label="Uploaded from"
          value={value.uploadedFrom}
          onChange={(event) => set('uploadedFrom', event.currentTarget.value)}
          error={rangeError}
        />
        <TextInput
          type="date"
          label="Uploaded until"
          value={value.uploadedTo}
          onChange={(event) => set('uploadedTo', event.currentTarget.value)}
        />
      </SimpleGrid>
      <Group align="flex-end" justify="space-between">
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            Match by
          </Text>
          <Chip.Group
            multiple
            value={value.match}
            // At least one kind of match must stay selected (REQ-SRCH-8).
            onChange={(kinds) => kinds.length > 0 && set('match', kinds as FilterState['match'])}
          >
            <Group gap="xs">
              {MATCH_KINDS.map((kind) => (
                <Tooltip key={kind.value} label={kind.description}>
                  <Chip value={kind.value} size="sm">
                    {kind.label}
                  </Chip>
                </Tooltip>
              ))}
            </Group>
          </Chip.Group>
        </Stack>
        <Stack gap={4} miw={220} flex={1} maw={320}>
          <Text size="sm" fw={500}>
            Minimum meaning similarity: {value.minSimilarity === 0 ? 'default' : value.minSimilarity.toFixed(2)}
          </Text>
          <Slider
            thumbLabel="Minimum meaning similarity"
            min={0}
            max={1}
            step={0.05}
            value={value.minSimilarity}
            onChange={(similarity) => set('minSimilarity', similarity)}
            disabled={!value.match.includes('semantic')}
            label={(similarity) => (similarity === 0 ? 'default' : similarity.toFixed(2))}
          />
        </Stack>
        <Button variant="subtle" onClick={() => onChange(DEFAULT_FILTERS)}>
          Reset filters
        </Button>
      </Group>
    </Stack>
  )
}
