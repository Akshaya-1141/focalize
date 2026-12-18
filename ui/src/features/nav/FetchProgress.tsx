import type { SyncStatus } from '../../engine/types'

export function FetchProgress({
  sync,
  onRetry,
  onDismiss,
}: {
  sync: SyncStatus | undefined
  onRetry?: () => void
  onDismiss?: () => void
}) {
  if (!sync) return null
  if (sync.status === 'error' && sync.error) {
    return (
      <div className="fetch-bar error" role="alert">
        <span className="fetch-label">{sync.error}</span>
        <div className="fetch-actions">
          {onRetry ? (
            <button type="button" className="fetch-btn" onClick={onRetry}>
              Retry
            </button>
          ) : null}
          {onDismiss ? (
            <button
              type="button"
              className="fetch-dismiss"
              onClick={onDismiss}
              aria-label="Dismiss error"
            >
              ×
            </button>
          ) : null}
        </div>
      </div>
    )
  }
  if (sync.status !== 'running') return null
  const total = Math.max(sync.total, 1)
  const pct = sync.total ? Math.min(100, Math.round((sync.current / total) * 100)) : 8
  return (
    <div className="fetch-bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
      <span className="fetch-fill" style={{ width: `${pct}%` }} />
      <span className="fetch-label">{sync.detail || 'Updating mailbox'}</span>
    </div>
  )
}
