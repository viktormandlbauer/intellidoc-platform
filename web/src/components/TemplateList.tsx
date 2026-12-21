import { ActionIcon, Badge, Group, Stack, Table, Text, Tooltip } from '@mantine/core'
import { modals } from '@mantine/modals'
import { notifications } from '@mantine/notifications'
import { IconArchive, IconPencil } from '@tabler/icons-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { api, errorMessage, unwrap, type Template } from '../api/client'
import { FIELD_TYPE_LABELS } from '../extraction/fields'
import { TablePanel } from './TablePanel'

interface Props {
  templates: readonly Template[]
  /** Whether the user may change and deactivate this template. */
  canManage: (template: Template) => boolean
  onEdit: (template: Template) => void
  /** Extra content per row, e.g. the enable switch of a repository. */
  extra?: (template: Template) => ReactNode
  extraHeader?: string
}

/** Templates with their fields (REQ-EXT-3); change and deactivate for those who may (REQ-EXT-2). */
export function TemplateList({ templates, canManage, onEdit, extra, extraHeader }: Props) {
  const queryClient = useQueryClient()
  const deactivate = useMutation({
    mutationFn: async (template: Template) =>
      unwrap(
        await api.POST('/api/v1/templates/{template_id}/deactivate', {
          params: { path: { template_id: template.id } },
        }),
      ),
    onSuccess: async (_, template) => {
      await queryClient.invalidateQueries({ queryKey: ['templates'] })
      await queryClient.invalidateQueries({ queryKey: ['repositories'] })
      notifications.show({ message: `Template "${template.name}" was deactivated.` })
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  function confirmDeactivate(template: Template) {
    modals.openConfirmModal({
      title: 'Deactivate template',
      children: (
        <Text size="sm">
          "{template.name}" can no longer be chosen and is no longer a default. Documents keep their values and
          stay searchable by them.
        </Text>
      ),
      labels: { confirm: 'Deactivate', cancel: 'Cancel' },
      confirmProps: { color: 'red' },
      onConfirm: () => deactivate.mutate(template),
    })
  }

  if (templates.length === 0) return <Text size="sm" c="dimmed">No templates yet.</Text>

  return (
    <TablePanel label={extra ? 'Global templates' : 'Templates'} minWidth={500}>
      <Table.Thead>
        <Table.Tr>
          <Table.Th miw={170}>Template</Table.Th>
          <Table.Th miw={165}>Fields</Table.Th>
          {extra && <Table.Th>{extraHeader}</Table.Th>}
          <Table.Th w={1} aria-label="Actions" />
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {templates.map((template) => (
          <Table.Tr key={template.id}>
            <Table.Td>
              <Stack gap={2}>
                <Group gap={6}>
                  <Text size="sm" fw={600}>{template.name}</Text>
                  {template.repository_id === null && (
                    <Badge size="sm" variant="default">
                      Global
                    </Badge>
                  )}
                </Group>
                {template.description && (
                  <Text size="xs" c="dimmed">
                    {template.description}
                  </Text>
                )}
                <Text size="xs" c="dimmed">
                  Version {template.version}
                </Text>
              </Stack>
            </Table.Td>
            <Table.Td>
              <Group gap={4}>
                {template.fields.map((field) => (
                  <Tooltip key={field.key} label={`${field.key} · ${FIELD_TYPE_LABELS[field.type]}`}>
                    <Badge variant="default" tt="none" fw={500}>
                      {field.label}
                    </Badge>
                  </Tooltip>
                ))}
              </Group>
            </Table.Td>
            {extra && <Table.Td>{extra(template)}</Table.Td>}
            <Table.Td>
              {canManage(template) && (
                <Group gap={4} wrap="nowrap" justify="flex-end">
                  <Tooltip label="Change">
                    <ActionIcon variant="subtle" aria-label={`Change ${template.name}`} onClick={() => onEdit(template)}>
                      <IconPencil size={16} />
                    </ActionIcon>
                  </Tooltip>
                  <Tooltip label="Deactivate">
                    <ActionIcon
                      variant="subtle"
                      color="red"
                      aria-label={`Deactivate ${template.name}`}
                      onClick={() => confirmDeactivate(template)}
                    >
                      <IconArchive size={16} />
                    </ActionIcon>
                  </Tooltip>
                </Group>
              )}
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </TablePanel>
  )
}
