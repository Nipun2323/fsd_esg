import { useState } from 'react'
import { Building2, Plus } from 'lucide-react'
import { api } from '@/api/client'
import type { Company } from '@/types'
import { Button, Callout, Card, CardHeader, Field, Spinner, inputClass } from './ui'

/**
 * Adds a company that is not in the imported ratings dataset. Its ESG
 * figures come afterwards, from Data entry or an uploaded report.
 */
export function AddCompanyForm({
  initialName = '',
  onCreated,
  onCancel,
}: {
  initialName?: string
  onCreated: (company: Company) => void
  onCancel: () => void
}) {
  const [form, setForm] = useState({
    name: initialName,
    industry: '',
    ticker: '',
    country: '',
    employees: '',
    currency: 'INR',
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [k]: e.target.value })

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.name.trim()) return
    setBusy(true)
    setError(null)
    try {
      const employees = form.employees.trim() ? Number(form.employees) : null
      const company = await api.createCompany({
        name: form.name.trim(),
        industry: form.industry.trim() || null,
        ticker: form.ticker.trim() || null,
        country: form.country.trim() || null,
        currency: form.currency,
        employees: employees !== null && Number.isFinite(employees) ? employees : null,
      })
      onCreated(company)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <Building2 size={15} aria-hidden /> Add a new company
          </span>
        }
        subtitle="Only the name is required. You enter its ESG figures on the next screen."
      />
      <form onSubmit={(e) => void submit(e)} className="space-y-4 p-5">
        <Field label="Company name">
          <input
            className={inputClass}
            value={form.name}
            onChange={set('name')}
            required
            autoFocus
            maxLength={255}
            placeholder="e.g. Meridian Textiles Ltd"
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Industry">
            <input className={inputClass} value={form.industry} onChange={set('industry')} placeholder="e.g. Textiles" />
          </Field>
          <Field label="Ticker" hint="Optional">
            <input className={inputClass} value={form.ticker} onChange={set('ticker')} maxLength={32} />
          </Field>
          <Field label="Country">
            <input className={inputClass} value={form.country} onChange={set('country')} placeholder="e.g. India" />
          </Field>
          <Field label="Reporting currency" hint="Used for CSR spend">
            <select className={inputClass} value={form.currency} onChange={set('currency')}>
              {['INR', 'USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'SGD', 'AED'].map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Employees" hint="Optional">
            <input
              className={inputClass}
              value={form.employees}
              onChange={set('employees')}
              inputMode="numeric"
              pattern="[0-9]*"
            />
          </Field>
        </div>
        {error && <Callout tone="warning">{error}</Callout>}
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={busy || !form.name.trim()}>
            {busy ? <Spinner size={14} /> : <Plus size={14} aria-hidden />}
            Add company
          </Button>
        </div>
      </form>
    </Card>
  )
}
