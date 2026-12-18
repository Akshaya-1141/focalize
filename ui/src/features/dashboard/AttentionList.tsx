import type { DashboardDeadline } from '../../engine/types'

export function AttentionList({
  deadlines,
  onOpen,
}: {
  deadlines: DashboardDeadline[]
  onOpen: (id: string) => void
}) {
  if (deadlines.length === 0) return null
  return (
    <div className="dash-panel">
      <h2>Deadlines</h2>
      <ul>
        {deadlines.map((row) => (
          <li key={row.id}>
            <button type="button" className="dash-link" onClick={() => onOpen(row.id)}>
              <strong>{row.deadline}</strong>
              <span>{row.subject}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
