import type { DocumentInfo } from '../api/client'
import {
  assignableRoles,
  canChangeMember,
  canDeactivateDocument,
  canManageRepository,
  canUpload,
} from './permissions'

function documentBy(uploaderId: string): DocumentInfo {
  return {
    id: 'd1',
    repository_id: 'r1',
    name: 'contract.pdf',
    size_bytes: 1000,
    sha256: 'x',
    uploader: { id: uploaderId, username: 'bob' },
    uploaded_at: '2026-12-07T10:00:00Z',
    status: 'indexed',
  }
}

describe('repository permissions shown in the UI', () => {
  test('only contributors and repo admins see the upload zone', () => {
    expect(canUpload('reader')).toBe(false)
    expect(canUpload('contributor')).toBe(true)
    expect(canUpload('repo_admin')).toBe(true)
  })

  test('only repo admins see members and settings', () => {
    expect(canManageRepository('contributor')).toBe(false)
    expect(canManageRepository('repo_admin')).toBe(true)
  })

  test('a contributor may deactivate only their own uploads, a repo admin any', () => {
    expect(canDeactivateDocument('contributor', documentBy('me'), 'me')).toBe(true)
    expect(canDeactivateDocument('contributor', documentBy('other'), 'me')).toBe(false)
    expect(canDeactivateDocument('reader', documentBy('me'), 'me')).toBe(false)
    expect(canDeactivateDocument('repo_admin', documentBy('other'), 'me')).toBe(true)
  })

  test('only a global admin appoints or changes repo admins', () => {
    expect(assignableRoles(false)).toEqual(['reader', 'contributor'])
    expect(assignableRoles(true)).toContain('repo_admin')
    expect(canChangeMember(false, 'repo_admin')).toBe(false)
    expect(canChangeMember(false, 'contributor')).toBe(true)
    expect(canChangeMember(true, 'repo_admin')).toBe(true)
  })
})
