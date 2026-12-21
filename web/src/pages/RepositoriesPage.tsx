import { Alert, Anchor, Badge, Button, Group, Modal, Stack, Table, Text, TextInput, Title } from '@mantine/core'
import { useForm } from '@mantine/form'
import { useDisclosure } from '@mantine/hooks'
import { notifications } from '@mantine/notifications'
import { IconPlus } from '@tabler/icons-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { api, errorMessage, unwrap } from '../api/client'
import { queryKeys, useRepositories } from '../api/queries'
import { useCurrentUser } from '../auth/useAuth'
import { ROLE_LABELS } from '../auth/permissions'
import { TablePanel } from '../components/TablePanel'

export function RepositoriesPage() {
  const user = useCurrentUser()
  const repositories = useRepositories()
  const [creating, { open, close }] = useDisclosure()

  return (
    <Stack maw={900}>
      <Group justify="space-between">
        <Title order={2}>Repositories</Title>
        {user.is_global_admin && (
          <Button leftSection={<IconPlus size={16} />} onClick={open}>
            New repository
          </Button>
        )}
      </Group>

      {repositories.isError && <Alert color="red">{errorMessage(repositories.error)}</Alert>}

      {repositories.data && repositories.data.items.length === 0 && (
        <Text size="sm" c="dimmed">
          {user.is_global_admin
            ? 'There are no repositories yet.'
            : 'You are not a member of any repository yet. Ask a Repo Admin to add you.'}
        </Text>
      )}

      {repositories.data && repositories.data.items.length > 0 && (
        <TablePanel label="Repositories" minWidth={260}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Name</Table.Th>
              <Table.Th miw={126}>Your role</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {repositories.data.items.map((repository) => (
              <Table.Tr key={repository.id}>
                <Table.Td>
                  <Anchor component={Link} to={`/repositories/${repository.id}`} size="sm" fw={500}>
                    {repository.name}
                  </Anchor>
                </Table.Td>
                <Table.Td>
                  <Badge variant="default" size="sm">{ROLE_LABELS[repository.role]}</Badge>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </TablePanel>
      )}

      <CreateRepositoryModal opened={creating} onClose={close} />
    </Stack>
  )
}

function CreateRepositoryModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const form = useForm({
    initialValues: { name: '' },
    validate: { name: (value) => (value.trim() === '' ? 'Enter a name.' : null) },
  })
  const create = useMutation({
    mutationFn: async (name: string) => unwrap(await api.POST('/api/v1/repositories', { body: { name } })),
    onSuccess: async (repository) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.repositories })
      notifications.show({ color: 'green', message: `Repository "${repository.name}" created.` })
      form.reset()
      onClose()
      navigate(`/repositories/${repository.id}`)
    },
  })

  return (
    <Modal opened={opened} onClose={onClose} title="New repository">
      <form onSubmit={form.onSubmit((values) => create.mutate(values.name.trim()))}>
        <Stack>
          {create.isError && <Alert color="red">{errorMessage(create.error)}</Alert>}
          <TextInput label="Name" maxLength={100} data-autofocus {...form.getInputProps('name')} />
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
