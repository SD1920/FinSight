import type { Confidence } from '../../types/api';

interface Props {
  confidence: Confidence;
  size?: 'sm' | 'md';
}

const config: Record<Confidence, { label: string; className: string; dot: string }> = {
  high: {
    label: 'High',
    className: 'confidence-badge--high',
    dot: '#16a34a',
  },
  medium: {
    label: 'Medium',
    className: 'confidence-badge--medium',
    dot: '#d97706',
  },
  low: {
    label: 'Low',
    className: 'confidence-badge--low',
    dot: '#dc2626',
  },
};

export function ConfidenceBadge({ confidence, size = 'sm' }: Props) {
  const c = config[confidence] ?? config['low'];
  return (
    <span className={`confidence-badge ${c.className} confidence-badge--${size}`}>
      <span
        className="confidence-badge__dot"
        style={{ background: c.dot }}
        aria-hidden="true"
      />
      {c.label}
    </span>
  );
}
