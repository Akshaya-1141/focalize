import { useState } from 'react'
import { signin, signup, type AuthStatus } from '../../engine/client'

export function AuthScreen({
  status,
  onDone,
}: {
  status: AuthStatus | null
  onDone: () => void
}) {
  const [mode, setMode] = useState<'signin' | 'signup'>(status?.has_account ? 'signin' : 'signup')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  return (
    <div className="auth-page">
      <form
        className="login-card"
        onSubmit={async (e) => {
          e.preventDefault()
          setError('')
          if (mode === 'signup' && password !== confirm) {
            setError('Passwords do not match')
            return
          }
          setBusy(mode === 'signup' ? 'Creating account' : 'Signing in')
          try {
            if (mode === 'signup') await signup(username, password)
            else await signin(username, password)
            onDone()
          } catch (err) {
            setError(err instanceof Error ? err.message : 'Could not continue')
          } finally {
            setBusy('')
          }
        }}
      >
        <h2>{mode === 'signup' ? 'Sign up' : 'Sign in'}</h2>
        <p className="login-hint">
          Account stays on this PC. Not Google. Connect Gmail after you sign in.
        </p>
        <div className="auth-tabs">
          <button
            type="button"
            className={mode === 'signin' ? 'tab on' : 'tab'}
            onClick={() => {
              setMode('signin')
              setError('')
            }}
          >
            Sign in
          </button>
          <button
            type="button"
            className={mode === 'signup' ? 'tab on' : 'tab'}
            onClick={() => {
              setMode('signup')
              setError('')
            }}
          >
            Sign up
          </button>
        </div>
        <label>
          Username
          <input
            autoComplete="username"
            required
            minLength={3}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {mode === 'signup' ? (
          <label>
            Confirm password
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />
          </label>
        ) : null}
        {error ? <p className="login-error">{error}</p> : null}
        <button type="submit" className="primary" disabled={!!busy}>
          {busy || (mode === 'signup' ? 'Create account' : 'Sign in')}
        </button>
      </form>
    </div>
  )
}
