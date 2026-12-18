import type { Folder } from '../../engine/types'

export const FOLDERS: { id: Folder; label: string }[] = [
  { id: 'dashboard', label: 'Dashboard' },
  { id: 'priority', label: 'Priority' },
  { id: 'favorites', label: 'Favourite' },
  { id: 'inbox', label: 'All mail' },
  { id: 'completed', label: 'Completed' },
]
