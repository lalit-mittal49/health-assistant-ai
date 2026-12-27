import { useEffect, useState } from 'react'
import { api } from '../api'
import { flagClass } from '../components/ResultView.jsx'

export default function ClinicianPortal() {
  const [queue, setQueue] = useState(null)
  const [selected, setSelected] = useState(null)
  const [decision, setDecision] = useState('approved')
  const [verifiedDiagnosis, setVerifiedDiagnosis] = useState('')
  const [clinicalNotes, setClinicalNotes] = useState('')
  const [medAdjust, setMedAdjust] = useState('')
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState('')
  const [error, setError] = useState('')

  function loadQueue() {
    api('/clinician/cases').then(setQueue).catch(e => setError(e.message))
  }

  useEffect(() => { loadQueue() }, [])

  async function openCase(id) {
    setError(''); setSaved('')
    try {
      const data = await api(`/clinician/cases/${id}`)
      setSelected(data)
      if (data.clinician_review) {
        setDecision(data.clinician_review.decision)
        setVerifiedDiagnosis(data.clinician_review.verified_diagnosis || '')
        setClinicalNotes(data.clinician_review.clinical_notes || '')
        setMedAdjust(data.clinician_review.medication_adjustments || '')
      } else {
        setDecision('approved')
        setVerifiedDiagnosis(data.result?.analysis?.conditions?.[0]?.name || '')
        setClinicalNotes('')
        setMedAdjust('')
      }
    } catch (e) { setError(e.message) }
  }

  async function submitReview(e) {
    e.preventDefault()
    if (!selected) return
    setBusy(true); setError(''); setSaved('')
    try {
      const updated = await api(`/clinician/cases/${selected.id}/review`, {
        method: 'POST',
        body: {
          decision,
          clinical_notes: clinicalNotes,
          verified_diagnosis: verifiedDiagnosis,
          medication_adjustments: medAdjust,
        },
      })
      setSelected(updated)
      setSaved(`Review (${decision.toUpperCase()}) signed and encrypted.`)
      loadQueue()
    } catch (err) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <main className="container">
      <div className="card hero">
        <h1>Clinician Review Portal</h1>
        <p>Role-based clinical oversight queue for verifying AI-assisted differential assessments, lab flags, and medication safety profiles.</p>
      </div>
      {error && <p className="error">{error}</p>}
      <div className="grid grid-2">
        <div className="card">
          <h2>Analyzed cases queue</h2>
          {!queue ? <div className="spinner" /> : queue.length === 0 ? <p className="muted">No analyzed cases awaiting review.</p> : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>#</th><th>Patient</th><th>Complaint</th><th>Risk</th><th>Review</th></tr></thead>
                <tbody>
                  {queue.map(c => (
                    <tr key={c.id} style={selected?.id === c.id ? { background: 'var(--brand-soft)' } : undefined}>
                      <td>{c.id}</td>
                      <td className="small">{c.patient_label}</td>
                      <td className="small"><button className="btn ghost small" onClick={() => openCase(c.id)}>{c.complaint}</button></td>
                      <td>{c.risk ? <span className={`badge b-${c.risk}`}>{c.risk}</span> : '-'}</td>
                      <td><span className={`badge ${c.review_decision === 'pending' ? 'b-moderate' : 'b-low'}`}>{c.review_decision}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          {!selected ? (
            <p className="muted">Select a case from the queue to inspect AI findings and submit clinical sign-off.</p>
          ) : (
            <>
              <div className="row spread">
                <h2>Case #{selected.id} Clinical Summary</h2>
                <span className={`badge b-${selected.result?.risk?.level}`}>{selected.result?.risk?.level}</span>
              </div>
              <p className="small"><b>Complaint:</b> {selected.complaint} ({selected.duration}, severity {selected.severity}/10)</p>
              {selected.labs?.length > 0 && (
                <>
                  <h3>Extracted Labs</h3>
                  <div className="table-wrap"><table>
                    <thead><tr><th>Test</th><th>Value</th><th>Flag</th></tr></thead>
                    <tbody>{selected.labs.map((l, i) => (
                      <tr key={i}><td className="small">{l.name}</td><td className="small">{l.value} {l.unit}</td><td><span className={`badge ${flagClass(l.flag)}`}>{l.flag}</span></td></tr>
                    ))}</tbody>
                  </table></div>
                </>
              )}
              {selected.result?.medication && (
                <div style={{ marginTop: '.7rem' }}>
                  <h3>Medication Guardrails</h3>
                  <p className="small"><b>Suggested:</b> {selected.result.medication.items.map(m => m.name).join(', ') || 'None'}</p>
                  <p className="small"><b>Avoid / Excluded:</b> {selected.result.medication.avoid.map(a => a.name).join(', ') || 'None'}</p>
                </div>
              )}

              <form onSubmit={submitReview} style={{ marginTop: '1rem', borderTop: '1px solid var(--line)', paddingTop: '.8rem' }}>
                <h3>Submit Clinician Sign-Off</h3>
                <label htmlFor="decision">Decision</label>
                <select id="decision" value={decision} onChange={e => setDecision(e.target.value)}>
                  <option value="approved">Approved — Agree with assessment & safety plan</option>
                  <option value="modified">Modified — Adjusted diagnosis or medication</option>
                  <option value="escalated">Escalated — Immediate physician intervention advised</option>
                </select>
                <label htmlFor="diag">Verified Clinical Impression</label>
                <input id="diag" value={verifiedDiagnosis} onChange={e => setVerifiedDiagnosis(e.target.value)} placeholder="e.g. Suspected Dengue Fever (NS1 positive)" />
                <label htmlFor="notes">Clinical Notes</label>
                <textarea id="notes" value={clinicalNotes} onChange={e => setClinicalNotes(e.target.value)} required minLength={3} placeholder="Enter verification notes for patient and chart..." />
                <label htmlFor="meds">Medication Adjustments (optional)</label>
                <input id="meds" value={medAdjust} onChange={e => setMedAdjust(e.target.value)} placeholder="e.g. Continue Paracetamol 650mg SOS; strictly avoid NSAIDs" />
                {saved && <p className="alert ok small">{saved}</p>}
                <button className="btn" style={{ marginTop: '.6rem' }} disabled={busy}>{busy ? 'Signing…' : 'Sign & Save Review'}</button>
              </form>
            </>
          )}
        </div>
      </div>
    </main>
  )
}
