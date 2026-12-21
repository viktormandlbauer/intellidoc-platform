import {
  Alert,
  Anchor,
  Box,
  Button,
  Card,
  Collapse,
  Grid,
  Group,
  Loader,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
  UnstyledButton,
  useMatches,
} from '@mantine/core'
import { IconInfoCircle, IconMapPin, IconX } from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { api, errorMessage, unwrap, type MapPassage, type PassageMap } from '../api/client'
import { PassageMapChart, PassageMapLegend } from '../components/PassageMapChart'
import { TablePanel } from '../components/TablePanel'
import { VERDICT_TEXT, formatSimilarity, verdict, type Thresholds } from '../map/geometry'
import { LANGUAGE_LABEL } from '../map/palette'
import { documentViewerPath } from '../paths'
import classes from './MapPage.module.css'

const MAX_QUESTION = 500

/**
 * The passage map (US-19, ADR-0018): the passages the user may read, laid out by meaning, with
 * a question placed among them and its most similar passages listed.
 */
export function MapPage() {
  const navigate = useNavigate()
  const [input, setInput] = useState('')
  const [question, setQuestion] = useState<string | null>(null)
  const [repositoryId, setRepositoryId] = useState<string | null>(null)
  const [active, setActive] = useState<number | null>(null)
  const [showTable, setShowTable] = useState(false)
  const chartHeight = useMatches({ base: 420, md: 600 })

  const map = useQuery({
    queryKey: ['map', question],
    placeholderData: keepPreviousData,
    // The layout is computed on the server; refetching on focus would only repeat it.
    refetchOnWindowFocus: false,
    queryFn: async () =>
      unwrap(await api.POST('/api/v1/map', { body: question === null ? {} : { question } })),
  })

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = input.trim()
    setActive(null)
    setQuestion(trimmed === '' ? null : trimmed)
  }

  function clear() {
    setInput('')
    setQuestion(null)
    setActive(null)
  }

  const data = map.data
  const repositories = useMemo(() => repositoryOptions(data), [data])
  const open = (passage: MapPassage) => navigate(documentViewerPath(passage.document_id, passage.page))

  return (
    <Stack>
      <div>
        <Title order={2}>Passage map</Title>
        <Text c="dimmed" size="sm" maw="80ch" mt={4}>
          Every dot is a passage you may read, placed by meaning: passages that say similar things lie
          close together. Ask a question to see where it lands and which passages are most similar to
          it, the ones meaning search and answers would use.
        </Text>
      </div>

      <Card withBorder padding="md">
        <Stack gap="sm">
          <form onSubmit={submit}>
            <Group align="flex-end" gap="xs">
              <TextInput
                flex={{ base: '1 1 100%', xs: 1 }}
                miw={0}
                label="Question"
                placeholder="Wann ist die Rechnung fällig?"
                value={input}
                onChange={(event) => setInput(event.currentTarget.value)}
                maxLength={MAX_QUESTION}
                leftSection={<IconMapPin size={16} />}
              />
              <Button type="submit" loading={map.isFetching}>
                Place in map
              </Button>
              {question !== null && (
                <Button variant="default" leftSection={<IconX size={16} />} onClick={clear}>
                  Clear
                </Button>
              )}
            </Group>
          </form>
          <Select
            label="Highlight repository"
            placeholder="All repositories"
            data={repositories}
            value={repositoryId}
            onChange={setRepositoryId}
            clearable
            searchable
            maw={{ base: '100%', xs: 360 }}
          />
        </Stack>
      </Card>

      {map.isError && <Alert color="red">{errorMessage(map.error)}</Alert>}
      {data && !data.semantic && (
        <Alert color="yellow" icon={<IconInfoCircle size={18} />}>
          The question could not be placed: the embedding service did not answer in time. Try again.
        </Alert>
      )}

      {map.isPending ? (
        <Card withBorder padding="xl">
          <Group justify="center" gap="sm">
            <Loader size="sm" />
            <Text size="sm" c="dimmed">
              Laying out the passages. The first map after a restart can take about half a minute.
            </Text>
          </Group>
        </Card>
      ) : data && data.items.length === 0 ? (
        <Card withBorder padding="xl">
          <Text c="dimmed" ta="center">
            No passages to show yet: there are no indexed documents in repositories you may read.
          </Text>
        </Card>
      ) : (
        data && (
          <Grid gap="md">
            <Grid.Col span={{ base: 12, lg: 8 }}>
              <Card withBorder padding="md">
                <Stack gap="xs">
                  <Group justify="space-between">
                    <PassageMapLegend counts={languageCounts(data.items)} />
                    {data.total > data.items.length && (
                      <Text size="xs" c="dimmed">
                        {data.items.length} of {data.total} passages, newest documents first
                      </Text>
                    )}
                  </Group>
                  <PassageMapChart
                    passages={data.items}
                    question={data.question ?? null}
                    thresholds={data.thresholds}
                    highlightRepositoryId={repositoryId}
                    activeIndex={active}
                    onOpen={open}
                    height={chartHeight}
                  />
                  <Text size="xs" c="dimmed">
                    Positions show neighbourhoods only: distances between groups and line lengths are
                    not to scale. Similarities are computed on the full embeddings. Click a dot to
                    open its page.
                  </Text>
                </Stack>
              </Card>
            </Grid.Col>
            <Grid.Col span={{ base: 12, lg: 4 }}>
              <Card withBorder padding="md">
                <NearestPassages data={data} onActivate={setActive} />
              </Card>
            </Grid.Col>
          </Grid>
        )
      )}

      {data && data.items.length > 0 && (
        <Box>
          <Anchor component="button" size="sm" aria-expanded={showTable} onClick={() => setShowTable((shown) => !shown)}>
            {showTable ? 'Hide' : 'Show'} all passages as a table
          </Anchor>
          <Collapse expanded={showTable}>
            <Box mt="xs">
              <PassageTable passages={data.items} />
            </Box>
          </Collapse>
        </Box>
      )}
    </Stack>
  )
}

