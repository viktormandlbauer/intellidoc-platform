/** Link to the PDF viewer, optionally at a page (a search hit or an answer source). */
export function documentViewerPath(documentId: string, page?: number): string {
  return page === undefined ? `/documents/${documentId}` : `/documents/${documentId}?page=${page}`
}
