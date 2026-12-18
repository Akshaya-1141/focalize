import type { DashboardDay } from '../../engine/types'

export function VolumeMix({ days, peak }: { days: DashboardDay[]; peak: number }) {
  if (!days.some((d) => d.total > 0)) return null
  const scale = Math.max(peak, 1)
  return (
    <section className="dash-mix">
      <div className="dash-mix-legend">
        <span>
          <i className="swatch sw-priority" /> Priority
        </span>
        <span>
          <i className="swatch sw-other" /> Other
        </span>
        <span>
          <i className="swatch sw-promo" /> Promo
        </span>
      </div>
      <div className={`mix-bars ${days.length > 10 ? 'dense' : ''}`}>
        {days.map((day) => (
          <div key={day.day} className="mix-col" title={`${day.label}: ${day.total}`}>
            <div className="mix-stack" style={{ height: `${Math.max(8, (day.total / scale) * 120)}px` }}>
              {day.priority ? (
                <span className="sw-priority" style={{ flex: day.priority }} />
              ) : null}
              {day.other ? <span className="sw-other" style={{ flex: day.other }} /> : null}
              {day.promo ? <span className="sw-promo" style={{ flex: day.promo }} /> : null}
            </div>
            <em>{day.label.split(' ')[0]}</em>
          </div>
        ))}
      </div>
    </section>
  )
}
