import { Alert, Anchor, Badge, Card, Group, Loader, Stack, Text } from '@mantine/core'
import { IconAlertTriangle, IconSearch } from '@tabler/icons-react'
import { Link } from 'react-router'
import type { AnswerResponse, AnswerSource } from '../api/client'
import type { AnswerStart } from '../api/stream'
import { documentViewerPath } from '../paths'

export function KeywordOnlyBadge() {
  return (
    <Badge color="yellow" variant="light" leftSection={<IconAlertTriangle size={12} />}>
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
    <Card withBorder padding="md">
      <Stack>
        {question !== undefined && (
          <Text fw={600} style={{ whiteSpace: 'pre-wrap' }}>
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
          <StreamingText streaming={streaming} />
        ) : answer.answered ? (
          <Text style={{ whiteSpace: 'pre-wrap' }}>{answer.answer}</Text>
        ) : (
          <Alert color="gray" title="No answer">
            {answer.message ?? 'The documents do not contain an answer to this question.'}
          </Alert>
        )}
        {sources.length > 0 && <SourceList sources={sources} final={answer !== undefined} />}
      </Stack>
    </Card>
  )
}

function StreamingText({ streaming }: { streaming?: StreamingAnswer }) {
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
    <Text style={{ whiteSpace: 'pre-wrap' }} aria-live="polite" aria-busy>
      {streaming.text}
      <Loader size={10} type="dots" ml={6} display="inline-block" />
    </Text>
  )
}

/** Before the answer is final, no source is marked cited or uncited yet. */
function SourceList({ sources, final }: { sources: AnswerSource[]; final: boolean }) {
  return (
    <Stack gap={4}>
      <Text size="sm" fw={600}>
        Sources
      </Text>
      {sources.map((source) => (
        <Group key={source.number} gap="xs" wrap="nowrap">
          <Badge variant={source.cited || !final ? 'filled' : 'outline'} size="sm" w={36}>
            {source.number}
          </Badge>
          <Anchor component={Link} to={documentViewerPath(source.document_id, source.page)} size="sm">
            {source.document_name}, page {source.page}
          </Anchor>
          <Text size="xs" c="dimmed">
            {source.repository_name}
            {final && !source.cited ? ' · not cited' : ''}
          </Text>
        </Group>
      ))}
    </Stack>
  )
}
