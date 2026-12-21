import { Alert, Anchor, Badge, Card, Group, Loader, Stack, Text, Tooltip } from '@mantine/core'
import { IconAlertTriangle, IconSearch } from '@tabler/icons-react'
import { Fragment } from 'react'
import { Link } from 'react-router'
import type { AnswerResponse, AnswerSource } from '../api/client'
import type { AnswerStart } from '../api/stream'
import { documentViewerPath } from '../paths'
import { answerParts, groupSources } from '../search/citations'

export function KeywordOnlyBadge() {
  return (
    <Badge
      color="yellow"
      variant="light"
      leftSection={<IconAlertTriangle size={12} />}
      tt="none"
      h="auto"
      py={4}
      styles={{ label: { whiteSpace: 'normal' } }}
    >
      Keyword matching only; semantic search is unavailable
    </Badge>
  )
}

/** What has arrived of an answer that is still being written (ADR-0020). */
export interface StreamingAnswer {
  text: string
  /** Undefined until generation has started: the question is still rewritten or searched. */
  start?: AnswerStart
}

interface AnswerCardProps {
  question?: string
  answer?: AnswerResponse
  streaming?: StreamingAnswer
}

/**
 * A generated answer with its numbered sources (REQ-ANS-2), final or still being written;
 * document text is shown as text.
 */
export function AnswerCard({ question, answer, streaming }: AnswerCardProps) {
  const semantic = answer?.semantic ?? streaming?.start?.semantic ?? true
  const searchQuestion = answer?.search_question ?? streaming?.start?.search_question
  const sources = answer?.sources ?? streaming?.start?.sources ?? []
  return (
    <Card bg="var(--app-subtle)" padding="sm">
      <Stack gap="sm">
        {question !== undefined && (
          <Text size="sm" fw={600} style={{ whiteSpace: 'pre-wrap' }}>
            {question}
          </Text>
        )}
        {searchQuestion != null && searchQuestion !== question && (
          <Group gap={6} wrap="nowrap" align="flex-start">
            <IconSearch size={14} style={{ flexShrink: 0, marginTop: 3 }} />
            <Text size="xs" c="dimmed">
              Searched as: {searchQuestion}
            </Text>
          </Group>
        )}
        {!semantic && <KeywordOnlyBadge />}
        {answer === undefined ? (
          <StreamingText streaming={streaming} sources={sources} />
        ) : answer.answered ? (
          <Text size="sm" style={{ whiteSpace: 'pre-wrap' }}>
            <AnswerText text={answer.answer ?? ''} sources={sources} />
          </Text>
        ) : (
          <Alert color="gray" title="No answer">
            {answer.message ?? 'The documents do not contain an answer to this question.'}
          </Alert>
        )}
        {answer?.answered && !sources.some((s) => s.cited) && (
          <Text size="xs" c="dimmed">This answer has no valid citations.</Text>
        )}
        {sources.length > 0 && <SourceList sources={sources} final={answer !== undefined} />}
      </Stack>
    </Card>
  )
}

function StreamingText({ streaming, sources }: { streaming?: StreamingAnswer; sources: AnswerSource[] }) {
  if (streaming?.start === undefined) {
    return (
      <Group gap="xs">
        <Loader size="xs" />
        <Text size="sm" c="dimmed">
          Searching for relevant passages…
        </Text>
      </Group>
    )
  }
  if (streaming.text === '') {
    return (
      <Group gap="xs">
        <Loader size="xs" />
        <Text size="sm" c="dimmed">
          Writing the answer; with the local model the first words can take a while…
        </Text>
      </Group>
    )
  }
  return (
    <Text size="sm" style={{ whiteSpace: 'pre-wrap' }} aria-live="polite" aria-busy>
      <AnswerText text={streaming.text} sources={sources} />
      <Loader size={10} type="dots" ml={6} display="inline-block" />
    </Text>
  )
}

/**
 * The answer with each citation marker `[n]` linked to the page of source n; a marker that names
 * no source stays text. Rendered as text and links, never as HTML (ADR-0013).
 */
function AnswerText({ text, sources }: { text: string; sources: AnswerSource[] }) {
  const byNumber = new Map(sources.map((source) => [source.number, source]))
  return answerParts(text, new Set(byNumber.keys())).map((part, index) =>
    part.kind === 'text' ? (
      <Fragment key={index}>{part.text}</Fragment>
    ) : (
      <Fragment key={index}>
        [
        {part.numbers.map((number, position) => {
          const source = byNumber.get(number)!
          return (
            <Fragment key={number}>
              {position > 0 && ', '}
              <Tooltip label={`${source.document_name}, page ${source.page}`} withinPortal>
                <Anchor
                  component={Link}
                  to={documentViewerPath(source.document_id, source.page)}
                  state={{ citation: source }}
                  fw={600}
                  aria-label={`Source ${number}: ${source.document_name}, page ${source.page}`}
                >
                  {number}
                </Anchor>
              </Tooltip>
            </Fragment>
          )
        })}
        ]
      </Fragment>
    ),
  )
}

/**
 * One row per page, with every number the answer can cite it by. Before the answer is final, no
 * page is marked cited or uncited yet.
 */
function SourceList({ sources, final }: { sources: AnswerSource[]; final: boolean }) {
  return (
    <Stack gap={4}>
      <Text size="sm" fw={600}>
        Sources
      </Text>
      {groupSources(sources).map((group) => {
        const onPage = sources.filter((s) => group.numbers.includes(s.number))
        const cited = onPage.filter((s) => s.cited)
        return (
          <Stack key={group.numbers[0]} gap={2}>
            <Group gap="xs" wrap="nowrap">
              <Group gap={4} wrap="nowrap" style={{ flexShrink: 0 }}>
                {group.numbers.map((number) => (
                  <Badge key={number} variant={group.cited || !final ? 'filled' : 'outline'} size="sm" circle>
                    {number}
                  </Badge>
                ))}
              </Group>
              <Anchor
                component={Link}
                to={documentViewerPath(group.document_id, group.page)}
                state={{ citation: cited[0] ?? onPage[0] }}
                size="sm"
              >
                {group.document_name}, page {group.page}
              </Anchor>
              <Text size="xs" c="dimmed">
                {group.repository_name}
                {final && !group.cited ? ' · not cited' : ''}
              </Text>
            </Group>
            {final && cited.map((source) => (
              <Text key={source.number} size="xs" c={source.supported === false ? 'red' : 'dimmed'}>
                [{source.number}]{' '}
                {source.supported === false
                  ? 'The citation check found insufficient support.'
                  : source.quote ? `“${source.quote}”` : 'Citation unconfirmed'}
              </Text>
            ))}
          </Stack>
        )
      })}
    </Stack>
  )
}
