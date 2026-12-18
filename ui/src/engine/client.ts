import type {
  DashboardModel,
  EmailDetailModel,
  EmailHeading,
  Folder,
  MailboxStatus,
  SortValue,
} from './types'

async function parse<T>(res: Response): Promise<T> {
  const raw = await res.text()
  if (!res.ok) {
    try {
      const body = JSON.parse(raw) as { detail?: string }
      throw new Error(body.detail || raw || res.statusText)
    } catch (err) {
      if (err instanceof SyntaxError) {
        throw new Error(raw.trim().slice(0, 240) || res.statusText)
      }
      throw err
    }
  }
  if (res.status === 204 || !raw) return {} as T
  return JSON.parse(raw) as T
}

function api(input: string, init?: RequestInit): Promise<Response> {
  return fetch(input, { credentials: 'include', ...init })
}

export type AuthStatus = {
  authenticated: boolean
  username: string
  has_account: boolean
}

export async function getAuth(): Promise<AuthStatus> {
  return parse(await api('/api/auth/status'))
}

export async function signup(username: string, password: string): Promise<AuthStatus> {
  return parse(
    await api('/api/auth/signup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    }),
  )
}

export async function signin(username: string, password: string): Promise<AuthStatus> {
  return parse(
    await api('/api/auth/signin', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    }),
  )
}

export async function signout(): Promise<void> {
  await parse(await api('/api/auth/signout', { method: 'POST' }))
}

export async function listMessages(
  folder: Folder,
  sort: SortValue,
  q: string,
  dateFrom: string,
  dateTo: string,
): Promise<EmailHeading[]> {
  const params = new URLSearchParams({ folder, sort, q })
  if (dateFrom) params.set('date_from', dateFrom)
  if (dateTo) params.set('date_to', dateTo)
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone
  if (tz) params.set('tz', tz)
  const data = await parse<{ messages: EmailHeading[] }>(
    await api(`/api/messages?${params}`),
  )
  return data.messages
}

export async function getMessage(id: string): Promise<EmailDetailModel> {
  const params = new URLSearchParams({ id })
  return parse<EmailDetailModel>(await api(`/api/message?${params}`))
}

export async function markCompleted(id: string): Promise<EmailDetailModel> {
  return parse<EmailDetailModel>(
    await api('/api/complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    }),
  )
}

export async function toggleFavorite(id: string): Promise<EmailDetailModel> {
  return parse<EmailDetailModel>(
    await api('/api/favorite', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    }),
  )
}

export async function getMailbox(): Promise<MailboxStatus> {
  return parse(await api('/api/mailbox'))
}

export async function resumeMailbox(): Promise<MailboxStatus> {
  return parse(await api('/api/mailbox/resume', { method: 'POST' }))
}

export async function connectMailbox(body: {
  username: string
  password: string
  preset: string
  backfill: number
}): Promise<MailboxStatus> {
  return parse(
    await api('/api/mailbox/connect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  )
}

export async function disconnectMailbox(): Promise<MailboxStatus> {
  return parse(await api('/api/mailbox/disconnect', { method: 'POST' }))
}

export async function dismissMailboxError(): Promise<MailboxStatus> {
  return parse(await api('/api/mailbox/dismiss-error', { method: 'POST' }))
}

export async function getDashboard(
  period: 'daily' | 'weekly' | 'monthly',
): Promise<DashboardModel> {
  const params = new URLSearchParams({ period })
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone
  if (tz) params.set('tz', tz)
  return parse(await api(`/api/dashboard?${params}`))
}

export function attachmentUrl(id: string, index: number): string {
  return `/api/attachment?id=${encodeURIComponent(id)}&n=${index}`
}

export async function unlockPdf(
  id: string,
  index: number,
  password: string,
): Promise<EmailDetailModel> {
  return parse<EmailDetailModel>(
    await api('/api/attachment/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, n: index, password }),
    }),
  )
}
