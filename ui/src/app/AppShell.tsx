import { useEffect, useRef, useState } from 'react'
import { useUiStore } from './uiStore'
import { Sidebar } from '../features/nav/Sidebar'
import { SearchBar } from '../features/search/SearchBar'
import { EmailList } from '../features/mail/EmailList'
import { EmailDetail } from '../features/mail/EmailDetail'
import { Dashboard } from '../features/dashboard/Dashboard'
import { MailLogin } from '../features/nav/MailLogin'
import { AuthScreen } from '../features/nav/AuthScreen'
import { FetchProgress } from '../features/nav/FetchProgress'
import {
  disconnectMailbox,
  dismissMailboxError,
  getAuth,
  getMailbox,
  getMessage,
  listMessages,
  markCompleted,
  resumeMailbox,
  signout,
  toggleFavorite,
  type AuthStatus,
} from '../engine/client'
import type { EmailDetailModel, EmailHeading, MailboxStatus } from '../engine/types'

export function AppShell() {
  const store = useUiStore()
  const { state } = store
  const [items, setItems] = useState<EmailHeading[]>([])
  const [detail, setDetail] = useState<EmailDetailModel | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [loading, setLoading] = useState(false)
  const [listError, setListError] = useState('')
  const [tick, setTick] = useState(0)
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [mailbox, setMailbox] = useState<MailboxStatus | null>(null)
  const [mailboxOpen, setMailboxOpen] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement | null>(null)
  const resumedFor = useRef('')

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const folder = params.get('folder')
    if (
      folder === 'priority' ||
      folder === 'completed' ||
      folder === 'favorites' ||
      folder === 'inbox' ||
      folder === 'dashboard'
    ) {
      store.setFolder(folder)
    }
  }, [store.setFolder])

  useEffect(() => {
    getAuth()
      .then(setAuth)
      .catch(() => setAuth({ authenticated: false, username: '', has_account: false }))
  }, [tick])

  useEffect(() => {
    if (!auth?.authenticated) {
      setMailbox(null)
      setItems([])
      setDetail(null)
      setDetailError('')
      resumedFor.current = ''
      return
    }
    const currentUser = auth.username || ''
    if (resumedFor.current === currentUser) return
    resumedFor.current = currentUser
    setItems([])
    setDetail(null)
    setDetailError('')
    store.select(null)
    resumeMailbox()
      .then((row) => {
        setMailbox(row)
        setTick((n) => n + 1)
      })
      .catch(() => {
        getMailbox().then(setMailbox)
      })
  }, [auth?.authenticated, auth?.username])

  useEffect(() => {
    if (!auth?.authenticated) return
    if (mailbox?.sync?.status !== 'running') return
    const id = window.setInterval(() => {
      getMailbox().then((row) => {
        setMailbox(row)
        setTick((n) => n + 1)
      })
    }, 1500)
    return () => window.clearInterval(id)
  }, [auth?.authenticated, mailbox?.sync?.status])

  useEffect(() => {
    if (!auth?.authenticated || !mailbox?.connected || mailbox?.sync?.status !== 'error') {
      return
    }
    const onOnline = () => {
      resumeMailbox()
        .then((row) => {
          setMailbox(row)
          setTick((n) => n + 1)
        })
        .catch(() => {})
    }
    window.addEventListener('online', onOnline)
    return () => window.removeEventListener('online', onOnline)
  }, [auth?.authenticated, mailbox?.connected, mailbox?.sync?.status])

  useEffect(() => {
    if (!menuOpen) return
    const onDoc = (ev: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(ev.target as Node)) {
        setMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', onDoc)
    return () => document.removeEventListener('mousedown', onDoc)
  }, [menuOpen])

  useEffect(() => {
    if (!auth?.authenticated || state.folder === 'dashboard') {
      setLoading(false)
      return
    }
    let alive = true
    setLoading(true)
    setListError('')
    listMessages(state.folder, state.sort, state.query, state.dateFrom, state.dateTo)
      .then((rows) => {
        if (!alive) return
        setItems(Array.isArray(rows) ? rows : [])
      })
      .catch((err) => {
        if (!alive) return
        setItems([])
        setListError(err instanceof Error ? err.message : 'Could not load mail')
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [auth?.authenticated, auth?.username, mailbox?.username, state.folder, state.sort, state.query, state.dateFrom, state.dateTo, tick])

  useEffect(() => {
    if (!auth?.authenticated || !state.selectedId || !detail?.ai_pending) return
    const id = window.setInterval(() => {
      getMessage(state.selectedId!)
        .then((row) => {
          setDetail(row)
        })
        .catch(() => {})
    }, 2500)
    return () => window.clearInterval(id)
  }, [auth?.authenticated, state.selectedId, detail?.ai_pending])

  useEffect(() => {
    if (!auth?.authenticated || !state.selectedId) {
      setDetail(null)
      setDetailLoading(false)
      setDetailError('')
      return
    }
    let alive = true
    setDetailLoading(true)
    setDetailError('')
    getMessage(state.selectedId)
      .then((row) => {
        if (alive) setDetail(row)
      })
      .catch((err) => {
        if (!alive) return
        setDetail(null)
        setDetailError(err instanceof Error ? err.message : 'Could not load message')
      })
      .finally(() => {
        if (alive) setDetailLoading(false)
      })
    return () => {
      alive = false
    }
  }, [auth?.authenticated, state.selectedId])

  useEffect(() => {
    if (!auth?.authenticated || !state.selectedId || !detail?.ai_pending) return
    let alive = true
    const id = window.setInterval(() => {
      getMessage(state.selectedId!)
        .then((row) => {
          if (alive) {
            setDetail(row)
            if (!row.ai_pending) setTick((n) => n + 1)
          }
        })
        .catch(() => {})
    }, 2500)
    return () => {
      alive = false
      window.clearInterval(id)
    }
  }, [auth?.authenticated, state.selectedId, detail?.ai_pending])

  if (!auth) {
    return <p className="empty">Loading</p>
  }

  if (!auth.authenticated) {
    return <AuthScreen status={auth} onDone={() => setTick((n) => n + 1)} />
  }

  const connected = Boolean(mailbox?.connected)
  const mailboxName = mailbox?.username || ''

  return (
    <div className="shell">
      <header className="topbar">
        <button
          type="button"
          className="icon-btn"
          onClick={store.toggleSidebar}
          aria-label={state.sidebarOpen ? 'Hide sidebar' : 'Show sidebar'}
          aria-expanded={state.sidebarOpen}
        >
          ☰
        </button>
        <div className="brand">Focalize</div>
        <SearchBar
          query={state.query}
          dateFrom={state.dateFrom}
          dateTo={state.dateTo}
          onQuery={store.setQuery}
          onDateRange={store.setDates}
        />
        <div className="account-wrap" ref={menuRef}>
          <button
            type="button"
            className="account-btn"
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((v) => !v)}
          >
            {mailboxName || 'Mailbox'}
          </button>
          {menuOpen ? (
            <div className="account-menu" role="menu">
              <p className="account-mail">{mailboxName || 'No mailbox connected'}</p>
              {connected ? null : (
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false)
                    setMailboxOpen(true)
                  }}
                >
                  Connect
                </button>
              )}
              {connected ? (
                <button
                  type="button"
                  role="menuitem"
                  onClick={async () => {
                    setMenuOpen(false)
                    setItems([])
                    setDetail(null)
                    setDetailError('')
                    store.select(null)
                    await disconnectMailbox()
                    const row = await getMailbox()
                    setMailbox(row)
                    setTick((n) => n + 1)
                  }}
                >
                  Disconnect
                  <span className="account-hint">Stop IMAP, keep Focalize account</span>
                </button>
              ) : null}
              <button
                type="button"
                role="menuitem"
                onClick={async () => {
                  setMenuOpen(false)
                  setItems([])
                  setDetail(null)
                  setDetailError('')
                  store.select(null)
                  setMailbox(null)
                  await signout()
                  setTick((n) => n + 1)
                }}
              >
                Sign out
                <span className="account-hint">Leave the Focalize account</span>
              </button>
            </div>
          ) : null}
        </div>
      </header>
      <FetchProgress
        sync={mailbox?.sync}
        onRetry={() => {
          resumeMailbox()
            .then((row) => {
              setMailbox(row)
              setTick((n) => n + 1)
            })
            .catch(() => {})
        }}
        onDismiss={() => {
          dismissMailboxError().then(setMailbox).catch(() => {})
        }}
      />
      {mailboxOpen ? (
        <MailLogin
          status={mailbox}
          onClose={() => setMailboxOpen(false)}
          onDone={() => {
            setMailboxOpen(false)
            setItems([])
            setDetail(null)
            setDetailError('')
            store.select(null)
            getMailbox().then(setMailbox)
            setTick((n) => n + 1)
          }}
        />
      ) : null}
      <div className="body">
        <Sidebar open={state.sidebarOpen} folder={state.folder} onSelect={store.setFolder} />
        <main className="main">
          {state.folder === 'dashboard' ? (
            <Dashboard
              refreshKey={tick}
              onOpenMail={(id, folder) => {
                store.setFolder(folder)
                store.select(id)
              }}
              onFilterMail={(folder, from, to, query) => {
                store.setDates(from, to)
                store.setQuery(query)
                store.setFolder(folder)
              }}
            />
          ) : state.selectedId && detailLoading && !detail ? (
            <div className="detail">
              <button type="button" className="back" onClick={() => store.select(null)}>
                ‹ Back
              </button>
              <p className="empty">Loading email…</p>
            </div>
          ) : state.selectedId && detailError && !detail ? (
            <div className="detail">
              <button type="button" className="back" onClick={() => store.select(null)}>
                ‹ Back
              </button>
              <p className="empty">{detailError}</p>
            </div>
          ) : detail ? (
            <EmailDetail
              email={detail}
              onBack={() => store.select(null)}
              onComplete={async () => {
                await markCompleted(detail.id)
                store.setFolder('completed')
                store.select(detail.id)
                setTick((n) => n + 1)
              }}
              onFavorite={async () => {
                const next = await toggleFavorite(detail.id)
                setDetail(next)
                setTick((n) => n + 1)
              }}
              onUnlocked={(next) => {
                setDetail(next)
                setTick((n) => n + 1)
              }}
            />
          ) : (
            <EmailList
              items={items}
              sort={state.sort}
              folder={state.folder}
              loading={loading}
              error={listError}
              onSort={store.setSort}
              onOpen={store.select}
            />
          )}
        </main>
      </div>
    </div>
  )
}