function NearestPassages({ data, onActivate }: { data: PassageMap; onActivate: (index: number | null) => void }) {
  const question = data.question
  if (!question) {
    return (
      <Stack gap="xs">
        <Title order={5}>Nearest passages</Title>
        <Text size="sm" c="dimmed">
          Place a question to list the passages closest to it in meaning, with their similarity.
        </Text>
        <Text size="sm" c="dimmed">
          Colours show the language. The model maps German and English into one space, so a German
          question also finds English passages.
        </Text>
      </Stack>
    )
  }
  const thresholds = data.thresholds
  return (
    <Stack gap="xs">
      <Title order={5}>Nearest passages</Title>
      <Text size="xs" c="dimmed">
        Cosine similarity to the question. Ticks mark the search threshold ({thresholds.search}) and the
        answer threshold ({thresholds.answer}).
      </Text>
      <Stack gap={4}>
        {question.nearest.map((n, rank) => {
          const passage = data.items[n.index]
          return (
            <UnstyledButton
              key={passage.chunk_id}
              component={Link}
              to={documentViewerPath(passage.document_id, passage.page)}
              onMouseEnter={() => onActivate(n.index)}
              onMouseLeave={() => onActivate(null)}
              onFocus={() => onActivate(n.index)}
              onBlur={() => onActivate(null)}
              p="xs"
              className={classes.nearest}
            >
              <Group justify="space-between" wrap="nowrap" gap="xs">
                <Text size="sm" fw={600} truncate>
                  {rank + 1}. {passage.document_name}
                </Text>
                <Text size="sm" fw={600} style={{ flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>
                  {formatSimilarity(n.similarity)}
                </Text>
              </Group>
              <Text size="xs" c="dimmed" truncate>
                {passage.repository_name} · page {passage.page} · {LANGUAGE_LABEL[passage.language]}
              </Text>
              <SimilarityBar similarity={n.similarity} thresholds={thresholds} />
              <Text size="xs" c="dimmed">
                {VERDICT_TEXT[verdict(n.similarity, thresholds)]}
              </Text>
            </UnstyledButton>
          )
        })}
      </Stack>
    </Stack>
  )
}

function SimilarityBar({ similarity, thresholds }: { similarity: number; thresholds: Thresholds }) {
  const percent = (value: number) => `${Math.max(0, Math.min(1, value)) * 100}%`
  const used = verdict(similarity, thresholds) === 'answer'
  return (
    <Box pos="relative" h={6} my={6} bg="var(--mantine-color-default-border)" style={{ borderRadius: 3 }}>
      <Box
        pos="absolute"
        top={0}
        bottom={0}
        left={0}
        w={percent(similarity)}
        bg={used ? 'var(--mantine-color-text)' : 'var(--mantine-color-dimmed)'}
        style={{ borderRadius: 3 }}
      />
      {[thresholds.search, thresholds.answer].map((t) => (
        <Box key={t} pos="absolute" top={-3} bottom={-3} w={1} left={percent(t)} bg="var(--mantine-color-dimmed)" />
      ))}
    </Box>
  )
}

function PassageTable({ passages }: { passages: MapPassage[] }) {
  return (
    <TablePanel label="All passages" minWidth={640} striped fz="xs">
      <Table.Thead>
        <Table.Tr>
          <Table.Th>Document</Table.Th>
          <Table.Th>Repository</Table.Th>
          <Table.Th>Page</Table.Th>
          <Table.Th>Language</Table.Th>
          <Table.Th>Start of the passage</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {passages.map((p) => (
          <Table.Tr key={p.chunk_id}>
            <Table.Td>
              <Anchor component={Link} to={documentViewerPath(p.document_id, p.page)} size="xs">
                {p.document_name}
              </Anchor>
            </Table.Td>
            <Table.Td>{p.repository_name}</Table.Td>
            <Table.Td>{p.page}</Table.Td>
            <Table.Td>{LANGUAGE_LABEL[p.language]}</Table.Td>
            <Table.Td>
              <Text size="xs" lineClamp={1}>
                {p.excerpt}
              </Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </TablePanel>
  )
}

function languageCounts(passages: MapPassage[]): Record<string, number> {
  const counts: Record<string, number> = {}
  for (const p of passages) counts[p.language] = (counts[p.language] ?? 0) + 1
  return counts
}

function repositoryOptions(data: PassageMap | undefined): { value: string; label: string }[] {
  const names = new Map<string, string>()
  for (const p of data?.items ?? []) names.set(p.repository_id, p.repository_name)
  return [...names]
    .map(([value, label]) => ({ value, label }))
    .sort((a, b) => a.label.localeCompare(b.label))
}
