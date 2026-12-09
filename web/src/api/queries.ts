import { useQueries, useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  api,
  unwrap,
  type DocumentInfo,
  type ExtractionStatus,
  type ProcessingStatus,
  type Repository,
  type Template,
} from './client'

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
  templates: ['templates'] as const,
  repositoryTemplates: (repositoryId: string) => ['repositories', repositoryId, 'templates'] as const,
  extraction: (documentId: string) => ['documents', documentId, 'extraction'] as const,
  provider: (purpose: 'answer' | 'extraction') => ['settings', `${purpose}-provider`] as const,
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

/** The active global templates, for every user (REQ-EXT-3). */
export function useGlobalTemplates() {
  return useQuery({
    queryKey: queryKeys.templates,
    queryFn: async () => unwrap(await api.GET('/api/v1/templates')).items,
  })
}

/** The templates a repository offers, its default and the enabled global ones (REQ-EXT-3). */
export function useRepositoryTemplates(repositoryId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.repositoryTemplates(repositoryId ?? ''),
    enabled: repositoryId !== undefined,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/repositories/{repository_id}/templates', {
          params: { path: { repository_id: repositoryId! } },
        }),
      ),
  })
}

/** Every template the user can search by: global ones and those of their repositories, by name. */
export function useSearchableTemplates(repositories: readonly Repository[]): Template[] {
  const global = useGlobalTemplates()
  const perRepository = useQueries({
    queries: repositories.map((repository) => ({
      queryKey: queryKeys.repositoryTemplates(repository.id),
      queryFn: async () =>
        unwrap(
          await api.GET('/api/v1/repositories/{repository_id}/templates', {
            params: { path: { repository_id: repository.id } },
          }),
        ),
    })),
  })
  const lists = [global.data ?? [], ...perRepository.map((result) => result.data?.items ?? [])]
  const key = lists.map((list) => list.map((t) => `${t.id}:${t.version}`).join(',')).join('|')
  return useMemo(() => {
    const byId = new Map<string, Template>()
    for (const template of lists.flat()) byId.set(template.id, template)
    return [...byId.values()].sort((a, b) => a.name.localeCompare(b.name))
    // `key` changes exactly when one of the lists does.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
}

const UNFINISHED_EXTRACTION: ReadonlySet<ExtractionStatus> = new Set(['pending', 'extracting'])

/** A document's template, extraction status and values (REQ-EXT-8); polls while extracting. */
export function useDocumentFields(documentId: string, documentStatus: ProcessingStatus | undefined) {
  return useQuery({
    queryKey: queryKeys.extraction(documentId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/documents/{document_id}/extraction', {
          params: { path: { document_id: documentId } },
        }),
      ),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      // A pending extraction of a document that is not indexed yet waits for processing.
      const waiting = status === 'pending' && documentStatus !== undefined && isProcessing(documentStatus)
      return status != null && UNFINISHED_EXTRACTION.has(status) && !waiting ? STATUS_POLL_MS : false
    },
  })
}
