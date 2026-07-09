import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search, ChevronRight } from 'lucide-react';
import { getCompanies } from '../api/client';
import type { CompanyEntry } from '../types/api';
import { Alert } from '../components/ui/Alert';
import { Spinner } from '../components/ui/Spinner';

export function CompaniesPage() {
  const [companies, setCompanies] = useState<CompanyEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const navigate = useNavigate();

  useEffect(() => {
    getCompanies()
      .then((res) => {
        setCompanies(res.companies ?? []);
        if (res.error) setError(res.error);
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load companies'))
      .finally(() => setLoading(false));
  }, []);

  // defensive: an unexpected API shape must degrade to an empty list,
  // not throw mid-render (a render crash freezes the page on the spinner)
  const filtered = companies.filter(
    (c) =>
      typeof c?.company === 'string' &&
      Array.isArray(c?.years) &&
      c.company.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div className="page">
      <div className="page-header">
        <h1 className="page-title">Companies</h1>
        <p className="page-subtitle">Browse all uploaded filings.</p>
      </div>

      <div className="search-bar">
        <Search size={16} className="search-bar__icon" />
        <input
          type="text"
          className="form-input search-bar__input"
          placeholder="Search companies…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {loading && <Spinner text="Loading companies…" />}
      {error && <Alert variant="error">{error}</Alert>}

      {!loading && filtered.length === 0 && (
        <div className="empty-state">
          <p>
            {search
              ? `No companies match "${search}".`
              : 'No filings uploaded yet. Upload your first annual report to get started.'}
          </p>
        </div>
      )}

      <div className="company-list">
        {filtered.map((entry) => (
          <div key={entry.company} className="company-card">
            <div className="company-card__info">
              <span className="company-card__name">{entry.company}</span>
              <span className="company-card__years">
                {entry.years.length} filing{entry.years.length !== 1 ? 's' : ''}
              </span>
            </div>
            <div className="company-card__filings">
              {entry.years.map((year) => (
                <button
                  key={year}
                  className="filing-pill"
                  onClick={() =>
                    navigate(`/report?company=${encodeURIComponent(entry.company)}&year=${encodeURIComponent(String(year))}`)
                  }
                >
                  FY {year}
                  <ChevronRight size={12} />
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
