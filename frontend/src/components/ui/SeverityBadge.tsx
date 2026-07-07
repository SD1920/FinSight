import type { Severity } from '../../types/api';

interface Props {
  severity: Severity;
}

const config: Record<Severity, { label: string; className: string }> = {
  critical: { label: 'Critical', className: 'severity--critical' },
  high: { label: 'High', className: 'severity--high' },
  medium: { label: 'Medium', className: 'severity--medium' },
  low: { label: 'Low', className: 'severity--low' },
};

export function SeverityBadge({ severity }: Props) {
  const c = config[severity] ?? config['low'];
  return <span className={`severity-badge ${c.className}`}>{c.label}</span>;
}
