import { useState } from 'react'

export function SearchBar({
  query,
  dateFrom,
  dateTo,
  onQuery,
  onDateRange,
}: {
  query: string
  dateFrom: string
  dateTo: string
  onQuery: (q: string) => void
  onDateRange: (from: string, to: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [from, setFrom] = useState(dateFrom)
  const [to, setTo] = useState(dateTo)

  return (
    <div className="search-wrap">
      <input
        className="search-input"
        placeholder="Search mail"
        value={query}
        onChange={(e) => onQuery(e.target.value)}
        aria-label="Search mail"
      />
      {dateFrom || dateTo ? (
        <span className="date-chip">
          {dateFrom || '…'} – {dateTo || '…'}
        </span>
      ) : null}
      <button
        type="button"
        className="icon-btn search-cal"
        aria-label="Date range"
        onClick={() => setOpen((v) => !v)}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden>
          <path
            fill="currentColor"
            d="M7 2h2v2h6V2h2v2h3a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3V2zm12 8H5v10h14V10zM5 8h14V6H5v2z"
          />
        </svg>
      </button>
      {open ? (
        <div className="date-pop">
          <label>
            From
            <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label>
            To
            <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
          </label>
          <div className="date-pop-actions">
            <button
              type="button"
              onClick={() => {
                setFrom('')
                setTo('')
                onDateRange('', '')
                setOpen(false)
              }}
            >
              Clear
            </button>
            <button
              type="button"
              className="primary"
              onClick={() => {
                onDateRange(from, to)
                setOpen(false)
              }}
            >
              Apply
            </button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
