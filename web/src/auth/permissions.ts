import type { DocumentInfo, Role } from '../api/client'

// These rules only decide which controls the UI shows. The API's 403 and 404 responses remain the
// decision (domain/access.py); the client never relies on them for security (ADR-0013).
// A Global Admin's role in every repository is repo_admin, so the repository's role is enough.

const RANK: Record<Role, number> = { reader: 0, contributor: 1, repo_admin: 2 }

export function includesRole(role: Role, required: Role): boolean {
  return RANK[role] >= RANK[required]
}

export function canUpload(role: Role): boolean {
  return includesRole(role, 'contributor')
}

export function canManageRepository(role: Role): boolean {
  return includesRole(role, 'repo_admin')
}

export function canDeactivateDocument(role: Role, document: DocumentInfo, userId: string): boolean {
  if (includesRole(role, 'repo_admin')) return true
  return role === 'contributor' && document.uploader.id === userId
}

/** Who may set a document's template and values: its uploader (Contributor) or a Repo Admin
 * (REQ-EXT-7, REQ-EXT-9); the same rule as deactivating it. */
export function canChangeDocument(role: Role, uploaderId: string, userId: string): boolean {
  if (includesRole(role, 'repo_admin')) return true
  return role === 'contributor' && uploaderId === userId
}

/** Roles a member may be given: only a Global Admin appoints Repo Admins. */
export function assignableRoles(isGlobalAdmin: boolean): Role[] {
  return isGlobalAdmin ? ['reader', 'contributor', 'repo_admin'] : ['reader', 'contributor']
}

/** Only a Global Admin changes or revokes the role of a Repo Admin. */
export function canChangeMember(isGlobalAdmin: boolean, memberRole: Role): boolean {
  return isGlobalAdmin || memberRole !== 'repo_admin'
}

export const ROLE_LABELS: Record<Role, string> = {
  reader: 'Reader',
  contributor: 'Contributor',
  repo_admin: 'Repo Admin',
}
