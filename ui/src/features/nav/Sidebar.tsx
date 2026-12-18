import type { Folder } from '../../engine/types'
import { FOLDERS } from './folders'

export function Sidebar({
  open,
  folder,
  onSelect,
}: {
  open: boolean
  folder: Folder
  onSelect: (folder: Folder) => void
}) {
  if (!open) return null
  return (
    <nav className="sidebar" aria-label="Folders">
      {FOLDERS.map((item) => (
        <button
          key={item.id}
          type="button"
          className={`nav-item ${folder === item.id ? 'active' : ''}`}
          onClick={() => onSelect(item.id)}
        >
          {item.label}
        </button>
      ))}
    </nav>
  )
}
