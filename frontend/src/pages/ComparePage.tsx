import { useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { compareFilers } from '../api/client';
import type { CompareResponse, MetricValue } from '../types/api';
import { ConfidenceBadge } from '../components/ui/ConfidenceBadge';
import { Alert } from '../components/ui/Alert';
import { Spinner } from '../components/ui/Spinner';

interface Entry {
  company: string;
  year: string;
}

// mirror of backend entity_resolver.format_metric_value — same
// percent/bare/currency conventions as MetricCard so Compare cells and
// Report cards render identical strings for the same number
const PERCENT_KEYS = new Set([
  'casa_ratio',
  'capital_adequacy',
  'attrition',
  'ebit_margin',
  'ebitda_margin',
]);
const BARE_KEYS = new Set(['de_ratio', 'eps']);

function formatMoney(v: number, currency?: string | null): string {
  if (currency === 'INR') {
    const crore = v / 1e7;
    if (Math.abs(crore) >= 1e5) return `₹${(crore / 1e5).toFixed(2)} Lakh Cr`;
    return `₹${crore.toLocaleString('en-IN', {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    })} Cr`;
  }
  if (Math.abs(v) >= 1_000_000_000) return `$${(v / 1_000_000_000).toFixed(2)}B`;
  if (Math.abs(v) >= 1_000_000) return `$${(v / 1_000_000).toFixed(2)}M`;
  return v.toFixed(2);
}

function formatValue(metricKey: string, v: MetricValue): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'object') {
    const inner = v.value;
    if (inner === null || inner === undefined) return '—';
    if (typeof inner !== 'number') return String(inner);
    if (metricKey.endsWith('_pct') || PERCENT_KEYS.has(metricKey)) return `${inner}%`;
    if (BARE_KEYS.has(metricKey)) return String(inner);
    return formatMoney(inner, v.currency);
  }
  if (typeof v === 'number') {
    if (metricKey.endsWith('_pct') || PERCENT_KEYS.has(metricKey)) return `${v}%`;
    if (BARE_KEYS.has(metricKey)) return String(v);
    return formatMoney(v);
  }
  return String(v);
}

function getConfidence(v: MetricValue) {
  if (v !== null && typeof v === 'object' && 'confidence' in v) {
    return v.confidence;
  }
  return null;
}

function formatLabel(key: string): string {
  return key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function ComparePage() {
  const [entries, setEntries] = useState<Entry[]>([
    { company: '', year: '' },
    { company: '', year: '' },
  ]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<CompareResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  function updateEntry(i: number, field: keyof Entry, value: string) {
    setEntries((prev) => prev.map((e, idx) => (idx === i ? { ...e, [field]: value } : e)));
  }

  function addEntry() {
    setEntries((prev) => [...prev, { company: '', year: '' }]);
  }

  function removeEntry(i: number) {
    setEntries((prev) => prev.filter((_, idx) => idx !== i));
  }

  async function handleCompare(e: React.FormEvent) {
    e.preventDefault();
    const valid = entries.filter((e) => e.company.trim() && e.year.trim());
    if (valid.length < 2) return;

    setLoading(true);
    setError(null);
    setResult(null);

    try {
      const res = await compareFilers({
        entries: valid.map((e) => ({ company: e.company.trim(), year: e.year.trim() })),
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Comparison failed');
    } finally {
      setLoading(false);
    }
  }

  const companyLabels = result?.companies.map((c) => `${c.company} (${c.year})`) ?? [];

  // different sectors extract different metric sets — when no metric is
  // shared, the table is all-disjoint rows and reads like a bug unless
  // explained
  const disjointSectors =
    !!result?.comparison &&
    (result?.companies.length ?? 0) > 1 &&
    Object.values(result.comparison).every((values) => {
      const filled = result.companies.filter((c) => {
        const v = values[`${c.company}__${c.year}`] ?? values[c.company];
        return v !== null && v !== undefined;
      });
      return filled.length <= 1;
    });

  return (
    <div className="page">
      <div className="page-header">
        <h1 className="page-title">Compare Filings</h1>
        <p className="page-subtitle">Side-by-side metric comparison across companies or years.</p>
      </div>

      <form onSubmit={handleCompare} className="compare-form">
        {entries.map((entry, i) => (
          <div key={i} className="compare-entry">
            <span className="compare-entry__num">{i + 1}</span>
            <input
              type="text"
              className="form-input"
              placeholder="Company name"
              value={entry.company}
              onChange={(e) => updateEntry(i, 'company', e.target.value)}
            />
            <input
              type="text"
              className="form-input form-input--sm"
              placeholder="Year"
              value={entry.year}
              onChange={(e) => updateEntry(i, 'year', e.target.value)}
            />
            {entries.length > 2 && (
              <button
                type="button"
                className="btn btn--ghost btn--icon"
                onClick={() => removeEntry(i)}
                aria-label="Remove"
              >
                <Trash2 size={16} />
              </button>
            )}
          </div>
        ))}

        <div className="compare-actions">
          <button type="button" className="btn btn--ghost" onClick={addEntry}>
            <Plus size={16} /> Add filing
          </button>
          <button type="submit" className="btn btn--primary" disabled={loading}>
            Compare
          </button>
        </div>
      </form>

      {loading && <Spinner text="Running comparison…" />}
      {error && <Alert variant="error">{error}</Alert>}
      {result?.error && <Alert variant="warning">{result.error}</Alert>}

      {disjointSectors && (
        <Alert variant="info">
          These filings are from different sectors, so their extracted
          metric sets differ — each row shows whichever filing reports
          that metric.
        </Alert>
      )}

      {result && result.comparison && (
        <div className="compare-table-wrap">
          <table className="compare-table">
            <thead>
              <tr>
                <th className="compare-table__metric-col">Metric</th>
                {companyLabels.map((label) => (
                  <th key={label}>{label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(result.comparison).map(([metric, values]) => (
                <tr key={metric}>
                  <td className="compare-table__metric-col">{formatLabel(metric)}</td>
                  {result.companies.map((c) => {
                    const key = `${c.company}__${c.year}`;
                    const v = values[key] ?? values[c.company] ?? null;
                    const conf = getConfidence(v);
                    return (
                      <td key={key} className={`compare-table__cell ${conf === 'low' ? 'compare-table__cell--low' : ''}`}>
                        <span className="compare-table__val">{formatValue(metric, v)}</span>
                        {conf && <ConfidenceBadge confidence={conf} size="sm" />}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
