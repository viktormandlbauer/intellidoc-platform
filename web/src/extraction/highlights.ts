/**
 * Marks extracted values in the text layer of a PDF page (ADR-0019, rule 5).
 *
 * A value's source text is the value as the model quoted it from the document's text. It is
 * found in the page's text items with whitespace and case ignored, as the API checked it,
 * because line breaks and spaces differ between the document text and the PDF's text layer,
 * and a value is often split over several text items.
 */

/** A value to mark: its field and the text it is written as. */
export interface Highlight {
  key: string
  label: string
  text: string
}

/** A range of one text item's string to mark for a field. */
export interface Mark {
  start: number
  end: number
  key: string
  label: string
}

/** Text items as pdf.js returns them; marked-content items have no string. */
type TextContentItem = { str: string } | object

interface Position {
  item: number
  offset: number
}

function squashed(text: string): string {
  return text.replace(/\s+/g, '').toLowerCase()
}

/**
 * The marks per text item index for every occurrence of each highlight's text. Highlights are
 * marked in the given order and an occurrence that overlaps an earlier mark is skipped, so put
 * the active field first.
 */
export function findMarks(items: readonly TextContentItem[], highlights: readonly Highlight[]): Map<number, Mark[]> {
  let haystack = ''
  const positions: Position[] = []
  items.forEach((item, index) => {
    if (!('str' in item)) return
    for (let offset = 0; offset < item.str.length; offset++) {
      const char = item.str[offset]
      if (/\s/.test(char)) continue
      // Lowercasing can lengthen a character; every unit keeps the character's position.
      for (const unit of char.toLowerCase()) {
        haystack += unit
        positions.push({ item: index, offset })
      }
    }
  })

  const marks = new Map<number, Mark[]>()
  const taken = new Array<boolean>(haystack.length).fill(false)
  for (const highlight of highlights) {
    const needle = squashed(highlight.text)
    if (needle === '') continue
    for (let at = haystack.indexOf(needle); at !== -1; at = haystack.indexOf(needle, at + needle.length)) {
      const end = at + needle.length
      if (taken.slice(at, end).some(Boolean)) continue
      taken.fill(true, at, end)
      for (let i = at; i < end; i++) {
        const { item, offset } = positions[i]
        const itemMarks = marks.get(item) ?? []
        const last = itemMarks.at(-1)
        // Units of the same occurrence in one item extend one mark, spaces between them included.
        if (last && last.key === highlight.key && i > at && positions[i - 1].item === item) {
          last.end = offset + 1
        } else {
          itemMarks.push({ start: offset, end: offset + 1, key: highlight.key, label: highlight.label })
        }
        marks.set(item, itemMarks)
      }
    }
  }
  for (const itemMarks of marks.values()) itemMarks.sort((a, b) => a.start - b.start)
  return marks
}

const ENTITIES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (char) => ENTITIES[char])
}

export interface MarkClasses {
  mark: string
  active: string
}

/**
 * A text item's string as the HTML react-pdf's `customTextRenderer` returns, with its marks.
 * Document text and labels are escaped, so they are only ever shown as text (ADR-0013).
 */
export function renderTextItem(
  str: string,
  marks: readonly Mark[] | undefined,
  activeKey: string | null,
  classes: MarkClasses,
): string {
  if (!marks?.length) return escapeHtml(str)
  let html = ''
  let at = 0
  for (const mark of marks) {
    const active = mark.key === activeKey
    const className = active ? `${classes.mark} ${classes.active}` : classes.mark
    html += escapeHtml(str.slice(at, mark.start))
    html +=
      `<mark class="${escapeHtml(className)}" title="${escapeHtml(mark.label)}"` +
      `${active ? ' data-active=""' : ''}>${escapeHtml(str.slice(mark.start, mark.end))}</mark>`
    at = mark.end
  }
  return html + escapeHtml(str.slice(at))
}
