import { Alert, Button, Group, Paper, Stack, TextInput } from '@mantine/core'
import { useForm } from '@mantine/form'
import { notifications } from '@mantine/notifications'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage, unwrap, type Repository } from '../api/client'
import { queryKeys } from '../api/queries'

export function RepositorySettingsPanel({ repository }: { repository: Repository }) {
  const queryClient = useQueryClient()
  const form = useForm({
    initialValues: { name: repository.name },
    validate: { name: (value) => (value.trim() === '' ? 'Enter a name.' : null) },
  })

  const rename = useMutation({
    mutationFn: async (name: string) =>
      unwrap(
        await api.PATCH('/api/v1/repositories/{repository_id}', {
          params: { path: { repository_id: repository.id } },
          body: { name },
        }),
      ),
    onSuccess: async (updated) => {
      form.resetDirty({ name: updated.name })
      await queryClient.invalidateQueries({ queryKey: queryKeys.repositories })
      notifications.show({ color: 'green', message: `Renamed to "${updated.name}".` })
    },
  })

  return (
    <Paper
      component="form"
      withBorder
      maw={480}
      p="md"
      onSubmit={form.onSubmit((values) => rename.mutate(values.name.trim()))}
    >
      <Stack>
        {rename.isError && <Alert color="red">{errorMessage(rename.error)}</Alert>}
        <TextInput label="Repository name" maxLength={100} {...form.getInputProps('name')} />
        <Group>
          <Button type="submit" loading={rename.isPending} disabled={!form.isDirty()}>
            Rename
          </Button>
        </Group>
      </Stack>
    </Paper>
  )
}
