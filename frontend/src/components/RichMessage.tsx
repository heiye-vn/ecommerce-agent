import type { ReactNode } from "react"

import styles from "./RichMessage.module.css"

const INLINE_TOKEN_RE = /(`[^`\n]+`|\*\*[^*\n]+?\*\*)/g

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = []
  let lastIndex = 0
  let matchIndex = 0

  for (const match of text.matchAll(INLINE_TOKEN_RE)) {
    const start = match.index ?? 0
    if (start > lastIndex) {
      nodes.push(text.slice(lastIndex, start))
    }
    const token = match[0]
    if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code key={`${keyPrefix}-code-${matchIndex}`} className={styles.inlineCode}>
          {token.slice(1, -1)}
        </code>,
      )
    } else if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={`${keyPrefix}-bold-${matchIndex}`} className={styles.bold}>
          {token.slice(2, -2)}
        </strong>,
      )
    } else {
      nodes.push(token)
    }
    lastIndex = start + token.length
    matchIndex += 1
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex))
  }
  return nodes
}

const HEADING_RE = /^#{1,4}\s+(.+)$/
const UNORDERED_RE = /^(?:[-*•])\s+(.+)$/
const ORDERED_RE = /^\d+\.\s+(.+)$/

type RichMessageProps = {
  text: string
  className?: string
}

export default function RichMessage({ text, className }: RichMessageProps) {
  const lines = text.replace(/\r\n/g, "\n").split("\n")
  const blocks: ReactNode[] = []
  let i = 0
  let blockKey = 0

  while (i < lines.length) {
    const raw = lines[i]
    const trimmed = raw.trim()
    if (!trimmed) {
      i += 1
      continue
    }

    const headingMatch = HEADING_RE.exec(trimmed)
    if (headingMatch) {
      blocks.push(
        <div key={`b-${blockKey++}`} className={styles.heading}>
          {renderInline(headingMatch[1].trim(), `h-${blockKey}`)}
        </div>,
      )
      i += 1
      continue
    }

    if (UNORDERED_RE.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length) {
        const m = UNORDERED_RE.exec(lines[i].trim())
        if (!m) break
        items.push(m[1].trim())
        i += 1
      }
      blocks.push(
        <ul key={`b-${blockKey++}`} className={styles.list}>
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item, `ul-${blockKey}-${idx}`)}</li>
          ))}
        </ul>,
      )
      continue
    }

    if (ORDERED_RE.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length) {
        const m = ORDERED_RE.exec(lines[i].trim())
        if (!m) break
        items.push(m[1].trim())
        i += 1
      }
      blocks.push(
        <ol key={`b-${blockKey++}`} className={styles.list}>
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item, `ol-${blockKey}-${idx}`)}</li>
          ))}
        </ol>,
      )
      continue
    }

    const paragraphLines: string[] = []
    while (i < lines.length) {
      const lineTrimmed = lines[i].trim()
      if (
        !lineTrimmed
        || HEADING_RE.test(lineTrimmed)
        || UNORDERED_RE.test(lineTrimmed)
        || ORDERED_RE.test(lineTrimmed)
      ) {
        break
      }
      paragraphLines.push(lines[i].trim())
      i += 1
    }
    blocks.push(
      <p key={`b-${blockKey++}`} className={styles.paragraph}>
        {paragraphLines.map((line, idx) => (
          <span key={idx}>
            {idx > 0 && <br />}
            {renderInline(line, `p-${blockKey}-${idx}`)}
          </span>
        ))}
      </p>,
    )
  }

  return <div className={className ? `${styles.root} ${className}` : styles.root}>{blocks}</div>
}
