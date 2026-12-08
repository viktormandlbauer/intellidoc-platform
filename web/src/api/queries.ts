import { useQuery } from '@tanstack/react-query'
import { api, unwrap, type DocumentInfo, type ProcessingStatus } from './client'

/** Largest page size the API allows for lists. */
export const MAX_PAGE_SIZE = 200

export const queryKeys = {
  repositories: ['repositories'] as const,
  repository: (id: string) => ['repositories', id] as const,
  documents: (repositoryId: string, page: number) => ['repositories', repositoryId, 'documents', page] as const,
  document: (id: string) => ['documents', id] as const,
  members: (repositoryId: string) => ['repositories', repositoryId, 'members'] as const,
  users: (page: number) => ['users', page] as const,
  contexts: ['contexts'] as const,
  context: (id: string) => ['contexts', id] as const,
}

/** The repositories the user has a role in; every repository for a Global Admin. */
export function useRepositories() {
  return useQuery({
    queryKey: queryKeys.repositories,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/repositories', { params: { query: { limit: MAX_PAGE_SIZE } } })),
  })
}

export function useRepository(repositoryId: string) {
  return useQuery({
    queryKey: queryKeys.repository(repositoryId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/repositories/{repository_id}', {
          params: { path: { repository_id: repositoryId } },
        }),
      ),
  })
}

export function useDocument(documentId: string) {
  return useQuery({
    queryKey: queryKeys.document(documentId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/documents/{document_id}', {
          params: { path: { document_id: documentId } },
        }),
      ),
  })
}

const UNFINISHED: ReadonlySet<ProcessingStatus> = new Set(['pending', 'processing'])

export function isProcessing(status: ProcessingStatus): boolean {
  return UNFINISHED.has(status)
}

/** Poll interval while a document is still being processed (REQ-ING-2); no polling otherwise. */
export const STATUS_POLL_MS = 2000

export function statusPollInterval(documents: readonly DocumentInfo[] | undefined): number | false {
  return documents?.some((document) => isProcessing(document.status)) ? STATUS_POLL_MS : false
}

/** The user's own saved contexts, most recently changed first (US-18). */
export function useContexts() {
  return useQuery({
    queryKey: queryKeys.contexts,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/contexts', { params: { query: { limit: MAX_PAGE_SIZE } } })),
  })
}

/** A context with the documents the user may read now; disabled without an ID. */
export function useContextDetails(contextId: string | null) {
  return useQuery({
    queryKey: queryKeys.context(contextId ?? ''),
    enabled: contextId !== null,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/contexts/{context_id}', {
          params: { path: { context_id: contextId! } },
        }),
      ),
  })
}
