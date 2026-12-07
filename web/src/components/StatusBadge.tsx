import { Badge, Loader } from '@mantine/core'
import type { ProcessingStatus } from '../api/client'
import { isProcessing } from '../api/queries'

const COLORS: Record<ProcessingStatus, string> = {
  pending: 'gray',
  processing: 'blue',
  indexed: 'green',
  failed: 'red',
}

export function StatusBadge({ status }: { status: ProcessingStatus }) {
  return (
    <Badge
      color={COLORS[status]}
      variant="light"
      leftSection={isProcessing(status) ? <Loader size={10} color={COLORS[status]} /> : undefined}
    >
      {status}
    </Badge>
  )
}
