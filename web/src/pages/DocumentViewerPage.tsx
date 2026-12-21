import { Alert, Anchor, Button, Center, Group, Loader, Pagination, Paper, Stack, Text, Title } from '@mantine/core'
import { useElementSize } from '@mantine/hooks'
import { IconArrowLeft, IconDownload } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState, type ComponentProps } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import { errorMessage, fetchDocumentContent, type AnswerSource } from '../api/client'
import { useDocument, useDocumentFields } from '../api/queries'
import { DocumentFieldsPanel } from '../components/DocumentFieldsPanel'
import { StatusBadge } from '../components/StatusBadge'
import { findMarks, renderTextItem, type Highlight, type Mark } from '../extraction/highlights'
import styles from './DocumentViewerPage.module.css'

// pdf.js parses in a worker bundled with the app, so no script is loaded from another origin.
pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

type CustomTextRenderer = NonNullable<ComponentProps<typeof Page>['customTextRenderer']>

const MARK_CLASSES = { mark: styles.mark, active: styles.active }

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
  const state = useLocation().state as { citation?: AnswerSource } | null
  const source = state?.citation
  const citation = source?.document_id === documentId && source.page === requestedPage ? source : undefined
  const activeField = citation?.quote ? '@citation' : searchParams.get('field')
  const [pageCount, setPageCount] = useState<number | null>(null)
  const [pageText, setPageText] = useState<{ page: number; items: readonly object[] } | null>(null)
  const { ref, width } = useElementSize()
  const pageRef = useRef<HTMLDivElement>(null)

  const info = useDocument(documentId)
  const fields = useDocumentFields(documentId, info.data?.status)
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

  function goTo(newPage: number, field?: string) {
    setSearchParams(field ? { page: String(newPage), field } : { page: String(newPage) }, { replace: true })
  }

  // Prefer an exact quotation in the text layer. Scans fall back to passage bounds.
  const highlights = useMemo<Highlight[]>(() => {
    const values = (fields.data?.values ?? [])
      .filter((v) => v.page === page && v.source_text)
      .map((v) => ({ key: v.key, label: v.label, text: v.source_text! }))
      .sort((a, b) => Number(b.key === activeField) - Number(a.key === activeField))
    if (citation?.quote && page === requestedPage) {
      values.unshift({ key: '@citation', label: 'Cited evidence', text: citation.quote })
    }
    return values
  }, [fields.data, page, requestedPage, activeField, citation])
  const marks = useMemo(
    () => (pageText?.page === page ? findMarks(pageText.items, highlights) : new Map<number, Mark[]>()),
    [pageText, page, highlights],
  )
  const renderText = useCallback<CustomTextRenderer>(
    ({ str, itemIndex }) => renderTextItem(str, marks.get(itemIndex), activeField, MARK_CLASSES),
    [marks, activeField],
  )
  // Scroll the selected value into view once per page and field, not on every re-render.
  const scrolledTo = useRef<string | null>(null)
  const scrollToActive = useCallback(() => {
    const mark = pageRef.current?.querySelector('[data-active]')
    const target = `${documentId}:${page}:${activeField}:${citation?.passage_id}`
    if (mark && scrolledTo.current !== target) {
      scrolledTo.current = target
      mark.scrollIntoView({ block: 'center' })
    }
  }, [page, activeField, citation, documentId])
  const activeValue = fields.data?.values.find((v) => v.key === activeField && v.page === page)
  const activeMarked = activeField !== null && [...marks.values()].some((m) => m.some((x) => x.key === activeField))

  const error = info.error ?? content.error

  return (
    <Stack maw={1000}>
      <Group justify="space-between" gap="sm">
        <Stack gap={6} align="flex-start" miw={0} className={styles.metadata}>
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
        <Pagination
          className={styles.pagination}
          total={pageCount}
          value={page}
          onChange={(newPage) => goTo(newPage)}
          siblings={2}
          gap={4}
        />
      )}

      {activeValue && pageText?.page === page && !activeMarked && (
        <Text size="sm" c="dimmed">
          “{activeValue.label}” is not marked on this page: the value was set by hand, or its text could not be found
          in the page’s text, as in scanned pages.
        </Text>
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
            <Page
              inputRef={pageRef}
              className={styles.page}
              pageNumber={page}
              width={width > 0 ? width : undefined}
              onGetTextSuccess={({ items }) => setPageText({ page, items })}
              customTextRenderer={renderText}
              onRenderTextLayerSuccess={scrollToActive}
              onRenderSuccess={scrollToActive}
            >
              {!activeMarked && page === requestedPage && citation?.boxes?.map(([l, t, r, b], i) => (
                <div
                  key={i}
                  aria-hidden
                  data-active=""
                  className={styles.evidence}
                  style={{
                    left: `${100 * l}%`,
                    top: `${100 * t}%`,
                    width: `${100 * (r - l)}%`,
                    height: `${100 * (b - t)}%`,
                  }}
                />
              ))}
            </Page>
          </Document>
        )}
      </Paper>
    </Stack>
  )
}
