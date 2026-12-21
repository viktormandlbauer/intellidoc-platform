import { Box, Group, Paper, Text, useComputedColorScheme } from '@mantine/core'
import { useElementSize } from '@mantine/hooks'
import { useMemo, useState } from 'react'
import type { MapPassage, MapQuestion } from '../api/client'
import { fitToBox, formatSimilarity, nearestWithin, type Thresholds } from '../map/geometry'
import { LANGUAGES } from '../map/palette'

const PAD = 24
const HIT_RADIUS = 14
const DIMMED = 0.28
const TOOLTIP_WIDTH = 320

interface Props {
  passages: MapPassage[]
  question: MapQuestion | null
  thresholds: Thresholds
  /** Repository whose passages stay in full colour; the others dim. */
  highlightRepositoryId: string | null
  /** Passage highlighted from outside, e.g. the list of nearest passages. */
  activeIndex: number | null
  onOpen: (passage: MapPassage) => void
  height: number
}

/** The passage map: one dot per passage, coloured by language, and the question with its neighbours. */
export function PassageMapChart({
  passages,
  question,
  thresholds,
  highlightRepositoryId,
  activeIndex,
  onOpen,
  height,
}: Props) {
  const { ref, width } = useElementSize()
  const scheme = useComputedColorScheme('light')
  const [hovered, setHovered] = useState<number | null>(null)
  const colour = useMemo(
    () => Object.fromEntries(LANGUAGES.map((l) => [l.key, scheme === 'dark' ? l.dark : l.light])),
    [scheme],
  )

  const fit = useMemo(
    () => fitToBox(question ? [...passages, question] : passages, width, height, PAD),
    [passages, question, width, height],
  )
  const screen = useMemo(() => passages.map((p) => ({ x: fit.x(p.x), y: fit.y(p.y) })), [passages, fit])
  const near = useMemo(
    () => new Map(question?.nearest.map((n) => [n.index, n.similarity]) ?? []),
    [question],
  )
  // Neighbours are drawn last, so they stay on top of the dimmed dots.
  const order = useMemo(
    () => passages.map((_, i) => i).sort((a, b) => Number(near.has(a)) - Number(near.has(b))),
    [passages, near],
  )

  function pointerAt(event: React.MouseEvent<SVGSVGElement>): number | null {
    const box = event.currentTarget.getBoundingClientRect()
    return nearestWithin(screen, event.clientX - box.left, event.clientY - box.top, HIT_RADIUS)
  }

  const focus = hovered ?? activeIndex
  const shown = (index: number) =>
    near.has(index) ||
    (highlightRepositoryId === null ? question === null : passages[index].repository_id === highlightRepositoryId)
  const tooltip = hovered === null ? null : passages[hovered]
  const point = hovered === null ? null : screen[hovered]

  return (
    <Box ref={ref} pos="relative" h={height}>
      {width > 0 && (
        <svg
          width={width}
          height={height}
          role="img"
          aria-label="Map of passages by meaning"
          style={{ display: 'block', cursor: hovered === null ? 'default' : 'pointer', touchAction: 'none' }}
          onPointerMove={(event) => setHovered(pointerAt(event))}
          onPointerLeave={() => setHovered(null)}
          onClick={(event) => {
            const index = pointerAt(event)
            if (index !== null) onOpen(passages[index])
          }}
        >
          {question &&
            question.nearest.map((n) => {
              const used = n.similarity >= thresholds.answer
              return (
                <line
                  key={n.index}
                  x1={fit.x(question.x)}
                  y1={fit.y(question.y)}
                  x2={screen[n.index].x}
                  y2={screen[n.index].y}
                  stroke="var(--mantine-color-text)"
                  strokeWidth={used ? 1.5 : 1}
                  strokeOpacity={used ? 0.7 : 0.3}
                  strokeDasharray={used ? undefined : '3 3'}
                />
              )
            })}
          {order.map((index) => {
            const passage = passages[index]
            const big = near.has(index) || focus === index
            return (
              <circle
                key={passage.chunk_id}
                cx={screen[index].x}
                cy={screen[index].y}
                r={big ? 6 : 4}
                fill={colour[passage.language]}
                stroke={focus === index ? 'var(--mantine-color-text)' : 'var(--app-surface)'}
                strokeWidth={2}
                opacity={shown(index) ? 1 : DIMMED}
              />
            )
          })}
          {question && <QuestionMarker x={fit.x(question.x)} y={fit.y(question.y)} text={question.text} width={width} />}
        </svg>
      )}
      {tooltip && point && hovered !== null && (
        <Paper
          withBorder
          shadow="sm"
          p="xs"
          maw={Math.min(width, TOOLTIP_WIDTH)}
          style={{
            position: 'absolute',
            pointerEvents: 'none',
            zIndex: 2,
            left: Math.min(point.x + 12, Math.max(0, width - TOOLTIP_WIDTH)),
            ...(point.y < height / 2 ? { top: point.y + 12 } : { bottom: height - point.y + 12 }),
          }}
        >
          <Text size="sm" fw={600} truncate>
            {tooltip.document_name}
          </Text>
          <Text size="xs" c="dimmed">
            {tooltip.repository_name} · page {tooltip.page}
          </Text>
          <Text size="xs" lineClamp={4} mt={4}>
            {tooltip.excerpt}
          </Text>
          {near.has(hovered) && (
            <Text size="xs" fw={600} mt={4} style={{ fontVariantNumeric: 'tabular-nums' }}>
              Similarity {formatSimilarity(near.get(hovered)!)}
            </Text>
          )}
        </Paper>
      )}
    </Box>
  )
}

function QuestionMarker({ x, y, text, width }: { x: number; y: number; text: string; width: number }) {
  const right = x < width * 0.6
  const label = text.length > 48 ? `${text.slice(0, 47)}…` : text
  return (
    <g pointerEvents="none">
      <rect
        x={x - 6}
        y={y - 6}
        width={12}
        height={12}
        transform={`rotate(45 ${x} ${y})`}
        fill="var(--mantine-color-text)"
        stroke="var(--app-surface)"
        strokeWidth={2}
      />
      <text
        x={x + (right ? 12 : -12)}
        y={y + 4}
        textAnchor={right ? 'start' : 'end'}
        fontSize={12}
        fontWeight={600}
        fill="var(--mantine-color-text)"
        stroke="var(--app-surface)"
        strokeWidth={4}
        strokeLinejoin="round"
        paintOrder="stroke"
      >
        {label}
      </text>
    </g>
  )
}

/** Legend of the language colours and the question marker. */
export function PassageMapLegend({ counts }: { counts: Record<string, number> }) {
  const scheme = useComputedColorScheme('light')
  return (
    <Group gap="sm">
      {LANGUAGES.filter((l) => counts[l.key]).map((l) => (
        <Group key={l.key} gap={6} wrap="nowrap">
          <Box w={10} h={10} style={{ borderRadius: '50%', background: scheme === 'dark' ? l.dark : l.light }} />
          <Text size="xs" c="dimmed">
            {l.label} ({counts[l.key]})
          </Text>
        </Group>
      ))}
      <Group gap={6} wrap="nowrap">
        <Box w={9} h={9} bg="var(--mantine-color-text)" style={{ transform: 'rotate(45deg)' }} />
        <Text size="xs" c="dimmed">
          Question
        </Text>
      </Group>
    </Group>
  )
}
