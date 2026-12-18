import type { EmailHeading } from '../../engine/types'
import { CriticalityBox } from './CriticalityBox'

function formatShort(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

export function EmailRow({
  heading,
  onClick,
}: {
  heading: EmailHeading
  onClick: () => void
}) {
  const sender = heading.sender.replace(/<[^>]+>/g, '').trim() || heading.sender
  return (
    <button type="button" className="row" onClick={onClick}>
      <CriticalityBox level={heading.urgency} />
      <span className="sender">{sender}</span>
      <span className="subject">{heading.subject}</span>
      <span className="date">{formatShort(heading.date)}</span>
    </button>
  )
}
