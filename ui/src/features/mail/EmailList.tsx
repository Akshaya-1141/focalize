import type { EmailHeading, Folder, SortValue } from '../../engine/types'
import { EmailRow } from './EmailRow'
import { SortDropdown } from './SortDropdown'

export function EmailList({
  items,
  sort,
  folder,
  loading,
  error,
  onSort,
  onOpen,
}: {
  items: EmailHeading[]
  sort: SortValue
  folder: Folder
  loading: boolean
  error: string
  onSort: (s: SortValue) => void
  onOpen: (id: string) => void
}) {
  const emptyLabel =
    folder === 'priority'
      ? 'No messages'
      : folder === 'completed'
        ? 'No messages'
        : folder === 'favorites'
          ? 'No messages'
          : 'No messages'

  return (
    <section className="list-pane">
      <div className="list-toolbar">
        <SortDropdown value={sort} onChange={onSort} />
        {loading ? <span className="list-status">Updating</span> : null}
      </div>
      {error ? <p className="empty">{error}</p> : null}
      {loading && items.length === 0 && !error ? (
        <p className="empty">Loading mail…</p>
      ) : items.length === 0 && !error ? (
        <p className="empty">{emptyLabel}</p>
      ) : (
        <div className="rows">
          {items.map((item) => (
            <EmailRow key={item.id} heading={item} onClick={() => onOpen(item.id)} />
          ))}
        </div>
      )}
    </section>
  )
}
