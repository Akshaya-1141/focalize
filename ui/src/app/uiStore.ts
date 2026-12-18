import { useCallback, useReducer } from 'react'
import type { Folder, SortValue } from '../engine/types'

export type UiState = {
  folder: Folder
  sidebarOpen: boolean
  query: string
  dateFrom: string
  dateTo: string
  sort: SortValue
  selectedId: string | null
}

type Action =
  | { type: 'folder'; folder: Folder }
  | { type: 'sidebar' }
  | { type: 'query'; query: string }
  | { type: 'dates'; dateFrom: string; dateTo: string }
  | { type: 'sort'; sort: SortValue }
  | { type: 'select'; id: string | null }

const initial: UiState = {
  folder: 'dashboard',
  sidebarOpen: true,
  query: '',
  dateFrom: '',
  dateTo: '',
  sort: 'newest',
  selectedId: null,
}

function reducer(state: UiState, action: Action): UiState {
  switch (action.type) {
    case 'folder':
      if (state.folder === action.folder) return state
      return { ...state, folder: action.folder, selectedId: null }
    case 'sidebar':
      return { ...state, sidebarOpen: !state.sidebarOpen }
    case 'query':
      return { ...state, query: action.query }
    case 'dates':
      return { ...state, dateFrom: action.dateFrom, dateTo: action.dateTo }
    case 'sort':
      return { ...state, sort: action.sort }
    case 'select':
      return { ...state, selectedId: action.id }
    default:
      return state
  }
}

export function useUiStore() {
  const [state, dispatch] = useReducer(reducer, initial)
  return {
    state,
    setFolder: useCallback((folder: Folder) => dispatch({ type: 'folder', folder }), []),
    toggleSidebar: useCallback(() => dispatch({ type: 'sidebar' }), []),
    setQuery: useCallback((query: string) => dispatch({ type: 'query', query }), []),
    setDates: useCallback(
      (dateFrom: string, dateTo: string) => dispatch({ type: 'dates', dateFrom, dateTo }),
      [],
    ),
    setSort: useCallback((sort: SortValue) => dispatch({ type: 'sort', sort }), []),
    select: useCallback((id: string | null) => dispatch({ type: 'select', id }), []),
  }
}
