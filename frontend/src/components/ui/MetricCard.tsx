import type { MetricValue } from '../../types/api';
import { ConfidenceBadge } from './ConfidenceBadge';

interface Props {
  label: string;
  value: MetricValue;
}

// mirror of backend entity_resolver.py: PERCENT_METRIC_KEYS /
// BARE_NUMBER_METRIC_KEYS / format_money — one formatting convention on
// both surfaces so the Report tab and Ask answers show identical strings
const PERCENT_KEYS = new Set([
  'casa_ratio',
  'capital_adequacy',
  'attrition',
  'ebit_margin',
  'ebitda_margin',
]);
const BARE_KEYS = new Set(['de_ratio', 'eps']);

function formatLabel(key: string): string {
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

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
  return `$${v.toFixed(2)}`;
}

function formatValue(
  key: string,
  v: number | string | null,
  currency?: string | null
): string {
  if (v === null || v === undefined) return '—';
  if (typeof v !== 'number') return String(v);
  if (key.endsWith('_pct') || PERCENT_KEYS.has(key)) return `${v}%`;
  if (BARE_KEYS.has(key)) return String(v);
  return formatMoney(v, currency);
}

export function MetricCard({ label, value }: Props) {
  const isObject = value !== null && typeof value === 'object';

  if (!isObject) {
    // plain number: a ratio/percentage from find_ratio_in_text
    return (
      <div className="metric-card">
        <span className="metric-card__label">{formatLabel(label)}</span>
        <span className="metric-card__value">
          {formatValue(label, value as number | null)}
        </span>
      </div>
    );
  }

  const { value: v, confidence, needs_clarification, currency } = value;

  return (
    <div className={`metric-card ${needs_clarification ? 'metric-card--flagged' : ''}`}>
      <span className="metric-card__label">{formatLabel(label)}</span>
      <span className="metric-card__value">{formatValue(label, v, currency)}</span>
      <div className="metric-card__meta">
        <ConfidenceBadge confidence={confidence} />
        {needs_clarification && (
          <span className="metric-card__clarify" title="Needs clarification">⚠</span>
        )}
      </div>
    </div>
  );
}
