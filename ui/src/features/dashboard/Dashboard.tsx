import { useEffect, useState } from 'react'
import { getDashboard } from '../../engine/client'
import type { DashboardModel, Folder } from '../../engine/types'
import { AttentionList } from './AttentionList'
import { KpiRow } from './KpiRow'
import { SenderBreakdown } from './SenderBreakdown'
import { VolumeMix } from './VolumeMix'

const PERIODS = [
  { id: 'daily', label: 'Today' },
  { id: 'weekly', label: '7 days' },
  { id: 'monthly', label: '30 days' },
] as const

export function Dashboard({
  refreshKey = 0,
  onOpenMail,
  onFilterMail,
}: {
  refreshKey?: number
  onOpenMail: (id: string, folder: Folder) => void
  onFilterMail: (folder: Folder, from: string, to: string, query: string) => void
}) {
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('weekly')
  const [data, setData] = useState<DashboardModel | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    setError('')
    getDashboard(period)
      .then((row) => {
        if (alive) setData(row)
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : 'Could not load')
      })
    return () => {
      alive = false
    }
  }, [period, refreshKey])

  const from = data?.range.from || ''
  const to = data?.range.to || ''

  return (
    <section className="dash">
      <header className="dash-head">
        <div>
          <h1>{data?.range_label || 'Inbox'}</h1>
          {data?.headline ? <p>{data.headline}</p> : null}
        </div>
        <div className="dash-periods">
          {PERIODS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={period === item.id ? 'chip on' : 'chip'}
              onClick={() => setPeriod(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </header>
      {error ? <p className="empty">{error}</p> : null}
      {!data && !error ? <p className="empty">Loading</p> : null}
      {data && data.total === 0 ? <p className="empty">No messages</p> : null}
      {data ? (
        <>
          <KpiRow
            items={data.kpis}
            onSelect={(id) => {
              if (id === 'needs_you' || id === 'priority') onFilterMail('priority', from, to, '')
              else if (id === 'cleared') onFilterMail('completed', from, to, '')
              else onFilterMail('inbox', from, to, '')
            }}
          />
          <VolumeMix days={data.by_day} peak={data.peak} />
          <div className={data.deadlines.length ? 'dash-split' : 'dash-one'}>
            <AttentionList
              deadlines={data.deadlines}
              onOpen={(id) => onOpenMail(id, 'priority')}
            />
            <SenderBreakdown
              senders={data.top_senders}
              onOpen={(sender) => onFilterMail('inbox', from, to, sender)}
            />
          </div>
        </>
      ) : null}
    </section>
  )
}
