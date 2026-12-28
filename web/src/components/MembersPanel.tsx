import { ActionIcon, Alert, Badge, Button, Group, Select, Stack, Table, Text, TextInput, Tooltip } from '@mantine/core'
import { useForm } from '@mantine/form'
import { modals } from '@mantine/modals'
import { notifications } from '@mantine/notifications'
import { IconUserMinus, IconUserPlus } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage, unwrap, type Member, type Role } from '../api/client'
import { MAX_PAGE_SIZE, queryKeys } from '../api/queries'
import { useCurrentUser } from '../auth/useAuth'
import { assignableRoles, canChangeMember, ROLE_LABELS } from '../auth/permissions'

export function MembersPanel({ repositoryId }: { repositoryId: string }) {
  const user = useCurrentUser()
  const queryClient = useQueryClient()
  const roles = assignableRoles(user.is_global_admin)
  const roleOptions = roles.map((role) => ({ value: role, label: ROLE_LABELS[role] }))

  const members = useQuery({
    queryKey: queryKeys.members(repositoryId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/repositories/{repository_id}/members', {
          params: { path: { repository_id: repositoryId }, query: { limit: MAX_PAGE_SIZE } },
        }),
      ),
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.members(repositoryId) })

  const setRole = useMutation({
    mutationFn: async ({ username, role }: { username: string; role: Role }) =>
      unwrap(
        await api.PUT('/api/v1/repositories/{repository_id}/members/{username}', {
          params: { path: { repository_id: repositoryId, username } },
          body: { role },
        }),
      ),
    onSuccess: (member) => {
      notifications.show({ color: 'green', message: `${member.username} is now ${ROLE_LABELS[member.role]}.` })
      void refresh()
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  const revoke = useMutation({
    mutationFn: async (username: string) =>
      unwrap(
        await api.DELETE('/api/v1/repositories/{repository_id}/members/{username}', {
          params: { path: { repository_id: repositoryId, username } },
        }),
      ),
    onSuccess: (_, username) => {
      notifications.show({ message: `${username} was removed from the repository.` })
      void refresh()
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  const form = useForm({
    initialValues: { username: '', role: 'reader' as Role },
    validate: { username: (value) => (value.trim() === '' ? 'Enter a username.' : null) },
  })

  function confirmRevoke(member: Member) {
    modals.openConfirmModal({
      title: 'Remove member',
      children: (
        <Text size="sm">
          {member.username} loses access to this repository and its documents immediately.
        </Text>
      ),
      labels: { confirm: 'Remove', cancel: 'Cancel' },
      confirmProps: { color: 'red' },
      onConfirm: () => revoke.mutate(member.username),
    })
  }

  return (
    <Stack>
      <form
        onSubmit={form.onSubmit((values) =>
          setRole.mutate(
            { username: values.username.trim(), role: values.role },
            { onSuccess: () => form.reset() },
          ),
        )}
      >
        <Group align="flex-end">
          <TextInput label="Username" placeholder="e.g. frank" {...form.getInputProps('username')} />
          <Select label="Role" data={roleOptions} allowDeselect={false} {...form.getInputProps('role')} />
          <Button type="submit" leftSection={<IconUserPlus size={16} />} loading={setRole.isPending}>
            Add or change
          </Button>
        </Group>
      </form>

      {members.isError && <Alert color="red">{errorMessage(members.error)}</Alert>}

      {members.data && members.data.items.length === 0 && <Text c="dimmed">No members yet.</Text>}

      {members.data && members.data.items.length > 0 && (
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>User</Table.Th>
              <Table.Th>Role</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {members.data.items.map((member) => {
              const editable = canChangeMember(user.is_global_admin, member.role)
              return (
                <Table.Tr key={member.user_id}>
                  <Table.Td>
                    <Group gap="xs">
                      <Text size="sm">{member.username}</Text>
                      {!member.user_active && (
                        <Badge color="gray" size="xs">
                          inactive
                        </Badge>
                      )}
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    {editable ? (
                      <Select
                        size="xs"
                        w={160}
                        data={roleOptions}
                        value={member.role}
                        allowDeselect={false}
                        aria-label={`Role of ${member.username}`}
                        onChange={(value) =>
                          value !== null &&
                          value !== member.role &&
                          setRole.mutate({ username: member.username, role: value as Role })
                        }
                      />
                    ) : (
                      <Badge variant="light">{ROLE_LABELS[member.role]}</Badge>
                    )}
                  </Table.Td>
                  <Table.Td>
                    {editable && (
                      <Tooltip label="Remove">
                        <ActionIcon
                          variant="subtle"
                          color="red"
                          aria-label={`Remove ${member.username}`}
                          onClick={() => confirmRevoke(member)}
                        >
                          <IconUserMinus size={16} />
                        </ActionIcon>
                      </Tooltip>
                    )}
                  </Table.Td>
                </Table.Tr>
              )
            })}
          </Table.Tbody>
        </Table>
      )}
    </Stack>
  )
}
