import type { SortValue } from '../../engine/types'

export function SortDropdown({
  value,
  onChange,
}: {
  value: SortValue
  onChange: (v: SortValue) => void
}) {
  return (
    <label className="sort">
      Sort:
      <select value={value} onChange={(e) => onChange(e.target.value as SortValue)}>
        <option value="newest">Newest</option>
        <option value="oldest">Oldest</option>
        <option value="criticality">Criticality</option>
      </select>
    </label>
  )
}
