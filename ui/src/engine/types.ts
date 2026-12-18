export type Folder = 'dashboard' | 'inbox' | 'priority' | 'completed' | 'favorites'
export type SortValue = 'newest' | 'oldest' | 'criticality'

export type EmailHeading = {
  id: string
  sender: string
  subject: string
  date: string
  urgency: 1 | 2 | 3 | 4 | 5
  deadline: string | null
  completed: boolean
  favorite: boolean
  pinned: boolean
  category: string
  priority_reason: string
}

export type AttachmentInfo = {
  filename: string
  type: string
  size: number
  summary: string
  error: string
  index: number
  downloadable: boolean
  needs_password: boolean
}

export type EmailDetailModel = EmailHeading & {
  summary: string
  engine_backend?: string
  ai_pending?: boolean
  contact_email: string
  contact_phone: string
  attachments: AttachmentInfo[]
}

export type DashboardKpi = {
  id: string
  label: string
  value: number
  previous: number
  delta: number
  unit: string
  spark: number[]
}

export type DashboardDay = {
  day: string
  label: string
  priority: number
  promo: number
  other: number
  total: number
}

export type DashboardAttention = {
  id: string
  sender: string
  subject: string
  urgency: number
  deadline: string | null
}

export type DashboardDeadline = {
  id: string
  sender: string
  subject: string
  deadline: string
}

export type DashboardSender = {
  sender: string
  count: number
  share: number
}

export type DashboardModel = {
  period: 'daily' | 'weekly' | 'monthly'
  tz: string
  range: { from: string; to: string }
  range_label: string
  headline: string
  total: number
  priority: number
  promo: number
  completed: number
  kpis: DashboardKpi[]
  by_day: DashboardDay[]
  peak: number
  attention: DashboardAttention[]
  deadlines: DashboardDeadline[]
  top_senders: DashboardSender[]
  summary: string
}

export type SyncStatus = {
  status: string
  phase: string
  current: number
  total: number
  detail: string
  fetched: number
  added: number
  skipped: number
  inbox_total: number
  error: string
}

export type MailboxStatus = {
  connected: boolean
  username: string
  preset: string
  host: string
  port: number
  has_stored_secret: boolean
  needs_password: boolean
  presets: Record<string, { host: string; port: number }>
  sync: SyncStatus
}
