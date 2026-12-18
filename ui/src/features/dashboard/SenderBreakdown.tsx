import type { DashboardSender } from '../../engine/types'

export function SenderBreakdown({
  senders,
  onOpen,
}: {
  senders: DashboardSender[]
  onOpen: (sender: string) => void
}) {
  if (senders.length === 0) {
    return (
      <div className="dash-panel">
        <h2>Senders</h2>
        <p className="empty">No messages</p>
      </div>
    )
  }
  const max = Math.max(1, ...senders.map((row) => row.count))
  return (
    <div className="dash-panel">
      <h2>Senders</h2>
      <ul className="sender-bars">
        {senders.map((row) => (
          <li key={row.sender}>
            <button type="button" className="dash-link" onClick={() => onOpen(row.sender)}>
              <span className="sender-meta">
                <strong>{row.sender}</strong>
                <em>{row.count}</em>
              </span>
              <span className="bar-track">
                <span className="bar-fill" style={{ width: `${(row.count / max) * 100}%` }} />
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
