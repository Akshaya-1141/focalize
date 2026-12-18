import { useState } from 'react'
import { connectMailbox } from '../../engine/client'
import type { MailboxStatus } from '../../engine/types'

const PRESETS = ['Gmail', 'Outlook', 'Yahoo'] as const

export function MailLogin({
  status,
  onClose,
  onDone,
}: {
  status: MailboxStatus | null
  onClose: () => void
  onDone: () => void
}) {
  const [preset, setPreset] = useState(status?.preset || 'Gmail')
  const [username, setUsername] = useState(status?.username || '')
  const [password, setPassword] = useState('')
  const [backfill, setBackfill] = useState(200)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState(status?.sync?.error || '')

  return (
    <div className="login-mask" onClick={onClose}>
      <form
        className="login-card"
        onClick={(e) => e.stopPropagation()}
        onSubmit={async (e) => {
          e.preventDefault()
          setError('')
          setBusy('Verifying & connecting…')
          try {
            await connectMailbox({
              username,
              password,
              preset,
              backfill,
            })
            setPassword('')
            onDone()
          } catch (err) {
            setError(err instanceof Error ? err.message : 'Could not connect')
          } finally {
            setBusy('')
          }
        }}
      >
        <h2>Connect mailbox</h2>
        <label>
          Provider
          <select value={preset} onChange={(e) => setPreset(e.target.value)}>
            {PRESETS.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Email
          <input
            type="email"
            autoComplete="username"
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="you@gmail.com"
          />
        </label>
        <label>
          App password
          <input
            type="password"
            autoComplete="off"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="16-character app password"
          />
          {preset === 'Gmail' ? (
            <span className="login-hint">
              Use a 16-char Google App Password (Security → 2-Step Verification → App passwords).
            </span>
          ) : null}
        </label>
        <label>
          Fetch
          <select value={backfill} onChange={(e) => setBackfill(Number(e.target.value))}>
            <option value={200}>200 newest</option>
            <option value={500}>500 newest</option>
            <option value={0}>All inbox</option>
          </select>
        </label>
        {error ? <p className="login-error">{error}</p> : null}
        <button type="submit" className="primary" disabled={!!busy}>
          {busy || 'Connect mailbox'}
        </button>
      </form>
    </div>
  )
}
