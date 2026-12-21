import {
  ActionIcon,
  Alert,
  Button,
  Group,
  type InputWrapperProps,
  Modal,
  Paper,
  Select,
  SimpleGrid,
  Stack,
  TagsInput,
  Text,
  TextInput,
  Textarea,
  Tooltip,
} from '@mantine/core'
import { useForm } from '@mantine/form'
import { notifications } from '@mantine/notifications'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage, unwrap, type FieldType, type Template, type TemplateBody } from '../api/client'
import { FIELD_KEY_PATTERN, FIELD_TYPE_LABELS, keyFromLabel } from '../extraction/fields'

const MAX_FIELDS = 30
const fieldOrder: InputWrapperProps['inputWrapperOrder'] = ['label', 'input', 'description', 'error']

interface FieldDraft {
  key: string
  label: string
  type: FieldType
  choices: string[]
  instruction: string
  /** A field of the stored template: its key and type cannot change (REQ-EXT-2). */
  stored: boolean
}

interface Draft {
  name: string
  description: string
  fields: FieldDraft[]
}

function draftOf(template: Template | null): Draft {
  if (template === null) {
    return { name: '', description: '', fields: [emptyField()] }
  }
  return {
    name: template.name,
    description: template.description ?? '',
    fields: template.fields.map((f) => ({
      key: f.key,
      label: f.label,
      type: f.type,
      choices: f.choices,
      instruction: f.instruction ?? '',
      stored: true,
    })),
  }
}

function emptyField(): FieldDraft {
  return { key: '', label: '', type: 'text', choices: [], instruction: '', stored: false }
}

function toBody(draft: Draft): TemplateBody {
  return {
    name: draft.name.trim(),
    description: draft.description.trim() === '' ? null : draft.description.trim(),
    fields: draft.fields.map((f) => ({
      key: f.key,
      label: f.label.trim(),
      type: f.type,
      choices: f.type === 'choice' ? f.choices : [],
      instruction: f.instruction.trim() === '' ? null : f.instruction.trim(),
    })),
  }
}

interface Props {
  opened: boolean
  onClose: () => void
  /** The template to change, or null to create one. */
  template: Template | null
  /** Where a new template is created: a repository, or null for a global template. */
  repositoryId: string | null
}

/** Create or change an extraction template (US-20, REQ-EXT-1, REQ-EXT-2). */
export function TemplateEditor({ opened, onClose, template, repositoryId }: Props) {
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      size="xl"
      title={template === null ? 'New template' : `Change template "${template.name}"`}
    >
      {/* Mounted per opening, so the form starts from the template each time. */}
      {opened && <TemplateForm template={template} repositoryId={repositoryId} onDone={onClose} />}
    </Modal>
  )
}

