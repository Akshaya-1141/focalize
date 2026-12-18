import type { DashboardKpi } from '../../engine/types'
import { Sparkline } from './Sparkline'

function deltaLabel(item: DashboardKpi): string {
  if (item.delta === 0) return 'same as prior period'
  const sign = item.delta > 0 ? '+' : ''
  return `${sign}${item.delta}${item.unit} vs prior`
}

function deltaTone(item: DashboardKpi): string {
  if (item.delta === 0) return ''
  const upIsGood = item.id === 'cleared'
  const good = item.delta > 0 ? upIsGood : !upIsGood
  return good ? 'good' : 'bad'
}

export function KpiRow({
  items,
  onSelect,
}: {
  items: DashboardKpi[]
  onSelect: (id: string) => void
}) {
  return (
    <div className="dash-kpis">
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className={`dash-kpi ${item.id === 'needs_you' ? 'hero' : ''}`}
          onClick={() => onSelect(item.id)}
        >
          <span className="dash-kpi-label">{item.label}</span>
          <span className="dash-kpi-value">
            {item.value}
            {item.unit}
          </span>
          <span className={`dash-kpi-delta ${deltaTone(item)}`}>
            {deltaLabel(item)}
          </span>
          <Sparkline values={item.spark} />
        </button>
      ))}
    </div>
  )
}
