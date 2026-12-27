import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, setToken } from '../api'
import { useAuth } from '../App.jsx'

export default function Login() {
  const [mode, setMode] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState('patient')
  const [inviteCode, setInviteCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { setUser } = useAuth()
  const navigate = useNavigate()

  async function submit(e) {
    e.preventDefault()
    setError(''); setBusy(true)
    try {
      const body = mode === 'register' ? { email, password, role, invite_code: inviteCode } : { email, password }
      const r = await api(`/auth/${mode}`, { method: 'POST', body })
      setToken(r.token)
      setUser({ email: r.email, role: r.role || 'patient', has_profile: r.has_profile })
      if (r.role === 'clinician' || r.role === 'admin') navigate('/clinician')
      else navigate(r.has_profile ? '/' : '/profile')
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <main className="container narrow">
      <div className="card hero">
        <h1>AI healthcare assistance</h1>
        <p>Describe your symptoms, answer a few smart follow-up questions, upload lab reports, and get possible causes,
          risk level, medicine information for your doctor, a 7-day diet plan and medicine price comparison.</p>
      </div>
      <form className="card" onSubmit={submit}>
        <h2>{mode === 'login' ? 'Log in' : 'Create your account'}</h2>
        <label htmlFor="email">Email</label>
        <input id="email" type="email" value={email} onChange={e => setEmail(e.target.value)} required autoComplete="email" />
        <label htmlFor="pw">Password</label>
        <input id="pw" type="password" value={password} onChange={e => setPassword(e.target.value)} required minLength={mode === 'register' ? 8 : 1}
          autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
        {mode === 'register' && (
          <>
            <p className="hint">At least 8 characters.</p>
            <label htmlFor="role">Account role</label>
            <select id="role" value={role} onChange={e => setRole(e.target.value)}>
              <option value="patient">Patient</option>
              <option value="clinician">Clinician (Reviewer)</option>
            </select>
            {role === 'clinician' && (
              <>
                <label htmlFor="invite">Clinician Invite Code</label>
                <input id="invite" value={inviteCode} onChange={e => setInviteCode(e.target.value)} required placeholder="Enter clinician verification code" />
              </>
            )}
          </>
        )}
        {error && <p className="error">{error}</p>}
        <div className="row" style={{ marginTop: '1rem' }}>
          <button className="btn" disabled={busy}>{busy ? 'Please wait…' : mode === 'login' ? 'Log in' : 'Create account'}</button>
          <button type="button" className="btn ghost" onClick={() => { setMode(mode === 'login' ? 'register' : 'login'); setError('') }}>
            {mode === 'login' ? 'New here? Create an account' : 'Have an account? Log in'}
          </button>
        </div>
      </form>
    </main>
  )
}
