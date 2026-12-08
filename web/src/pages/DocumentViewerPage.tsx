import { Alert, Anchor, Button, Center, Group, Loader, Pagination, Paper, Stack, Text, Title } from '@mantine/core'
import { useElementSize } from '@mantine/hooks'
import { IconArrowLeft, IconDownload } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import { Link, useParams, useSearchParams } from 'react-router'
import { errorMessage, fetchDocumentContent } from '../api/client'
import { useDocument } from '../api/queries'
import { DocumentFieldsPanel } from '../components/DocumentFieldsPanel'
import { StatusBadge } from '../components/StatusBadge'

// pdf.js parses in a worker bundled with the app, so no script is loaded from another origin.
pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

function saveBlob(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  link.click()
  URL.revokeObjectURL(url)
}

export function DocumentViewerPage() {
  const { documentId = '' } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedPage = Number(searchParams.get('page') ?? '1')
  const [pageCount, setPageCount] = useState<number | null>(null)
  const { ref, width } = useElementSize()

  const info = useDocument(documentId)
  // The original is fetched with the bearer token; a plain link could not send it (ADR-0013).
  const content = useQuery({
    queryKey: ['documents', documentId, 'content'],
    queryFn: () => fetchDocumentContent(documentId),
    staleTime: Infinity,
  })

  const page =
    Number.isInteger(requestedPage) && requestedPage >= 1
      ? Math.min(requestedPage, pageCount ?? requestedPage)
      : 1

  function goTo(newPage: number) {
    setSearchParams({ page: String(newPage) }, { replace: true })
  }

  const error = info.error ?? content.error

  return (
    <Stack maw={1000}>
      <Group justify="space-between">
        <Stack gap={2}>
          {info.data && (
            <Anchor component={Link} to={`/repositories/${info.data.repository_id}`} size="sm">
              <Group gap={4}>
                <IconArrowLeft size={14} />
                Back to the repository
              </Group>
            </Anchor>
          )}
          <Title order={3}>{info.data?.name ?? 'Document'}</Title>
          {info.data && (
            <Group gap="xs">
              <StatusBadge status={info.data.status} />
              <Text size="xs" c="dimmed">
                Uploaded by {info.data.uploader.username}
              </Text>
            </Group>
          )}
        </Stack>
        <Button
          variant="default"
          leftSection={<IconDownload size={16} />}
          disabled={!content.data || !info.data}
          onClick={() => content.data && info.data && saveBlob(content.data, info.data.name)}
        >
          Download
        </Button>
      </Group>

      {error && <Alert color="red">{errorMessage(error)}</Alert>}

      {info.data && <DocumentFieldsPanel document={info.data} onGoToPage={goTo} />}

      {pageCount !== null && pageCount > 1 && (
        <Group justify="center">
          <Pagination total={pageCount} value={page} onChange={goTo} siblings={2} />
        </Group>
      )}

      <Paper withBorder ref={ref} p={0} style={{ overflow: 'hidden' }}>
        {content.isPending && !error && (
          <Center h={400}>
            <Loader />
          </Center>
        )}
        {content.data && (
          <Document
            file={content.data}
            onLoadSuccess={({ numPages }) => setPageCount(numPages)}
            loading={
              <Center h={400}>
                <Loader />
              </Center>
            }
            error={
              <Alert color="red" m="md">
                The PDF could not be displayed. Download it instead.
              </Alert>
            }
          >
            <Page pageNumber={page} width={width > 0 ? width : undefined} />
          </Document>
        )}
      </Paper>
    </Stack>
  )
}
