import type { Recommendation } from '../../types/api';

interface Props {
  recommendation: Recommendation;
}

const config: Record<Recommendation, { className: string; label: string; description: string }> = {
  BUY: {
    className: 'rec-badge--buy',
    label: 'BUY',
    description: 'Positive outlook',
  },
  HOLD: {
    className: 'rec-badge--hold',
    label: 'HOLD',
    description: 'Neutral stance',
  },
  AVOID: {
    className: 'rec-badge--avoid',
    label: 'AVOID',
    description: 'Negative outlook',
  },
  SKIP: {
    className: 'rec-badge--skip',
    label: 'SKIP',
    description: 'Insufficient data',
  },
};

export function RecommendationBadge({ recommendation }: Props) {
  const c = config[recommendation] ?? config['SKIP'];
  return (
    <div className={`rec-badge ${c.className}`}>
      <span className="rec-badge__label">{c.label}</span>
      <span className="rec-badge__desc">{c.description}</span>
    </div>
  );
}
