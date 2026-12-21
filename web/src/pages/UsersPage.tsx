import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Checkbox,
  Group,
  Modal,
  Pagination,
  PasswordInput,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
  Tooltip,
} from '@mantine/core'
import { useForm } from '@mantine/form'
import { useDisclosure } from '@mantine/hooks'
import { modals } from '@mantine/modals'
import { notifications } from '@mantine/notifications'
import { IconPencil, IconPlus, IconUserOff } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorMessage, unwrap, type User } from '../api/client'
import { queryKeys } from '../api/queries'
import { useCurrentUser } from '../auth/useAuth'
import { TablePanel } from '../components/TablePanel'

const PAGE_SIZE = 50
const USERNAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]*$/

function validateUsername(value: string): string | null {
  const name = value.trim()
  if (name.length < 3 || name.length > 64) return 'Use 3 to 64 characters.'
  if (!USERNAME_PATTERN.test(name)) return "Use ASCII letters, digits, '.', '_' and '-', starting with a letter or digit."
  return null
}

export function UsersPage() {
  const currentUser = useCurrentUser()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)
  const [creating, createModal] = useDisclosure()
  const [editing, setEditing] = useState<User | null>(null)

  const users = useQuery({
    queryKey: queryKeys.users(page),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/users', {
          params: { query: { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE } },
        }),
      ),
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['users'] })

  const deactivate = useMutation({
    mutationFn: async (user: User) =>
      unwrap(
        await api.POST('/api/v1/users/{user_id}/deactivate', { params: { path: { user_id: user.id } } }),
      ),
    onSuccess: (_, user) => {
      notifications.show({ message: `${user.username} was deactivated and logged out.` })
      void refresh()
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  function confirmDeactivate(user: User) {
    modals.openConfirmModal({
      title: 'Deactivate user',
      children: (
        <Text size="sm">
          {user.username} can no longer log in, and their current session ends with the next request. Their
          documents stay available.
        </Text>
      ),
      labels: { confirm: 'Deactivate', cancel: 'Cancel' },
      confirmProps: { color: 'red' },
      onConfirm: () => deactivate.mutate(user),
    })
  }

  const totalPages = users.data ? Math.ceil(users.data.total / PAGE_SIZE) : 0

  return (
    <Stack maw={900}>
      <Group justify="space-between">
        <Title order={2}>Users</Title>
        <Button leftSection={<IconPlus size={16} />} onClick={createModal.open}>
          New user
        </Button>
      </Group>

      {users.isError && <Alert color="red">{errorMessage(users.error)}</Alert>}

      {users.data && (
        <TablePanel label="Users" minWidth={376}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Username</Table.Th>
              <Table.Th miw={114}>Status</Table.Th>
              <Table.Th w={1} aria-label="Actions" />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {users.data.items.map((user) => (
              <Table.Tr key={user.id}>
                <Table.Td>
                  <Group gap="xs">
                    <Text size="sm" fw={500}>{user.username}</Text>
                    {user.is_global_admin && (
                      <Badge variant="default" size="sm">
                        Global Admin
                      </Badge>
                    )}
                    {user.id === currentUser.id && (
                      <Badge variant="light" size="sm">
                        you
                      </Badge>
                    )}
                  </Group>
                </Table.Td>
                <Table.Td>
                  <Badge color={user.active ? 'green' : 'gray'} variant="light">
                    {user.active ? 'active' : 'inactive'}
                  </Badge>
                </Table.Td>
                <Table.Td>
                  {user.active && (
                    <Group gap={4} wrap="nowrap" justify="flex-end">
                      <Tooltip label="Edit">
                        <ActionIcon variant="subtle" aria-label={`Edit ${user.username}`} onClick={() => setEditing(user)}>
                          <IconPencil size={16} />
                        </ActionIcon>
                      </Tooltip>
                      <Tooltip label="Deactivate">
                        <ActionIcon
                          variant="subtle"
                          color="red"
                          aria-label={`Deactivate ${user.username}`}
                          onClick={() => confirmDeactivate(user)}
                        >
                          <IconUserOff size={16} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </TablePanel>
      )}

      {totalPages > 1 && <Pagination total={totalPages} value={page} onChange={setPage} />}

      <CreateUserModal opened={creating} onClose={createModal.close} onCreated={refresh} />
      {editing !== null && (
        <EditUserModal user={editing} onClose={() => setEditing(null)} onSaved={refresh} />
      )}
    </Stack>
  )
}

function CreateUserModal({
  opened,
  onClose,
  onCreated,
}: {
  opened: boolean
  onClose: () => void
  onCreated: () => void
}) {
  const form = useForm({
    initialValues: { username: '', password: '', is_global_admin: false },
    validate: {
      username: validateUsername,
      password: (value) => (value.length < 12 || value.length > 256 ? 'Use 12 to 256 characters.' : null),
    },
  })
  const create = useMutation({
    mutationFn: async (values: typeof form.values) =>
      unwrap(
        await api.POST('/api/v1/users', {
          body: { ...values, username: values.username.trim() },
        }),
      ),
    onSuccess: (user) => {
      notifications.show({ color: 'green', message: `User ${user.username} created.` })
      form.reset()
      onCreated()
      onClose()
    },
  })

  return (
    <Modal opened={opened} onClose={onClose} title="New user">
      <form onSubmit={form.onSubmit((values) => create.mutate(values))}>
        <Stack>
          {create.isError && <Alert color="red">{errorMessage(create.error)}</Alert>}
          <TextInput label="Username" autoComplete="off" data-autofocus {...form.getInputProps('username')} />
          <PasswordInput
            label="Initial password"
            description="12 to 256 characters; give it to the user on a separate channel."
            autoComplete="new-password"
            {...form.getInputProps('password')}
          />
          <Checkbox label="Global Admin" {...form.getInputProps('is_global_admin', { type: 'checkbox' })} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Create
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  )
}

function EditUserModal({ user, onClose, onSaved }: { user: User; onClose: () => void; onSaved: () => void }) {
  const form = useForm({
    initialValues: { username: user.username, is_global_admin: user.is_global_admin },
    validate: { username: validateUsername },
  })
  const save = useMutation({
    mutationFn: async (values: typeof form.values) =>
      unwrap(
        await api.PATCH('/api/v1/users/{user_id}', {
          params: { path: { user_id: user.id } },
          body: { username: values.username.trim(), is_global_admin: values.is_global_admin },
        }),
      ),
    onSuccess: (updated) => {
      notifications.show({ color: 'green', message: `User ${updated.username} saved.` })
      onSaved()
      onClose()
    },
  })

  return (
    <Modal opened onClose={onClose} title={`Edit ${user.username}`}>
      <form onSubmit={form.onSubmit((values) => save.mutate(values))}>
        <Stack>
          {save.isError && <Alert color="red">{errorMessage(save.error)}</Alert>}
          <TextInput label="Username" {...form.getInputProps('username')} />
          <Checkbox label="Global Admin" {...form.getInputProps('is_global_admin', { type: 'checkbox' })} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  )
}