function TemplateForm({
  template,
  repositoryId,
  onDone,
}: {
  template: Template | null
  repositoryId: string | null
  onDone: () => void
}) {
  const queryClient = useQueryClient()
  const form = useForm<Draft>({
    initialValues: draftOf(template),
    validate: {
      name: (value) => (value.trim() === '' ? 'Enter a name.' : null),
      fields: {
        label: (value) => (value.trim() === '' ? 'Enter a label.' : null),
        key: (value, values) => {
          if (!FIELD_KEY_PATTERN.test(value)) return 'Lowercase letter, then letters, digits or _.'
          return values.fields.filter((f) => f.key === value).length > 1 ? 'Keys must differ.' : null
        },
        choices: (value, values, path) => {
          const index = Number(path.split('.')[1])
          return values.fields[index]?.type === 'choice' && value.length === 0 ? 'Add at least one choice.' : null
        },
      },
    },
  })

  const save = useMutation({
    mutationFn: async (body: TemplateBody) => {
      if (template !== null) {
        return unwrap(
          await api.PUT('/api/v1/templates/{template_id}', {
            params: { path: { template_id: template.id } },
            body,
          }),
        )
      }
      if (repositoryId !== null) {
        return unwrap(
          await api.POST('/api/v1/repositories/{repository_id}/templates', {
            params: { path: { repository_id: repositoryId } },
            body,
          }),
        )
      }
      return unwrap(await api.POST('/api/v1/templates', { body }))
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ['templates'] })
      await queryClient.invalidateQueries({ queryKey: ['repositories'] })
      await queryClient.invalidateQueries({ queryKey: ['documents'] })
      notifications.show({ color: 'green', message: `Template "${saved.name}" saved (version ${saved.version}).` })
      onDone()
    },
  })

  const removed = template?.fields.filter((f) => !form.values.fields.some((d) => d.stored && d.key === f.key)) ?? []

  return (
    <form onSubmit={form.onSubmit((values) => save.mutate(toBody(values)))}>
      <Stack>
        {save.isError && <Alert color="red">{errorMessage(save.error)}</Alert>}
        <TextInput label="Name" maxLength={100} withAsterisk {...form.getInputProps('name')} />
        <Textarea label="Description" maxLength={500} autosize minRows={1} {...form.getInputProps('description')} />
        <Text fw={600} size="sm">
          Fields
        </Text>
        {form.values.fields.map((field, index) => (
          <Paper key={index} withBorder p="sm">
            <Stack gap="xs">
              <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
                <TextInput
                  label="Label"
                  maxLength={100}
                  withAsterisk
                  {...form.getInputProps(`fields.${index}.label`)}
                  onChange={(event) => {
                    const label = event.currentTarget.value
                    form.setFieldValue(`fields.${index}.label`, label)
                    // A new field's key follows its label until the key is edited by hand.
                    if (!field.stored && (field.key === '' || field.key === keyFromLabel(field.label))) {
                      form.setFieldValue(`fields.${index}.key`, keyFromLabel(label))
                    }
                  }}
                />
                <TextInput
                  label="Key"
                  inputWrapperOrder={fieldOrder}
                  description={field.stored ? 'Cannot be changed' : 'Used in the API and the search'}
                  maxLength={40}
                  disabled={field.stored}
                  withAsterisk
                  {...form.getInputProps(`fields.${index}.key`)}
                />
                <Select
                  label="Type"
                  inputWrapperOrder={fieldOrder}
                  description={field.stored ? 'Cannot be changed' : 'Values are checked against it'}
                  data={Object.entries(FIELD_TYPE_LABELS).map(([value, label]) => ({ value, label }))}
                  disabled={field.stored}
                  allowDeselect={false}
                  {...form.getInputProps(`fields.${index}.type`)}
                />
              </SimpleGrid>
              {field.type === 'choice' && (
                <TagsInput
                  label="Choices"
                  inputWrapperOrder={fieldOrder}
                  description={field.stored ? 'Choices can be added, not removed' : 'Press Enter after each choice'}
                  maxTags={50}
                  {...form.getInputProps(`fields.${index}.choices`)}
                />
              )}
              <Group align="flex-end" wrap="nowrap">
                <TextInput
                  flex={1}
                  miw={0}
                  label="Instruction for the extraction"
                  placeholder="Optional, e.g. where the value usually is"
                  maxLength={500}
                  {...form.getInputProps(`fields.${index}.instruction`)}
                />
                <Tooltip label="Remove field">
                  <ActionIcon
                    variant="subtle"
                    color="red"
                    size="lg"
                    aria-label={`Remove field ${field.label || index + 1}`}
                    disabled={form.values.fields.length === 1}
                    onClick={() => form.removeListItem('fields', index)}
                  >
                    <IconTrash size={16} />
                  </ActionIcon>
                </Tooltip>
              </Group>
            </Stack>
          </Paper>
        ))}
        <Group>
          <Button
            variant="default"
            leftSection={<IconPlus size={16} />}
            disabled={form.values.fields.length >= MAX_FIELDS}
            onClick={() => form.insertListItem('fields', emptyField())}
          >
            Add field
          </Button>
        </Group>
        {removed.length > 0 && (
          <Alert color="orange">
            Removing {removed.map((f) => `"${f.label}"`).join(', ')} deletes the values of these fields in every
            document.
          </Alert>
        )}
        {template !== null && (
          <Text size="xs" c="dimmed">
            Documents keep their values; they are marked as outdated until their extraction is restarted.
          </Text>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onDone}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save
          </Button>
        </Group>
      </Stack>
    </form>
  )
}
