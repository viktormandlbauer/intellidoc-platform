import { Alert, Anchor, Badge, Card, Group, Stack, Text } from '@mantine/core'
import { IconAlertTriangle } from '@tabler/icons-react'
import { Link } from 'react-router'
import type { AnswerResponse } from '../api/client'
import { documentViewerPath } from '../paths'

export function KeywordOnlyBadge() {
  return (
    <Badge color="yellow" variant="light" leftSection={<IconAlertTriangle size={12} />}>
      Keyword matching only; semantic search is unavailable
    </Badge>
  )
}

/** A generated answer with its numbered sources (REQ-ANS-2); document text is shown as text. */
export function AnswerCard({ question, answer }: { question?: string; answer: AnswerResponse }) {
  return (
    <Card withBorder padding="md">
      <Stack>
        {question !== undefined && (
          <Text fw={600} style={{ whiteSpace: 'pre-wrap' }}>
            {question}
          </Text>
        )}
        {!answer.semantic && <KeywordOnlyBadge />}
        {answer.answered ? (
          <Text style={{ whiteSpace: 'pre-wrap' }}>{answer.answer}</Text>
        ) : (
          <Alert color="gray" title="No answer">
            {answer.message ?? 'The documents do not contain an answer to this question.'}
          </Alert>
        )}
        {answer.sources.length > 0 && (
          <Stack gap={4}>
            <Text size="sm" fw={600}>
              Sources
            </Text>
            {answer.sources.map((source) => (
              <Group key={source.number} gap="xs" wrap="nowrap">
                <Badge variant={source.cited ? 'filled' : 'outline'} size="sm" w={36}>
                  {source.number}
                </Badge>
                <Anchor component={Link} to={documentViewerPath(source.document_id, source.page)} size="sm">
                  {source.document_name}, page {source.page}
                </Anchor>
                <Text size="xs" c="dimmed">
                  {source.repository_name}
                  {source.cited ? '' : ' · not cited'}
                </Text>
              </Group>
            ))}
          </Stack>
        )}
      </Stack>
    </Card>
  )
}
