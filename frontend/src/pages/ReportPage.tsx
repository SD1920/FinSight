import { useState } from 'react';
import { getReport, getRedFlags, getRecommendation, NotFoundError } from '../api/client';
import type { Report, RedFlagsResponse, RecommendationResponse } from '../types/api';
import { MetricCard } from '../components/ui/MetricCard';
import { RecommendationBadge } from '../components/ui/RecommendationBadge';
import { SeverityBadge } from '../components/ui/SeverityBadge';
import { ConfidenceBadge } from '../components/ui/ConfidenceBadge';
import { Alert } from '../components/ui/Alert';
import { Spinner } from '../components/ui/Spinner';

export function ReportPage() {
  const [company, setCompany] = useState('');
  const [year, setYear] = useState('');
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [redFlags, setRedFlags] = useState<RedFlagsResponse | null>(null);
  const [recommendation, setRecommendation] = useState<RecommendationResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  async function handleLoad(e: React.FormEvent) {
    e.preventDefault();
    if (!company.trim() || !year.trim()) return;

    setLoading(true);
    setError(null);
    setNotFound(false);
    setReport(null);
    setRedFlags(null);
    setRecommendation(null);

    try {
      const [r, f, rec] = await Promise.all([
        getReport(company.trim(), year.trim()),
        getRedFlags(company.trim(), year.trim()),
        getRecommendation(company.trim(), year.trim()),
      ]);
      setReport(r);
      setRedFlags(f);
      setRecommendation(rec);
    } catch (err) {
      if (err instanceof NotFoundError) {
        setNotFound(true);
      } else {
        setError(err instanceof Error ? err.message : 'Failed to load report');
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="page">
      <div className="page-header">
        <h1 className="page-title">Company Report</h1>
        <p className="page-subtitle">View extracted metrics, red flags, and investment recommendation.</p>
      </div>

      <form onSubmit={handleLoad} className="lookup-form">
        <input
          type="text"
          className="form-input"
          placeholder="Company name"
          value={company}
          onChange={(e) => setCompany(e.target.value)}
          required
        />
        <input
          type="text"
          className="form-input form-input--sm"
          placeholder="Fiscal year"
          value={year}
          onChange={(e) => setYear(e.target.value)}
          required
        />
        <button type="submit" className="btn btn--primary" disabled={loading}>
          Load report
        </button>
      </form>

      {loading && <Spinner text="Loading report data…" />}

      {notFound && (
        <Alert variant="info" title="No filing found">
          No filing found for <strong>{company}</strong> ({year}). Upload a filing first.
        </Alert>
      )}
      {error && <Alert variant="error" title="Error">{error}</Alert>}

      {report?.error && (
        <Alert variant="warning">{report.error}</Alert>
      )}

      {report && recommendation && (
        <div className="report-layout">
          {/* Header strip */}
          <div className="report-hero">
            <div className="report-hero__info">
              <h2 className="report-hero__company">{report.company}</h2>
              <span className="report-hero__year">FY {report.year}</span>
            </div>
            <RecommendationBadge recommendation={recommendation.recommendation} />
          </div>

          {/* Recommendation triggers */}
          <section className="report-section">
            <h3 className="section-title">Decision triggers</h3>
            {recommendation.error ? (
              <Alert variant="warning">{recommendation.error}</Alert>
            ) : (
              <>
                <div className="triggers-meta">
                  {recommendation.confidence && (
                    <ConfidenceBadge confidence={recommendation.confidence} size="md" />
                  )}
                </div>
                <ul className="triggers-list">
                  {recommendation.triggers.map((t, i) => (
                    <li key={i} className="triggers-list__item">{t}</li>
                  ))}
                </ul>
                {recommendation.reasoning && (
                  <p className="reasoning-text">{recommendation.reasoning}</p>
                )}
              </>
            )}
          </section>

          {/* Metrics grid */}
          <section className="report-section">
            <h3 className="section-title">Financial metrics</h3>
            <div className="metrics-grid">
              {Object.entries(report.metrics).map(([key, value]) => (
                <MetricCard key={key} label={key} value={value} />
              ))}
            </div>
          </section>

          {/* Red flags */}
          {redFlags && (
            <section className="report-section">
              <h3 className="section-title">
                Red flags
                <span className="section-count">{redFlags.red_flags?.length ?? 0}</span>
              </h3>
              {redFlags.error ? (
                <Alert variant="warning">{redFlags.error}</Alert>
              ) : redFlags.red_flags?.length === 0 ? (
                <p className="empty-state">No red flags detected for this filing.</p>
              ) : (
                <div className="flags-list">
                  {redFlags.red_flags.map((flag, i) => (
                    <div key={i} className="flag-card">
                      <div className="flag-card__header">
                        <span className="flag-card__text">{flag.flag}</span>
                        <div className="flag-card__badges">
                          <SeverityBadge severity={flag.severity} />
                          {flag.confidence && (
                            <ConfidenceBadge confidence={flag.confidence} />
                          )}
                        </div>
                      </div>
                      {flag.detail && (
                        <p className="flag-card__detail">{flag.detail}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* Narrative */}
          {report.narrative && (
            <section className="report-section">
              <h3 className="section-title">AI narrative</h3>
              <div className="narrative-text">
                {report.narrative.split('\n').map((para, i) => (
                  <p key={i}>{para}</p>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
